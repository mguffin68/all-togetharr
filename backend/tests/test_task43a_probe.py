"""Task 43a: ffprobe probing, parsing, import wiring, API response, migration."""

import json
import os
import subprocess
from pathlib import Path
from shutil import which

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import MediaFile, RootFolder, Title, TitleStatus, TitleType
from all_togetharr.downloads.client import DownloadStatus
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.importer.probe import MediaInfo, parse_ffprobe, probe_file
from all_togetharr.importer.service import import_download
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "ffprobe"


def _load_fixture(name: str) -> dict:
    with open(FIXTURE_DIR / name) as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# parse_ffprobe — fixture-based
# ---------------------------------------------------------------------------


def test_parse_ffprobe_hevc_hdr10():
    data = _load_fixture("hevc_hdr10.json")
    info = parse_ffprobe(data)
    assert info.video_codec == "hevc"
    assert info.resolution == "180p"
    assert info.hdr == "HDR10"
    assert len(info.audio) == 2
    assert info.audio[0] == {
        "codec": "eac3",
        "channels": 6,
        "language": "eng",
    }
    assert info.audio[1] == {
        "codec": "aac",
        "channels": 2,
        "language": "jpn",
    }
    assert info.subtitle_languages == ["eng", "fre"]


def test_parse_ffprobe_h264_sdr():
    data = _load_fixture("h264_sdr.json")
    info = parse_ffprobe(data)
    assert info.video_codec == "h264"
    assert info.resolution == "180p"
    assert info.hdr is None
    assert len(info.audio) == 1
    assert info.audio[0] == {
        "codec": "aac",
        "channels": 2,
        "language": "eng",
    }
    assert info.subtitle_languages == []


# ---------------------------------------------------------------------------
# parse_ffprobe — built dicts
# ---------------------------------------------------------------------------


def _make_video_stream(height=1080, width=None, codec_name="h264",
                       attached_pic=False, color_transfer=None,
                       codec_tag_string=None, side_data_list=None,
                       _no_height=False):
    stream = {
        "codec_type": "video",
        "codec_name": codec_name,
        "width": width or 1920,
        "disposition": {"attached_pic": 1 if attached_pic else 0},
    }
    if not _no_height:
        stream["height"] = height
    if color_transfer is not None:
        stream["color_transfer"] = color_transfer
    if codec_tag_string is not None:
        stream["codec_tag_string"] = codec_tag_string
    if side_data_list is not None:
        stream["side_data_list"] = side_data_list
    return stream


def _make_audio_stream(codec="aac", channels=2, language=None):
    stream = {
        "codec_type": "audio",
        "codec_name": codec,
        "channels": channels,
    }
    if language is not None:
        stream["tags"] = {"language": language}
    return stream


def _make_subtitle_stream(language=None):
    stream = {
        "codec_type": "subtitle",
        "codec_name": "subrip",
    }
    if language is not None:
        stream["tags"] = {"language": language}
    return stream


def test_resolution_built_dicts():
    for h, expected in [(2160, "2160p"), (1080, "1080p"), (720, "720p")]:
        data = {"streams": [_make_video_stream(height=h)]}
        assert parse_ffprobe(data).resolution == expected


def test_hdr_hlg():
    data = {"streams": [_make_video_stream(color_transfer="arib-std-b67")]}
    assert parse_ffprobe(data).hdr == "HLG"


def test_hdr_dv_overrides_smpte2084():
    data = {
        "streams": [
            _make_video_stream(
                color_transfer="smpte2084",
                side_data_list=[{"side_data_type": "DOVI configuration record"}],
            )
        ]
    }
    assert parse_ffprobe(data).hdr == "DV"


def test_attached_pic_skipped():
    data = {
        "streams": [
            _make_video_stream(attached_pic=True),
            _make_video_stream(height=720, codec_name="vp9"),
        ]
    }
    info = parse_ffprobe(data)
    assert info.video_codec == "vp9"
    assert info.resolution == "720p"


def test_und_language_filtered():
    data = {
        "streams": [
            _make_audio_stream(language="und"),
            _make_audio_stream(language="eng"),
        ]
    }
    info = parse_ffprobe(data)
    assert info.audio[0]["language"] is None
    assert info.audio[1]["language"] == "eng"


def test_und_subtitle_skipped():
    data = {
        "streams": [
            _make_subtitle_stream(language="und"),
            _make_subtitle_stream(language="eng"),
        ]
    }
    info = parse_ffprobe(data)
    assert info.subtitle_languages == ["eng"]


