"""Task F1a: Store and serve download speed and ETA."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.client import (
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.indexers.models import Indexer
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
def indexer(db_session, secret_box):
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
def title_session(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def active_download(db_session, title_session, indexer, client_config):
    """A download in 'queued' state, committed and refreshed."""
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Test.Movie.2024.1080p",
        release_guid="http://example.com/release",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="queued",
        progress=0.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


@pytest.fixture()
def downloading_download(db_session, title_session, indexer, client_config):
    """A download in 'downloading' state with title in DOWNLOADING."""
    title_session.status = TitleStatus.DOWNLOADING
    db_session.commit()
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Down.Movie.2024.1080p",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="downloading",
        progress=0.5,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


# ---------------------------------------------------------------------------
# Helpers — fake client
# ---------------------------------------------------------------------------


def make_fake_client(tag_map=None, raise_on_get=None):
    """Return a fake DownloadClient instance."""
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


# ---------------------------------------------------------------------------
# Test _parse_torrent with speed_bps
# ---------------------------------------------------------------------------


def test_parse_torrent_dlspeed_value():
    """Test that _parse_torrent correctly parses dlspeed value."""
    from all_togetharr.downloads.qbittorrent import _parse_torrent
    
    data = {
        "name": "Test.Movie.2024.1080p",
        "hash": "abc123def456789",
        "state": "downloading",
        "progress": 0.5,
        "total_size": 3500000000,
        "downloaded": 1750000000,
        "eta": 3600,
        "dlspeed": 2621440,
        "save_path": "/downloads/The Matrix 2024",
        "content_path": "/downloads/The Matrix 2024/The.Matrix.2024.1080p.mkv",
        "category": "movies",
    }
    
    status = _parse_torrent(data)
    assert status.speed_bps == 2621440


def test_parse_torrent_missing_dlspeed():
    """Test that _parse_torrent correctly handles missing dlspeed."""
    from all_togetharr.downloads.qbittorrent import _parse_torrent
    
    data = {
        "name": "Test.Movie.2024.1080p",
        "hash": "abc123def456789",
        "state": "downloading",
        "progress": 0.5,
        "total_size": 3500000000,
        "downloaded": 1750000000,
        "eta": 3600,
        "save_path": "/downloads/The Matrix 2024",
        "content_path": "/downloads/The Matrix 2024/The.Matrix.2024.1080p.mkv",
        "category": "movies",
    }
    
    status = _parse_torrent(data)
    assert status.speed_bps is None


def test_parse_torrent_negative_dlspeed():
    """Test that _parse_torrent correctly handles negative dlspeed."""
    from all_togetharr.downloads.qbittorrent import _parse_torrent
    
    data = {
        "name": "Test.Movie.2024.1080p",
        "hash": "abc123def456789",
        "state": "downloading",
        "progress": 0.5,
        "total_size": 3500000000,
        "downloaded": 1750000000,
        "eta": 3600,
        "dlspeed": -1,
        "save_path": "/downloads/The Matrix 2024",
        "content_path": "/downloads/The Matrix 2024/The.Matrix.2024.1080p.mkv",
        "category": "movies",
    }
    
    status = _parse_torrent(data)
    assert status.speed_bps is None


# ---------------------------------------------------------------------------
# Test monitor poll with speed and ETA
# ---------------------------------------------------------------------------


def test_monitor_poll_sets_speed_and_eta(db_session, downloading_download, client_config,
                                         indexer, secret_box):
    """Test that monitor_downloads correctly sets speed_bps and eta_seconds during polling."""
    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.DOWNLOADING,
        raw_state="downloading",
        progress=0.65,
        size_bytes=2_000_000_000,
        downloaded_bytes=1_300_000_000,
        eta_seconds=120,
        speed_bps=1000,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={downloading_download.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, downloading_download.id)
    assert row.speed_bps == 1000
    assert row.eta_seconds == 120


def test_monitor_poll_clears_speed_and_eta_on_completion(db_session, downloading_download,
                                                         client_config, indexer, secret_box):
    """Test that monitor_downloads clears speed_bps and eta_seconds when download completes."""
    # First poll with downloading status
    downloading_status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.DOWNLOADING,
        raw_state="downloading",
        progress=0.65,
        size_bytes=2_000_000_000,
        downloaded_bytes=1_300_000_000,
        eta_seconds=120,
        speed_bps=1000,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )
    
    client = make_fake_client(tag_map={downloading_download.client_tag: downloading_status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()
    
    # Verify speed and eta were set
    row = db_session.get(Download, downloading_download.id)
    assert row.speed_bps == 1000
    assert row.eta_seconds == 120

    # Second poll with completed status - should clear speed and eta
    completed_status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.COMPLETED,
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=None,
        speed_bps=None,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={downloading_download.client_tag: completed_status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, downloading_download.id)
    assert row.speed_bps is None
    assert row.eta_seconds is None


# ---------------------------------------------------------------------------
# Test migration 0020 upgrade and downgrade
# ---------------------------------------------------------------------------


def test_migration_0020_upgrade_downgrade(settings, tmp_path, monkeypatch):
    """Migration 0020 adds and removes speed_bps and eta_seconds cleanly."""
    from alembic import command
    from sqlalchemy import inspect as sa_inspect

    from all_togetharr.platform.migrations import alembic_config

    def download_columns():
        return {c["name"] for c in sa_inspect(engine).get_columns("downloads")}

    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    assert {"speed_bps", "eta_seconds"} <= download_columns()

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0019_media_server")
    assert not {"speed_bps", "eta_seconds"} & download_columns()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    assert {"speed_bps", "eta_seconds"} <= download_columns()

    engine.dispose()
