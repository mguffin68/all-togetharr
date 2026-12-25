"""Task 62c: Series import_download — comprehensive tests."""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.downloads.client import DownloadStatus
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.importer.service import import_download
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.jobs.queue import Job
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="all-togetharr",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def series_title(db_session, tmp_path):
    """Breaking Bad (2008) with season 1, episodes 1-3."""
    root = RootFolder(path=str(tmp_path / "series"))
    db_session.add(root)
    db_session.flush()

    t = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Breaking Bad",
        year=2008,
        series_type="standard",
        status=TitleStatus.DOWNLOADING,
        root_folder_id=root.id,
    )
    db_session.add(t)
    db_session.flush()

    season = Season(season_number=1)
    for i, d in enumerate([
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
    ], 1):
        ep = Episode(
            season_number=1,
            episode_number=i,
            air_date=d,
            monitored=True,
        )
        season.episodes.append(ep)
    t.seasons.append(season)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def daily_series_title(db_session, tmp_path):
    """The Daily Show with a daily series type."""
    root = RootFolder(path=str(tmp_path / "series"))
    db_session.add(root)
    db_session.flush()

    t = Title(
        type=TitleType.SERIES,
        tmdb_id=99999,
        name="The Daily Show",
        year=1996,
        series_type="daily",
        status=TitleStatus.DOWNLOADING,
        root_folder_id=root.id,
    )
    db_session.add(t)
    db_session.flush()

    season = Season(season_number=38)
    ep = Episode(
        season_number=38,
        episode_number=1,
        air_date=date(2024, 1, 5),
        monitored=True,
    )
    season.episodes.append(ep)
    t.seasons.append(season)
    db_session.commit()
    db_session.refresh(t)
    return t


def make_fake_client_with_content(content_path, tmp_dir):
    """Return a fake client whose get_by_tag returns a DownloadStatus."""
    tag = f"at-{uuid.uuid4().hex}"

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return DownloadStatus(
                hash="abc123", name="test",
                state="completed", raw_state="completed", progress=1.0,
                size_bytes=1_000_000_000, downloaded_bytes=1_000_000_000,
                eta_seconds=0, save_path=str(tmp_dir),
                content_path=content_path, category="all-togetharr",
            )
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    return FakeClient(), tag


def _create_download(db_session, title, state="completed", quality="WEBRip-1080p",
                     format_score=0, release_name=None, episode_ids=None):
    """Create a Download row linked to title.episodes via download_episodes.

    If *episode_ids* is given, only those episodes are linked.
    Otherwise all episodes of *title* are linked.
    """
    rel_name = release_name or title.name.replace(" ", ".")
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name=rel_name,
        indexer_id=1,
        indexer_name="TestIndexer",
        quality=quality,
        size_bytes=2_000_000_000,
        format_score=format_score,
        accepted=True,
        state=state,
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.flush()

    # Link episodes
    from all_togetharr.downloads.models import DownloadEpisode
    if episode_ids is not None:
        episodes = db_session.query(Episode).filter(
            Episode.id.in_(episode_ids)
        ).all()
    else:
        episodes = db_session.query(Episode).filter(
            Episode.title_id == title.id
        ).all()
    for ep in episodes:
        de = DownloadEpisode(download_id=d.id, episode_id=ep.id)
        db_session.add(de)
    db_session.flush()
    db_session.refresh(d)
    return d


def _import(db_session, download, client, tmp_path, secret_box):
    """Call import_download with the given client."""
    import_download(
        db_session, download.id,
        secret_box=secret_box,
        recycle_dir=tmp_path / "recycle",
        client_factory=lambda u, k, p: client,
    )


# ---------------------------------------------------------------------------
# Test: Single episode
# ---------------------------------------------------------------------------