def test_empty_dict():
    info = parse_ffprobe({})
    assert info.video_codec is None
    assert info.resolution is None
    assert info.hdr is None
    assert info.audio == []
    assert info.subtitle_languages == []


def test_no_height():
    data = {"streams": [_make_video_stream(_no_height=True)]}
    info = parse_ffprobe(data)
    assert info.resolution is None


@pytest.mark.parametrize(
    "data",
    [
        {"streams": None},
        {"streams": "not a list"},
        {"streams": [{"codec_type": "video", "codec_name": "h264"}]},
        {"streams": [None]},
        {"streams": ["not a dict"]},
        {"streams": [{"codec_type": "video", "codec_name": "h264", "height": "1080"}]},
        {"streams": [{"codec_type": "video", "codec_name": "h264",
                      "side_data_list": "not a list"}]},
        {"streams": [{"codec_type": "video", "codec_name": "h264",
                      "side_data_list": [None]}]},
        {"streams": [{"codec_type": "video", "codec_name": "h264",
                      "side_data_list": [{"side_data_type": 123}]}]},
        {"streams": [{"codec_type": "audio", "codec_name": "aac",
                      "tags": {"language": 123}}]},
        {"streams": [{"codec_type": "subtitle", "codec_name": "subrip",
                      "tags": {"language": 123}}]},
    ],
)
def test_parse_ffprobe_malformed_inputs(data):
    """Malformed input must never raise; broken fields yield None/empty."""
    info = parse_ffprobe(data)
    assert info is not None
    assert isinstance(info.video_codec, type(None)) or isinstance(info.video_codec, str)
    assert isinstance(info.resolution, type(None)) or isinstance(info.resolution, str)
    assert isinstance(info.hdr, type(None)) or isinstance(info.hdr, str)
    assert isinstance(info.audio, list)
    assert isinstance(info.subtitle_languages, list)


# ---------------------------------------------------------------------------
# probe_file — fake runner
# ---------------------------------------------------------------------------


def _fake_runner_success(data):
    class Result:
        returncode = 0
        stdout = json.dumps(data).encode()
    return Result()


def _fake_runner_nonzero(*a, **kw):
    class Result:
        returncode = 1
        stdout = b""
        stderr = b"error"
    return Result()


def test_probe_file_success():
    data = {
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080},
        ],
    }
    info = probe_file(Path("/fake.mp4"), runner=lambda *a, **kw: _fake_runner_success(data))
    assert info is not None
    assert info.video_codec == "h264"


def test_probe_file_nonzero_exit():
    assert probe_file(Path("/fake.mp4"), runner=_fake_runner_nonzero) is None


def test_probe_file_timeout():
    def timeout_runner(*a, **kw):
        raise subprocess.TimeoutExpired(a, 30)
    assert probe_file(Path("/fake.mp4"), runner=timeout_runner) is None


def test_probe_file_file_not_found():
    def fnf_runner(*a, **kw):
        raise FileNotFoundError()
    assert probe_file(Path("/fake.mp4"), runner=fnf_runner) is None


def test_probe_file_bad_json():
    class Result:
        returncode = 0
        stdout = b"not json{"
    assert probe_file(Path("/fake.mp4"), runner=lambda *a, **kw: Result()) is None


def test_probe_file_command_args():
    captured_cmd = None

    def capturing_runner(cmd, **kw):
        nonlocal captured_cmd
        captured_cmd = cmd
        return _fake_runner_success({})

    probe_file(Path("/path/to/file.mkv"), runner=capturing_runner)
    assert captured_cmd == [
        "ffprobe",
        "-v", "error",
        "-print_format", "json",
        "-show_streams",
        "-show_format",
        "/path/to/file.mkv",
    ]


# ---------------------------------------------------------------------------
# probe_file — real ffprobe on fixtures
# ---------------------------------------------------------------------------


@pytest.mark.skipif(which("ffprobe") is None, reason="ffprobe not installed")
def test_probe_file_real_hevc_hdr10():
    mkv = FIXTURE_DIR / "hevc_hdr10.mkv"
    json_data = _load_fixture("hevc_hdr10.json")
    expected = parse_ffprobe(json_data)
    info = probe_file(mkv)
    assert info is not None
    assert info.video_codec == expected.video_codec
    assert info.resolution == expected.resolution
    assert info.hdr == expected.hdr
    assert info.audio == expected.audio
    assert info.subtitle_languages == expected.subtitle_languages


