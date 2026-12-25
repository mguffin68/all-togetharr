"""Task B1: live queue status overlay and per-row poll errors (Gitea #22).

Covers:
  - GET /api/v1/downloads with state=active: live overlay from client
  - No client configured -> DB values; client build error -> DB values, 200
  - get_by_tag raising on first row -> DB values for all, 200
  - get_by_tag returning None -> DB values
  - Other client_kind rows not looked up; state=all never builds client
  - Time budget: get_by_tag advancing past 2s -> later rows keep DB values
  - Monitor per-row errors: one fails + one succeeds -> row 2 updated, not failed
  - Monitor: all rows fail -> client recorded as failed
"""

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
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
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


def make_fake_client(tag_map=None, raise_on_get=None, lifecycle=None):
    _tag_map = tag_map or {}
    _raise = raise_on_get

    class FakeClient:
        def __init__(self, *a, **kw):
            if lifecycle is not None:
                lifecycle["constructed"] += 1

        def __enter__(self):
            if lifecycle is not None:
                lifecycle["entered"] += 1
            return self

        def __exit__(self, *a):
            if lifecycle is not None:
                lifecycle["exited"] += 1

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
# Helper: create an active download (uses db_session fixture)
# ---------------------------------------------------------------------------


def _create_active_download(db, title, indexer,
                            state="downloading", progress=0.0,
                            client_kind="qbittorrent", client_tag=None):
    if client_tag is None:
        client_tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title.id,
        client_kind=client_kind,
        client_tag=client_tag,
        release_name=f"Test.Release.{uuid.uuid4().hex[:8]}",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="1080p",
        size_bytes=2_000_000_000,
        state=state,
        progress=progress,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db.add(d)
    db.commit()
    db.refresh(d)
    return d


# ---------------------------------------------------------------------------
# Helper: login helper for route tests
# ---------------------------------------------------------------------------


def _override_qb_factory(client, routes_mod, factory):
    # Route tests create their config with a test-only Fernet key; replace it
    # with the app key so the real request-thread decrypt step is exercised.
    with client.app.state.session_factory() as db:
        config = db.query(DownloadClientModel).first()
        if config is not None:
            config.password_encrypted = client.app.state.secret_box.encrypt("qbpass")
            db.commit()
    client.app.dependency_overrides[routes_mod.get_qbittorrent_factory] = lambda: factory


def _login(client, session, name="Mike"):
    from all_togetharr.platform.auth.models import Role
    from all_togetharr.platform.auth.users import create_user
    create_user(session, name, Role.ADMIN, password=PASSWORD)
    session.commit()
    r = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert r.status_code == 200
    return client


# ---------------------------------------------------------------------------
# Route helpers: create data within the TestClient's session
# ---------------------------------------------------------------------------


def _setup_route_data(session, client_config=None):
    """Create a title, indexer, download, and client config within the same session."""
    import all_togetharr.models  # noqa: F401 - ensure models are loaded
    from all_togetharr.catalog.models import Title, TitleType

    # Create client config if provided
    if client_config is not None:
        cc = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=client_config.password_encrypted,
            category="movies",
            enabled=True,
        )
        session.add(cc)
        session.commit()
        session.refresh(cc)

    # Create indexer
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=API_KEY,  # plain text for test
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)

    # Create title
    t = Title(type=TitleType.MOVIE, tmdb_id=9999, name="Test Movie", year=2024)
    session.add(t)
    session.commit()
    session.refresh(t)

    # Create download
    d = Download(
        title_id=t.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Test.Release",
        indexer_id=idx.id,
        indexer_name="TestIndexer",
        quality="1080p",
        size_bytes=2_000_000_000,
        state="downloading",
        progress=0.02,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


def _setup_route_data_multi(session, client_config=None, tags=None, kinds=None):
    """Create multiple downloads within the same session."""
    import all_togetharr.models  # noqa: F401
    from all_togetharr.catalog.models import Title, TitleType

    if client_config is not None:
        cc = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=client_config.password_encrypted,
            category="movies",
            enabled=True,
        )
        session.add(cc)
        session.commit()
        session.refresh(cc)

    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=API_KEY,
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)

    t = Title(type=TitleType.MOVIE, tmdb_id=9999, name="Test Movie", year=2024)
    session.add(t)
    session.commit()
    session.refresh(t)

    tags = tags or ["tag-1", "tag-2"]
    kinds = kinds or ["qbittorrent", "qbittorrent"]

    downloads = []
    for i, (tag, kind) in enumerate(zip(tags, kinds, strict=False)):
        d = Download(
            title_id=t.id,
            client_kind=kind,
            client_tag=tag,
            release_name=f"Test.Release{i}",
            indexer_id=idx.id,
            indexer_name="TestIndexer",
            quality="1080p",
            size_bytes=2_000_000_000,
            state="downloading",
            progress=0.01 * (i + 1),
            grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
        )
        session.add(d)
        downloads.append(d)
    session.commit()
    for d in downloads:
        session.refresh(d)
    return downloads