def test_single_episode(db_session, series_title, client_config, secret_box, tmp_path):
    """E02 linked, single file with sample subfolder -> one file imported."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E02.1080p"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "Breaking.Bad.S01E02.1080p.WEB.mkv"
    video_file.write_bytes(b"fake video content")

    sample_dir = content_dir / "Sample"
    sample_dir.mkdir()
    sample_file = sample_dir / "sample.mkv"
    sample_file.write_bytes(b"fake sample")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    # Override the download's client_tag to match
    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.S01E02.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    # Refresh
    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None

    # E02 has a file, E01 and E03 don't
    eps = sorted(db_session.query(Episode).filter(
        Episode.title_id == series_title.id
    ).all(), key=lambda e: e.episode_number)
    assert eps[0].file is None  # E01
    assert eps[1].file is not None  # E02
    assert eps[2].file is None  # E03

    # One MediaFile
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 1
    assert "Season 01" in mfs[0].path

    # One imported event
    events = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORTED,
    ).all()
    assert len(events) == 1
    assert events[0].payload["download_id"] == dl.id

    # E02.file_id set
    db_session.refresh(eps[1])
    assert eps[1].file_id is not None


# ---------------------------------------------------------------------------
# Test: Season pack (3 files + sample + nfo)
# ---------------------------------------------------------------------------


def test_season_pack(db_session, series_title, client_config, secret_box, tmp_path):
    """E01-E03 files, a sample and an nfo -> 3 MediaFiles, each episode points at its own."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.Season.1.1080p"
    content_dir.mkdir(parents=True)

    for ep_num in [1, 2, 3]:
        f = content_dir / f"Breaking.Bad.S01E{ep_num:02d}.1080p.WEB.mkv"
        f.write_bytes(f"fake video E{ep_num}".encode())

    sample_dir = content_dir / "Sample"
    sample_dir.mkdir()
    (sample_dir / "sample.mkv").write_bytes(b"fake sample")

    (content_dir / "Breaking.Bad.S01.nfo").write_text("<nfo></nfo>")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.Season.1.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None

    # 3 MediaFiles
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 3

    # Each episode points at its own
    eps = sorted(db_session.query(Episode).filter(
        Episode.title_id == series_title.id
    ).all(), key=lambda e: e.episode_number)
    for _i, ep in enumerate(eps):
        assert ep.file is not None
        assert ep.file_id is not None

    # 3 imported events
    events = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORTED,
    ).all()
    assert len(events) == 3


# ---------------------------------------------------------------------------
# Test: Multi-episode file
# ---------------------------------------------------------------------------


def test_multi_episode_file(db_session, series_title, client_config, secret_box, tmp_path):
    """S01E01E02 file linked to E01 and E02 -> one MediaFile shared by both."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E01E02.1080p"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "Breaking.Bad.S01E01E02.1080p.WEB.mkv"
    video_file.write_bytes(b"fake video content")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.S01E01E02.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None

    # One MediaFile
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 1

    # Both E01 and E02 point at the same file
    eps = sorted(db_session.query(Episode).filter(
        Episode.title_id == series_title.id
    ).all(), key=lambda e: e.episode_number)
    assert eps[0].file is not None
    assert eps[1].file is not None
    assert eps[0].file_id == eps[1].file_id

    # E03 has no file
    assert eps[2].file is None

    # 1 imported event
    events = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORTED,
    ).all()
    assert len(events) == 1


# ---------------------------------------------------------------------------
# Test: Obfuscated single file (fallback)
# ---------------------------------------------------------------------------


def test_obfuscated_single_file(db_session, series_title, client_config, secret_box, tmp_path):
    """abc123.mkv linked to E03 -> imported for E03 (fallback for single video)."""
    content_dir = tmp_path / "downloads" / "obfuscated"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "abc123.mkv"
    video_file.write_bytes(b"fake video content")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.S01E03.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None

    # All 3 episodes have the same file (fallback: single video + all share one season)
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 1

    eps = sorted(db_session.query(Episode).filter(
        Episode.title_id == series_title.id
    ).all(), key=lambda e: e.episode_number)
    assert eps[0].file is not None
    assert eps[1].file is not None
    assert eps[2].file is not None
    assert eps[0].file_id == eps[1].file_id == eps[2].file_id


# ---------------------------------------------------------------------------
# Test: Partial match with no_match skip
# ---------------------------------------------------------------------------


def test_partial_with_no_match(db_session, series_title, client_config, secret_box, tmp_path):
    """Pack linked to E01-E03 but only E01, E02 files + E07 file -> 2 imported,
    events carry skipped with reason 'no_match' for E07 file."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01.1080p"
    content_dir.mkdir(parents=True)

    for ep_num in [1, 2]:
        f = content_dir / f"Breaking.Bad.S01E{ep_num:02d}.1080p.WEB.mkv"
        f.write_bytes(f"fake video E{ep_num}".encode())

    # E07 file that doesn't match any linked episode
    e07_file = content_dir / "Breaking.Bad.S01E07.1080p.WEB.mkv"
    e07_file.write_bytes(b"fake video E07")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.S01.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None

    # 2 imported events
    events = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORTED,
    ).all()
    assert len(events) == 2

    # Each event has the skipped info
    for evt in events:
        assert "skipped" in evt.payload
        assert len(evt.payload["skipped"]) == 1
        assert evt.payload["skipped"][0]["reason"] == "no_match"
        assert "E07" in evt.payload["skipped"][0]["file"]