@pytest.mark.skipif(which("ffprobe") is None, reason="ffprobe not installed")
def test_probe_file_real_h264_sdr():
    mkv = FIXTURE_DIR / "h264_sdr.mkv"
    json_data = _load_fixture("h264_sdr.json")
    expected = parse_ffprobe(json_data)
    info = probe_file(mkv)
    assert info is not None
    assert info.video_codec == expected.video_codec
    assert info.resolution == expected.resolution
    assert info.hdr == expected.hdr
    assert info.audio == expected.audio
    assert info.subtitle_languages == expected.subtitle_languages


# ---------------------------------------------------------------------------
# Import with prober
# ---------------------------------------------------------------------------


@pytest.fixture()
def import_db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def import_secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


def test_import_with_successful_prober(import_db_session, tmp_path, import_secret_box):
    """A successful prober stores the new fields on MediaFile."""
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=1,
    )
    import_db_session.add(title)
    import_db_session.commit()
    import_db_session.refresh(title)

    folder = RootFolder(path=str(tmp_path / "movies"))
    import_db_session.add(folder)
    import_db_session.commit()
    import_db_session.refresh(folder)

    client_model = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=import_secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    import_db_session.add(client_model)
    import_db_session.commit()
    import_db_session.refresh(client_model)
    title.root_folder_id = folder.id
    import_db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-test-import-prober-{tmp_path.name}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
    )
    import_db_session.add(d)
    import_db_session.commit()
    import_db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    expected = MediaInfo(
        video_codec="h264",
        resolution="1080p",
        hdr=None,
        audio=[{"codec": "aac", "channels": 2, "language": "eng"}],
        subtitle_languages=["eng"],
    )

    def fake_prober(path):
        return expected

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return status if tag == tag else None
        def add(self, request):
            pass
        def remove(self, hash, *, delete_files=False):
            pass
        def version(self):
            return "4.6.0"
        def ensure_category(self, name):
            pass

    import_download(
        import_db_session,
        d.id,
        secret_box=import_secret_box,
        client_factory=lambda u, k, p: FakeClient(),
        recycle_dir=tmp_path / "recycle",
        prober=fake_prober,
    )
    import_db_session.commit()

    mf = import_db_session.query(MediaFile).filter_by(title_id=title.id).first()
    assert mf is not None
    assert mf.video_codec == "h264"
    assert mf.resolution == "1080p"
    assert mf.hdr is None
    assert mf.audio == [{"codec": "aac", "channels": 2, "language": "eng"}]
    assert mf.subtitle_languages == ["eng"]


def test_import_prober_raises(import_db_session, tmp_path, import_secret_box):
    """A prober that raises still completes the import; fields are null."""
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=1,
    )
    import_db_session.add(title)
    import_db_session.commit()
    import_db_session.refresh(title)

    folder = RootFolder(path=str(tmp_path / "movies"))
    import_db_session.add(folder)
    import_db_session.commit()
    import_db_session.refresh(folder)

    client_model = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=import_secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    import_db_session.add(client_model)
    import_db_session.commit()
    import_db_session.refresh(client_model)
    title.root_folder_id = folder.id
    import_db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-test-import-prober-raise-{tmp_path.name}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
    )
    import_db_session.add(d)
    import_db_session.commit()
    import_db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    def bad_prober(path):
        raise RuntimeError("probe failed")

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return status if tag == tag else None
        def add(self, request):
            pass
        def remove(self, hash, *, delete_files=False):
            pass
        def version(self):
            return "4.6.0"
        def ensure_category(self, name):
            pass

    import_download(
        import_db_session,
        d.id,
        secret_box=import_secret_box,
        client_factory=lambda u, k, p: FakeClient(),
        recycle_dir=tmp_path / "recycle",
        prober=bad_prober,
    )
    import_db_session.commit()

    mf = import_db_session.query(MediaFile).filter_by(title_id=title.id).first()
    assert mf is not None
    assert mf.path  # row exists
    assert mf.video_codec is None
    assert mf.resolution is None
    assert mf.hdr is None
    assert mf.audio is None
    assert mf.subtitle_languages is None