# ---------------------------------------------------------------------------
# Tests: live overlay via route
# ---------------------------------------------------------------------------


def test_live_overlay_shows_client_values(session, client, client_config):
    """DB progress 0.02 + fake client reporting 0.45 -> response shows live values,
    DB row is still 0.02."""
    d = _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod
    status = DownloadStatus(
        hash="abc123", name="Test", state=DownloadState.DOWNLOADING,
        raw_state="downloading", progress=0.45,
        size_bytes=2_000_000_000, downloaded_bytes=900_000_000,
        eta_seconds=120, save_path="/downloads",
        content_path="/downloads/Test", category="movies",
        speed_bps=2_000_000,
    )
    lifecycle = {"constructed": 0, "entered": 0, "exited": 0}
    _override_qb_factory(
        client, routes_mod,
        lambda *args, **kwargs: make_fake_client(
            tag_map={d.client_tag: status}, lifecycle=lifecycle,
        ),
    )

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        item = items[0]
        # Live values from client
        assert item["progress"] == 0.45
        assert item["state"] == "downloading"
        assert item["speed_bps"] == 2_000_000
        assert item["eta_seconds"] == 120
        # DB unchanged
        row = session.get(Download, d.id)
        assert row.progress == 0.02
        assert lifecycle == {"constructed": 1, "entered": 1, "exited": 1}
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_overlay_passes_short_timeout_to_factory(session, client, client_config):
    _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod

    received = []
    fake_client = make_fake_client()

    def recording_factory(url, username, password, **kwargs):
        received.append(kwargs)
        return fake_client

    _override_qb_factory(client, routes_mod, recording_factory)
    try:
        _login(client, session)
        response = client.get("/api/v1/downloads")
        assert response.status_code == 200
        assert received and 0.5 <= received[0]["timeout"] <= 2.0
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_real_clients_honor_timeout_keyword():
    transport = httpx.MockTransport(lambda request: httpx.Response(200))
    qb_client = QBittorrentClient("http://qb", "user", "pass", transport=transport, timeout=1.25)
    engine_client = EmbeddedEngineClient(
        "http://engine", "user", "pass", transport=transport, timeout=1.5
    )
    try:
        assert qb_client._client.timeout.connect == 1.25
        assert engine_client._client.timeout.connect == 1.5
    finally:
        qb_client.close()
        engine_client.close()


def test_no_client_config_returns_db_values(session, client):
    """No client configured -> DB values."""
    session.query(DownloadClientModel).delete()
    session.commit()

    _setup_route_data(session, None)

    _login(client, session)
    r = client.get("/api/v1/downloads")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["progress"] == 0.02
    assert items[0]["state"] == "downloading"


def test_client_build_error_returns_db_values(session, client, client_config):
    """Client build error -> DB values, 200."""
    _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod

    def failing_factory(*args, **kwargs):
        raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)

    _override_qb_factory(client, routes_mod, failing_factory)

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["progress"] == 0.02
        assert items[0]["state"] == "downloading"
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


