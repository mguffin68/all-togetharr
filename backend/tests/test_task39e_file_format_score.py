"""Task 39e: carry release format_score onto imported MediaFile custom_format_score."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import MediaFile, RootFolder, Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import DownloadStatus
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.importer.service import import_download
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"
PASSWORD = "correct horse battery"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


@pytest.fixture()
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def root_folder(db_session, tmp_path):
    folder = RootFolder(path=str(tmp_path / "movies"))
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


@pytest.fixture()
def title_session(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=1,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


# ---------------------------------------------------------------------------
# Helpers – fake client
# ---------------------------------------------------------------------------


def make_fake_client(tag_map=None, raise_on_get=None):
    _tag_map = tag_map or {}
    _raise = raise_on_get

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag: str):
            if _raise:
                raise _raise
            return _tag_map.get(tag)

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    return FakeClient()


def seed_title(client, name="Test Movie", year=2024):
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=9999,
            name=name,
            year=year,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        return t


def seed_release(client, title_id, format_score=0, accepted=True, **kwargs):
    with client.app.state.session_factory() as db_session:
        r = Release(
            title_id=title_id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/release",
            name=f"Movie.Name.{title_id}.2024.1080p.WEB-DL.x264",
            size_bytes=2_000_000_000,
            seeders=10,
            peers=2,
            download_url_encrypted=None,
            magnet_url="magnet:?xt=urn:btih:default",
            quality="Web-DL-1080p",
            accepted=accepted,
            rejections=(
                [{"code": "quality_not_allowed", "message": "Not allowed"}]
                if not accepted
                else []
            ),
            flags=["freeleech"],
            format_score=format_score,
            **kwargs,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        return r


def seed_indexer(client):
    with client.app.state.session_factory() as db_session:
        secret_box = client.app.state.secret_box
        idx = Indexer(
            name="TestIndexer",
            base_url="https://indexer.example.com",
            api_key_encrypted=secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        return idx


def seed_client_config(client):
    with client.app.state.session_factory() as db_session:
        secret_box = client.app.state.secret_box
        c = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=secret_box.encrypt("qbpass"),
            category="movies",
            enabled=True,
        )
        db_session.add(c)
        db_session.commit()


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


# ---------------------------------------------------------------------------
# Grab: format_score carried onto Download
# ---------------------------------------------------------------------------


def test_grab_release_format_score_carry(admin, session):
    """A Release with format_score=150 produces a Download with format_score=150."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    release = seed_release(admin, title.id, format_score=150)

    def mock_fetcher(url):
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet="magnet:?xt=urn:btih:test")

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher
    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab")
    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    download = session.query(Download).first()
    assert download is not None
    assert download.format_score == 150


# ---------------------------------------------------------------------------
# Import: Download format_score carried onto MediaFile custom_format_score
# ---------------------------------------------------------------------------


def test_import_download_format_score(db_session, tmp_path, secret_box, title_session,
                                       root_folder, client_config):
    """A completed Download with format_score=150 creates a MediaFile with
    custom_format_score=150."""
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        score=50,
        format_score=150,
        accepted=True,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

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

    now = datetime.now(UTC)
    client = make_fake_client(tag_map={tag: status})

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()

    media_files = db_session.query(MediaFile).filter_by(title_id=title_session.id).all()
    assert len(media_files) == 1
    assert media_files[0].custom_format_score == 150


# ---------------------------------------------------------------------------
# Upgrade import: new MediaFile gets new download's format_score
# ---------------------------------------------------------------------------


def test_upgrade_import_format_score(db_session, tmp_path, secret_box, root_folder,
                                      client_config):
    """When an existing MediaFile is replaced, the new one gets the new download's format_score."""
    now = datetime.now(UTC)

    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=root_folder.id,
    )
    db_session.add(title)
    db_session.commit()
    db_session.refresh(title)

    # Create old file at the destination
    dest_dir = tmp_path / "movies" / "Test Movie (2024)"
    dest_dir.mkdir(parents=True)
    old_file = dest_dir / "Test Movie (2024) [WEBRip-1080p].mkv"
    old_file.write_bytes(b"old content")

    old_media = MediaFile(
        title_id=title.id,
        path=str(old_file),
        size=12,
        quality="WEBRip-1080p",
        custom_format_score=50,
    )
    db_session.add(old_media)
    db_session.commit()

    # Set up download with new format_score
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    new_video = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    new_video.write_bytes(b"new video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        score=50,
        format_score=200,
        accepted=True,
        state="completed",
        progress=1.0,
        grabbed_at=now - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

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

    recycle_dir = tmp_path / "recycle"
    client = make_fake_client(tag_map={tag: status})

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=recycle_dir,
        now=now,
    )
    db_session.commit()

    media_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(media_files) == 1
    assert media_files[0].custom_format_score == 200


# ---------------------------------------------------------------------------
# Migration 0023
# ---------------------------------------------------------------------------


def test_migration_0023_upgrade_downgrade(tmp_path, settings):
    """Migration adds downloads.format_score with server_default '0'; downgrade removes it."""
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    from sqlalchemy import inspect as sa_inspect
    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "format_score" in download_cols

    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0022_format_scores")

    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "format_score" not in download_cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "format_score" in download_cols

    engine.dispose()