def test_import_prober_returns_none(import_db_session, tmp_path, import_secret_box):
    """A prober that returns None still completes the import; fields are null."""
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=1,
    )
    import_db_session.add(title)
    import_db_session.commit()
    import_db_session.refresh(title)

    folder = RootFolder(path=str(tmp_path / "movies"))
    import_db_session.add(folder)
    import_db_session.commit()
    import_db_session.refresh(folder)

    client_model = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=import_secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    import_db_session.add(client_model)
    import_db_session.commit()
    import_db_session.refresh(client_model)
    title.root_folder_id = folder.id
    import_db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-test-import-prober-none-{tmp_path.name}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
    )
    import_db_session.add(d)
    import_db_session.commit()
    import_db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    def none_prober(path):
        return None

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return status if tag == tag else None
        def add(self, request):
            pass
        def remove(self, hash, *, delete_files=False):
            pass
        def version(self):
            return "4.6.0"
        def ensure_category(self, name):
            pass

    import_download(
        import_db_session,
        d.id,
        secret_box=import_secret_box,
        client_factory=lambda u, k, p: FakeClient(),
        recycle_dir=tmp_path / "recycle",
        prober=none_prober,
    )
    import_db_session.commit()

    mf = import_db_session.query(MediaFile).filter_by(title_id=title.id).first()
    assert mf is not None
    assert mf.path
    assert mf.video_codec is None
    assert mf.resolution is None
    assert mf.hdr is None
    assert mf.audio is None
    assert mf.subtitle_languages is None


# ---------------------------------------------------------------------------
# API: GET /titles/{title_id}/files returns new fields
# ---------------------------------------------------------------------------


def login_as(client, role, name="Mike"):
    """Log in as a user with the given role."""
    from all_togetharr.platform.auth.users import create_user
    PASSWORD = "correct horse battery"
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def test_api_files_endpoint_returns_new_fields(client, settings, tmp_path):
    """GET the title's files endpoint returns the new fields."""
    login_as(client, Role.VIEWER)

    title_id = None
    with client.app.state.session_factory() as session:
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=9999,
            name="Test Movie",
            year=2024,
            status=TitleStatus.AVAILABLE,
            root_folder_id=1,
        )
        session.add(title)
        session.commit()
        session.refresh(title)
        title_id = title.id

        folder = RootFolder(path=str(tmp_path / "movies"))
        session.add(folder)
        session.commit()
        session.refresh(folder)
        title.root_folder_id = folder.id
        session.commit()

        mf = MediaFile(
            title_id=title.id,
            path=str(tmp_path / "movies" / "Test Movie (2024) [WEBRip-1080p].mkv"),
            size=123456,
            quality="WEBRip-1080p",
            video_codec="h264",
            resolution="1080p",
            hdr=None,
            audio=[{"codec": "aac", "channels": 2, "language": "eng"}],
            subtitle_languages=["eng", "fre"],
        )
        session.add(mf)
        session.commit()

    resp = client.get(f"/api/v1/titles/{title_id}/files")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["video_codec"] == "h264"
    assert item["resolution"] == "1080p"
    assert item["hdr"] is None
    assert item["audio"] == [{"codec": "aac", "channels": 2, "language": "eng"}]
    assert item["subtitle_languages"] == ["eng", "fre"]


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_upgrade_downgrade_upgrade(tmp_path, settings):
    """Upgrade adds columns, downgrade removes them, upgrade back adds them."""
    from alembic import command

    from all_togetharr.platform.migrations import alembic_config

    engine = create_engine(f"sqlite:///{tmp_path / 'mig.db'}")
    run_migrations(engine)

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("media_files")}
    for col in ("video_codec", "resolution", "hdr", "audio", "subtitle_languages"):
        assert col in cols, f"{col} missing after upgrade"

    # Downgrade to 0027_release_dates
    os.environ["DATABASE_URL"] = settings.database_url
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0027_release_dates")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("media_files")}
    for col in ("video_codec", "resolution", "hdr", "audio", "subtitle_languages"):
        assert col not in cols, f"{col} should be gone after downgrade"

    # Upgrade back to head
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("media_files")}
    for col in ("video_codec", "resolution", "hdr", "audio", "subtitle_languages"):
        assert col in cols, f"{col} missing after re-upgrade"

    engine.dispose()


def test_migration_no_server_defaults(tmp_path, settings):
    """Migration columns have no server defaults (test_task11 style)."""
    engine = create_engine(f"sqlite:///{tmp_path / 'def.db'}")
    run_migrations(engine)

    insp = inspect(engine)
    columns = insp.get_columns("media_files")
    excluded = {"minimum_availability"}

    # The new columns should not have defaults
    bad = [
        c["name"] for c in columns
        if c["default"] is not None and c["name"] not in excluded
    ]
    assert bad == [], f"Unexpected defaults: {bad}"

    engine.dispose()
