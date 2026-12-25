"""Task 29b: Monitor job — tests for monitor_downloads and main.py registration."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.blocklist import BlocklistEntry
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import (
    STALL_TIMEOUT,
    monitor_downloads,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.jobs.models import Job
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
# Progress update and hash fill
# ---------------------------------------------------------------------------


def test_progress_update_and_hash_fill(db_session, active_download, client_config,
                                       indexer, secret_box):
    """get_by_tag returning a status updates hash, progress and state."""
    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.DOWNLOADING,
        raw_state="downloading",
        progress=0.65,
        size_bytes=2_000_000_000,
        downloaded_bytes=1_300_000_000,
        eta_seconds=120,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={active_download.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.client_hash == "abc123"
    assert row.progress == 0.65
    assert row.state == "downloading"


# ---------------------------------------------------------------------------
# Completed download
# ---------------------------------------------------------------------------


def test_completed_enqueues_import_job(db_session, active_download, client_config,
                                       indexer, secret_box):
    """COMPLETED sets progress to 1.0, title to IMPORTING, enqueues import_download."""
    now = datetime.now(UTC)
    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.COMPLETED,
        raw_state="completed",
        progress=0.99,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={active_download.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.progress == 1.0
    assert row.state == "completed"

    title = db_session.get(Title, active_download.title_id)
    assert title.status == TitleStatus.IMPORTING

    import_job = db_session.query(Job).filter_by(name="import_download").first()
    assert import_job is not None
    assert import_job.payload == {"download_id": active_download.id}
    assert import_job.max_attempts == 3


def test_completed_next_poll_skips(db_session, title_session, client_config, indexer,
                                   secret_box):
    """After completion the row is 'completed' so the next poll skips it."""
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Skip.Movie.2024.1080p",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    got_tag = []

    class TrackingClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
            got_tag.append(tag)
            return None

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: TrackingClient(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    assert got_tag == []

    import_jobs = db_session.query(Job).filter_by(name="import_download").all()
    assert len(import_jobs) == 0


# ---------------------------------------------------------------------------
# Error leads to failed, blocklisted, download_failed, title back to approved
# ---------------------------------------------------------------------------


def test_error_fails_download(db_session, downloading_download, client_config,
                              secret_box):
    """DownloadState.ERROR -> failed, blocklisted, download_failed, title back to APPROVED."""
    status = DownloadStatus(
        hash="abc123",
        name="Err.Movie.2024.1080p",
        state=DownloadState.ERROR,
        raw_state="error",
        progress=0.3,
        size_bytes=2_000_000_000,
        downloaded_bytes=600_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Err.Movie.2024.1080p",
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
    assert row.state == "failed"
    assert row.error_kind == "client_error"

    title = db_session.get(Title, downloading_download.title_id)
    assert title.status == TitleStatus.APPROVED

    blocklist = db_session.query(BlocklistEntry).filter_by(
        title_id=downloading_download.title_id,
    ).all()
    assert len(blocklist) == 1
    assert blocklist[0].reason == "client_error"

    event = db_session.query(HistoryEvent).filter_by(
        title_id=downloading_download.title_id, type="download_failed"
    ).first()
    assert event is not None
    assert event.payload["download_id"] == downloading_download.id
    assert event.payload["reason"] == "client_error"


# ---------------------------------------------------------------------------
# Stalled: under timeout stays stalled, over it fails, moving clears stalled_since
# ---------------------------------------------------------------------------


def test_stalled_under_timeout(db_session, active_download, client_config,
                               secret_box):
    """Stalled under the timeout stays stalled; stalled_since is set."""
    now = datetime.now(UTC)
    status = DownloadStatus(
        hash="abc123",
        name="Stall.Movie.2024.1080p",
        state=DownloadState.STALLED,
        raw_state="stalledDL",
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Stall.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={active_download.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + timedelta(hours=3),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None
    assert db_session.query(BlocklistEntry).count() == 0


def test_stalled_over_timeout_fails(db_session, active_download, client_config,
                                    secret_box):
    """Stalled past stall_timeout -> failed."""
    now = datetime.now(UTC)
    status = DownloadStatus(
        hash="abc123",
        name="Stall.Movie.2024.1080p",
        state=DownloadState.STALLED,
        raw_state="stalledDL",
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Stall.Movie.2024.1080p",
        category="movies",
    )

    client = make_fake_client(tag_map={active_download.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + STALL_TIMEOUT + timedelta(seconds=1),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "failed"
    assert row.error_kind == "stalled"


def test_moving_clears_stalled_since(db_session, active_download, client_config,
                                     secret_box):
    """When a stalled download starts downloading again, stalled_since is cleared."""
    now = datetime.now(UTC)
    stalled_status = DownloadStatus(
        hash="abc123",
        name="Stall.Movie.2024.1080p",
        state=DownloadState.STALLED,
        raw_state="stalledDL",
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Stall.Movie.2024.1080p",
        category="movies",
    )

    downloading_status = DownloadStatus(
        hash="abc123",
        name="Stall.Movie.2024.1080p",
        state=DownloadState.DOWNLOADING,
        raw_state="downloading",
        progress=0.41,
        size_bytes=2_000_000_000,
        downloaded_bytes=820_000_000,
        eta_seconds=100,
        save_path="/downloads",
        content_path="/downloads/Stall.Movie.2024.1080p",
        category="movies",
    )

    first_client = make_fake_client(tag_map={active_download.client_tag: stalled_status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: first_client,
        now=now,
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.stalled_since is not None

    second_client = make_fake_client(tag_map={active_download.client_tag: downloading_status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: second_client,
        now=now + timedelta(minutes=1),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "downloading"
    assert row.stalled_since is None


# ---------------------------------------------------------------------------
# Missing: inside grace stays as-is, after grace fails
# ---------------------------------------------------------------------------


def test_missing_inside_grace(db_session, active_download, client_config,
                              secret_box):
    """Download missing from client within missing_grace is left alone."""
    client = make_fake_client(tag_map={active_download.client_tag: None})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "queued"
    assert db_session.query(BlocklistEntry).count() == 0


def test_missing_after_grace_fails(db_session, client_config, indexer, secret_box):
    """Download missing past missing_grace is failed."""
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=8888,
        name="Missing Movie",
        year=2024,
        status=TitleStatus.DOWNLOADING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)

    old_time = datetime.now(UTC) - timedelta(minutes=15)
    d = Download(
        title_id=t.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Missing.Movie.2024.1080p",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="queued",
        progress=0.0,
        grabbed_at=old_time,
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    client = make_fake_client(tag_map={d.client_tag: None})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, d.id)
    assert row.state == "failed"
    assert row.error_kind == "missing_from_client"

    title = db_session.get(Title, t.id)
    assert title.status == TitleStatus.APPROVED


# ---------------------------------------------------------------------------
# Client error changes no rows and increments consecutive_failures
# ---------------------------------------------------------------------------


def test_client_error_no_rows_changed(db_session, active_download, client_config,
                                      indexer, secret_box):
    """A DownloadClientError records failure, logs, and changes no download rows."""
    initial_state = active_download.state
    initial_failures = client_config.consecutive_failures

    error = DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    client = make_fake_client(raise_on_get=error)

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == initial_state
    assert row.error_kind is None

    db_session.refresh(client_config)
    assert client_config.consecutive_failures == initial_failures + 1


def test_secret_decrypt_error_records_failure(db_session, active_download,
                                              client_config, secret_box):
    """A SecretDecryptError during build_client records failure and changes no rows."""
    from all_togetharr.platform.secrets import SecretDecryptError

    class BadSecretBox:
        def decrypt(self, token):
            raise SecretDecryptError("key error")

    bad_box = BadSecretBox()

    monitor_downloads(
        db_session,
        secret_box=bad_box,
        client_factory=lambda u, k, p: make_fake_client(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    db_session.refresh(client_config)
    assert client_config.consecutive_failures == 1

    row = db_session.get(Download, active_download.id)
    assert row.state == "queued"


# ---------------------------------------------------------------------------
# No config or no active rows: no client calls
# ---------------------------------------------------------------------------


def test_no_config_returns_early(db_session, title_session, secret_box):
    """When no client config exists, monitor returns without building a client."""
    got_tag = []

    class TrackingClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
            got_tag.append(tag)
            return None

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: TrackingClient(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    assert got_tag == []


def test_disabled_config_returns_early(db_session, title_session, client_config,
                                       secret_box):
    """When the client is disabled, monitor returns without building a client."""
    client_config.enabled = False
    db_session.commit()

    got_tag = []

    class TrackingClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
            got_tag.append(tag)
            return None

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: TrackingClient(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    assert got_tag == []


def test_no_active_rows_returns_early(db_session, client_config, secret_box):
    """When there are no active downloads, monitor returns without building a client."""
    client_built = []

    class TrackingClient:
        def __init__(self, *a, **kw):
            client_built.append(True)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
            return None

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: TrackingClient(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    assert client_built == []


# ---------------------------------------------------------------------------
# create_app registers the handler and schedule
# ---------------------------------------------------------------------------


def test_create_app_registers_monitor(settings):
    """create_app registers the monitor_downloads handler and recurring schedule."""
    from all_togetharr.main import create_app

    app = create_app(settings)
    runner = app.state.job_runner

    assert "monitor_downloads" in runner._handlers
    assert "monitor_downloads" in runner._schedules

    sched = runner._schedules["monitor_downloads"]
    assert sched.name == "monitor_downloads"
    assert sched.interval == timedelta(seconds=60)
    assert sched.max_attempts == 1