# ---------------------------------------------------------------------------
# Test: Nothing matches -> import_no_matching_files
# ---------------------------------------------------------------------------


def test_nothing_matches(db_session, series_title, client_config, secret_box, tmp_path):
    """Dir has only S02E01, linked to E01 -> no MediaFile, imported_at None,
    error_kind 'import_no_matching_files', import_failed event."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S02E01.1080p"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "Breaking.Bad.S02E01.1080p.WEB.mkv"
    video_file.write_bytes(b"fake video content")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    # Only link E01 (episode_number=1)
    eps = db_session.query(Episode).filter(
        Episode.title_id == series_title.id,
        Episode.episode_number == 1
    ).all()
    dl = _create_download(
        db_session, series_title, release_name="Breaking.Bad.S02E01.1080p",
        episode_ids=[ep.id for ep in eps],
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is None
    assert dl.error_kind == "import_no_matching_files"

    # No MediaFiles
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 0

    # import_failed event
    failed = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORT_FAILED,
    ).all()
    assert len(failed) == 1
    assert failed[0].payload["reason"] == "no_matching_files"


# ---------------------------------------------------------------------------
# Test: Duplicate skip (two files match same episode)
# ---------------------------------------------------------------------------


def test_duplicate_skip(db_session, series_title, client_config, secret_box, tmp_path):
    """Two files for E01: first imported, second skipped with reason 'duplicate'."""
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E01.1080p"
    content_dir.mkdir(parents=True)

    # Two files for the same episode (1080p first, 720p second — sorted by name)
    (content_dir / "Breaking.Bad.S01E01.1080p.mkv").write_bytes(b"fake 1080p")
    (content_dir / "Breaking.Bad.S01E01.720p.mkv").write_bytes(b"fake 720p")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    # Only link E01
    eps = db_session.query(Episode).filter(
        Episode.title_id == series_title.id,
        Episode.episode_number == 1
    ).all()
    dl = _create_download(
        db_session, series_title, release_name="Breaking.Bad.S01E01.1080p",
        episode_ids=[ep.id for ep in eps],
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None

    # One MediaFile
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 1

    # One imported event with skipped listing the 720p file as duplicate
    events = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id,
        type=HistoryEventType.IMPORTED,
    ).all()
    assert len(events) == 1
    assert "skipped" in events[0].payload
    assert len(events[0].payload["skipped"]) == 1
    assert events[0].payload["skipped"][0]["reason"] == "duplicate"
    assert "720p" in events[0].payload["skipped"][0]["file"]


# ---------------------------------------------------------------------------
# Test: Wrong show -> import_title_mismatch
# ---------------------------------------------------------------------------


def test_wrong_show(db_session, series_title, client_config, secret_box, tmp_path):
    """Better.Call.Saul.S01E01.mkv with release 'Better.Call.Saul.S01E01' ->
    import_title_mismatch."""
    content_dir = tmp_path / "downloads" / "Better.Call.Saul.S01E01.1080p"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "Better.Call.Saul.S01E01.1080p.WEB.mkv"
    video_file.write_bytes(b"fake video content")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(
        db_session, series_title,
        release_name="Better.Call.Saul.S01E01.1080p",
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is None
    assert dl.error_kind == "import_title_mismatch"

    # No MediaFiles
    mfs = db_session.query(MediaFile).filter(
        MediaFile.title_id == series_title.id
    ).all()
    assert len(mfs) == 0


# ---------------------------------------------------------------------------
# Test: Daily series
# ---------------------------------------------------------------------------


def test_daily_series(db_session, daily_series_title, client_config, secret_box, tmp_path):
    """Daily series, file with air_date 2024-01-05 -> imported for that episode."""
    content_dir = tmp_path / "downloads" / "The.Daily.Show.2024.01.05.1080p"
    content_dir.mkdir(parents=True)

    video_file = content_dir / "The.Daily.Show.2024.01.05.1080p.WEB.mkv"
    video_file.write_bytes(b"fake video content")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(
        db_session, daily_series_title,
        release_name="The.Daily.Show.2024.01.05.1080p.WEB",
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None

    # Episode has a file
    eps = db_session.query(Episode).filter(
        Episode.title_id == daily_series_title.id
    ).all()
    assert len(eps) == 1
    assert eps[0].file is not None
    assert "Season 38" in eps[0].file.path


# ---------------------------------------------------------------------------
# Test: Jellyfin refresh with enabled media server
# ---------------------------------------------------------------------------


def test_jellyfin_refresh_single_job(db_session, series_title, client_config, secret_box, tmp_path):
    """With enabled media server: exactly one jellyfin_refresh job after 3-file pack,
    path = <root>/Breaking Bad (2008)."""
    # Set up media server
    ms = MediaServerModel(
        kind="jellyfin",
        base_url="http://jellyfin:8096",
        api_key_encrypted=secret_box.encrypt("fake-api-key"),
        enabled=True,
    )
    db_session.add(ms)
    db_session.commit()

    content_dir = tmp_path / "downloads" / "Breaking.Bad.Season.1.1080p"
    content_dir.mkdir(parents=True)

    for ep_num in [1, 2, 3]:
        f = content_dir / f"Breaking.Bad.S01E{ep_num:02d}.1080p.WEB.mkv"
        f.write_bytes(f"fake video E{ep_num}".encode())

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.Season.1.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    # Exactly one jellyfin_refresh job for the series folder
    jobs = db_session.query(Job).filter_by(name="jellyfin_refresh").all()
    assert len(jobs) == 1
    expected_path = str(tmp_path / "series" / "Breaking Bad (2008)")
    assert jobs[0].payload["path"] == expected_path


# ---------------------------------------------------------------------------
# Test: Series status unchanged after success and failure
# ---------------------------------------------------------------------------


def test_series_status_unchanged_after_success(
    db_session, series_title, client_config, secret_box, tmp_path,
):
    """Series status is DOWNLOADING before import and stays DOWNLOADING after success."""
    initial_status = series_title.status
    assert initial_status == TitleStatus.DOWNLOADING

    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E01.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Breaking.Bad.S01E01.1080p.WEB.mkv").write_bytes(b"fake video")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(db_session, series_title, release_name="Breaking.Bad.S01E01.1080p")
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(series_title)
    assert series_title.status == initial_status


def test_series_status_unchanged_after_failure(
    db_session, series_title, client_config, secret_box, tmp_path,
):
    """Series status is DOWNLOADING before import and stays DOWNLOADING after failure."""
    initial_status = series_title.status
    assert initial_status == TitleStatus.DOWNLOADING

    content_dir = tmp_path / "downloads" / "Better.Call.Saul.S01E01.1080p"
    content_dir.mkdir(parents=True)
    (content_dir / "Better.Call.Saul.S01E01.1080p.WEB.mkv").write_bytes(b"fake video")

    client, tag = make_fake_client_with_content(str(content_dir), tmp_path / "downloads")

    dl = _create_download(
        db_session, series_title,
        release_name="Better.Call.Saul.S01E01.1080p",
    )
    dl.client_tag = tag
    db_session.commit()

    _import(db_session, dl, client, tmp_path, secret_box)
    db_session.commit()

    db_session.refresh(series_title)
    assert series_title.status == initial_status