@pytest.mark.parametrize(
    "error",
    [
        DownloadClientError(DownloadClientErrorKind.UNREACHABLE),
        httpx.ConnectError("connection failed"),
        httpx.ReadTimeout("read timed out"),
    ],
)
def test_get_by_tag_error_returns_db_values(session, client, client_config, error):
    """Client and HTTP errors from get_by_tag -> DB values, 200."""
    _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod
    lifecycle = {"constructed": 0, "entered": 0, "exited": 0}
    _override_qb_factory(
        client, routes_mod,
        lambda *args, **kwargs: make_fake_client(
            raise_on_get=error, lifecycle=lifecycle,
        ),
    )

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["progress"] == 0.02
        assert lifecycle == {"constructed": 1, "entered": 1, "exited": 1}
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_get_by_tag_returns_none_keeps_db(session, client, client_config):
    """get_by_tag returning None -> DB values."""
    _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod
    _override_qb_factory(
        client, routes_mod, lambda *args, **kwargs: make_fake_client(tag_map={}),
    )

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["progress"] == 0.02
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_other_client_kind_not_looked_up(session, client, client_config):
    """Other client_kind rows are not looked up."""
    # Create download with embedded kind, but client is qbittorrent
    import all_togetharr.models  # noqa: F401
    from all_togetharr.catalog.models import Title, TitleType

    # Create client config
    cc = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=client_config.password_encrypted,
        category="movies",
        enabled=True,
    )
    session.add(cc)
    session.commit()
    session.refresh(cc)

    idx = Indexer(
        name="TestIndexer", base_url="https://i.example.com",
        api_key_encrypted=API_KEY, categories=[2000], priority=25, enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)

    t = Title(type=TitleType.MOVIE, tmdb_id=9999, name="Test Movie", year=2024)
    session.add(t)
    session.commit()
    session.refresh(t)

    d = Download(
        title_id=t.id, client_kind="embedded",
        client_tag="embedded-tag", release_name="Test.Release",
        indexer_id=idx.id, indexer_name="TestIndexer",
        quality="1080p", size_bytes=2_000_000_000,
        state="downloading", progress=0.02,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    session.add(d)
    session.commit()
    session.refresh(d)

    import all_togetharr.downloads.routes as routes_mod

    got_tag = []

    class TrackingClient:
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

    _override_qb_factory(
        client, routes_mod, lambda *args, **kwargs: TrackingClient(),
    )

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads")
        assert r.status_code == 200
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["progress"] == 0.02
        assert got_tag == []
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_state_all_never_builds_client(session, client, client_config):
    """state=all never builds a client."""
    _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod

    built = []

    def recording_factory(*args, **kwargs):
        built.append(True)
        return make_fake_client()

    _override_qb_factory(client, routes_mod, recording_factory)

    try:
        _login(client, session)
        r = client.get("/api/v1/downloads", params={"state": "all"})
        assert r.status_code == 200
        assert built == []
        items = r.json()["items"]
        assert len(items) == 1
        assert items[0]["progress"] == 0.02
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


def test_one_lookup_slot_skips_concurrent_request_then_recovers(session, client, client_config):
    """Concurrent requests skip a busy client, and later requests recover."""
    download = _setup_route_data(session, client_config)

    import all_togetharr.downloads.routes as routes_mod

    entered = threading.Event()
    release = threading.Event()
    closed = threading.Event()
    lifecycle = {"constructed": 0, "entered": 0, "exited": 0}
    factory_calls = []

    live_status = DownloadStatus(
        hash="abc123", name="Test", state=DownloadState.DOWNLOADING,
        raw_state="downloading", progress=0.45,
        size_bytes=2_000_000_000, downloaded_bytes=900_000_000,
        eta_seconds=120, save_path="/downloads",
        content_path="/downloads/Test", category="movies", speed_bps=2_000_000,
    )

    class FirstBlockingClient:
        def __enter__(self):
            lifecycle["entered"] += 1
            return self

        def __exit__(self, *args):
            lifecycle["exited"] += 1
            closed.set()

        def get_by_tag(self, tag):
            entered.set()
            release.wait()
            return None

    def factory(*args, **kwargs):
        factory_calls.append((args, kwargs))
        if len(factory_calls) == 1:
            lifecycle["constructed"] += 1
            return FirstBlockingClient()
        return make_fake_client(tag_map={download.client_tag: live_status}, lifecycle=lifecycle)

    _override_qb_factory(client, routes_mod, factory)
    first_response = {}
    request_thread = None

    def first_request():
        first_response["response"] = client.get("/api/v1/downloads")

    try:
        _login(client, session)
        request_thread = threading.Thread(target=first_request)
        request_thread.start()
        assert entered.wait(timeout=1.0)

        started = time.monotonic()
        second = client.get("/api/v1/downloads")
        elapsed = time.monotonic() - started
        assert second.status_code == 200
        assert second.json()["items"][0]["progress"] == 0.02
        assert elapsed < 0.5
        assert len(factory_calls) == 1

        request_thread.join(timeout=2.5)
        assert not request_thread.is_alive()
        assert first_response["response"].status_code == 200
        assert first_response["response"].json()["items"][0]["progress"] == 0.02

        release.set()
        assert closed.wait(timeout=1.0)
        third = client.get("/api/v1/downloads")
        assert third.status_code == 200
        assert third.json()["items"][0]["progress"] == 0.45
        assert len(factory_calls) == 2
        assert factory_calls[0][0] == (
            "https://qb.example.com", "qbuser", "qbpass",
        )
        assert factory_calls[0][1] == {"timeout": 2.0}
        assert lifecycle == {"constructed": 2, "entered": 2, "exited": 2}
    finally:
        release.set()
        if request_thread is not None:
            request_thread.join(timeout=3.0)
        closed.wait(timeout=1.0)
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)


# ---------------------------------------------------------------------------
# Tests: monitor per-row errors
# ---------------------------------------------------------------------------


def test_monitor_one_row_fails_second_succeeds(db_session, title_session,
                                                client_config, indexer, secret_box):
    """Two active rows: first raises DownloadClientError, second returns 0.6.
    Row 2 has 0.6 (committed), row 1 unchanged, client NOT recorded as failed."""
    d1 = _create_active_download(db_session, title_session, indexer,
                                  state="downloading", progress=0.1)
    d2 = _create_active_download(db_session, title_session, indexer,
                                  state="downloading", progress=0.2)

    initial_failures = client_config.consecutive_failures

    def make_client_for_monitor():
        call_count = [0]

        class SelectiveClient:
            def __init__(self, *a, **kw):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def get_by_tag(self, tag):
                call_count[0] += 1
                if tag == d1.client_tag:
                    raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
                # Second row succeeds
                return DownloadStatus(
                    hash="abc", name="Test", state=DownloadState.DOWNLOADING,
                    raw_state="downloading", progress=0.6,
                    size_bytes=2_000_000_000, downloaded_bytes=1_200_000_000,
                    eta_seconds=60, save_path="/downloads",
                    content_path="/downloads/Test", category="movies",
                    speed_bps=1_000_000,
                )

            def add(self, request):
                pass

            def remove(self, hash, *, delete_files=False):
                pass

            def version(self):
                return "4.6.0"

            def ensure_category(self, name):
                pass

        return SelectiveClient()

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_client_for_monitor(),
        now=datetime.now(UTC),
    )
    db_session.commit()

    row1 = db_session.get(Download, d1.id)
    row2 = db_session.get(Download, d2.id)

    # Row 1 unchanged
    assert row1.progress == 0.1
    assert row1.state == "downloading"

    # Row 2 updated
    assert row2.progress == 0.6
    assert row2.state == "downloading"

    # Client NOT recorded as failed (only one row failed)
    db_session.refresh(client_config)
    assert client_config.consecutive_failures == initial_failures


def test_monitor_none_result_is_not_a_poll_failure(db_session, title_session,
                                                     client_config, indexer, secret_box):
    """A missing torrent is a successful lookup even beside one raised error."""
    missing = _create_active_download(db_session, title_session, indexer, progress=0.1)
    errored = _create_active_download(db_session, title_session, indexer, progress=0.2)
    missing.grabbed_at = datetime.now(UTC)
    db_session.commit()
    initial_failures = client_config.consecutive_failures

    class MixedClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get_by_tag(self, tag):
            if tag == missing.client_tag:
                return None
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: MixedClient(),
        now=datetime.now(UTC),
    )

    db_session.refresh(missing)
    db_session.refresh(errored)
    db_session.refresh(client_config)
    assert missing.state == "downloading"  # within missing-grace period
    assert errored.progress == 0.2
    assert client_config.consecutive_failures == initial_failures


def test_monitor_all_rows_fail_records_failure(db_session, title_session,
                                                client_config, indexer, secret_box):
    """Both rows raising -> client recorded as failed."""
    d1 = _create_active_download(db_session, title_session, indexer,
                                  state="downloading", progress=0.1)
    d2 = _create_active_download(db_session, title_session, indexer,
                                  state="downloading", progress=0.2)

    initial_failures = client_config.consecutive_failures

    error = DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(raise_on_get=error),
        now=datetime.now(UTC),
    )
    db_session.commit()

    # Rows unchanged
    row1 = db_session.get(Download, d1.id)
    row2 = db_session.get(Download, d2.id)
    assert row1.progress == 0.1
    assert row2.progress == 0.2

    # Client recorded as failed
    db_session.refresh(client_config)
    assert client_config.consecutive_failures == initial_failures + 1
