"""Task 40c: Blocklist API and immediate re-search after a failed download."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.downloads.models import BlocklistEntry, Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.secrets import SecretBox

PASSWORD = "correct horse battery"
API_KEY = "indexer-key-abcde-12345"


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
def manager(client):
    login_as(client, Role.MANAGER, name="Manager")
    return client


@pytest.fixture
def viewer(client):
    login_as(client, Role.VIEWER, name="Viewer")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def seed_blocklist_entry(session, title_id, indexer_id, name="Test Release", reason="client_error"):
    entry = BlocklistEntry(
        title_id=title_id,
        indexer_id=indexer_id,
        release_guid="http://example.com/guid-" + uuid.uuid4().hex[:8],
        release_name=name,
        reason=reason,
        download_id=None,
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


# ---------------------------------------------------------------------------
# GET /api/v1/blocklist
# ---------------------------------------------------------------------------


def test_get_blocklist_newest_first(manager, session):
    title = seed_title(manager, name="Blocklist Movie")
    idx = seed_indexer(manager)
    session.commit()

    seed_blocklist_entry(session, title.id, idx.id, name="Old Release", reason="old_reason")
    seed_blocklist_entry(session, title.id, idx.id, name="New Release", reason="new_reason")
    seed_blocklist_entry(session, title.id, idx.id, name="Middle Release", reason="middle_reason")

    response = manager.get("/api/v1/blocklist")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 50
    assert len(body["items"]) == 3

    # Newest first (by created_at desc, then id desc)
    for i in range(len(body["items"]) - 1):
        assert body["items"][i]["created_at"] >= body["items"][i + 1]["created_at"]

    # title_name present
    for item in body["items"]:
        assert item["title_name"] == "Blocklist Movie"
        assert item["title_id"] == title.id
        assert item["indexer_id"] == idx.id
        assert item["reason"] in ("old_reason", "new_reason", "middle_reason")


def test_get_blocklist_paging(manager, session):
    title = seed_title(manager, name="Paging Movie")
    idx = seed_indexer(manager)
    session.commit()

    seed_blocklist_entry(session, title.id, idx.id, name="Release 1")
    seed_blocklist_entry(session, title.id, idx.id, name="Release 2")
    seed_blocklist_entry(session, title.id, idx.id, name="Release 3")

    # page_size 2 -> 2 items, total 3
    response = manager.get("/api/v1/blocklist?page=1&page_size=2")
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 2
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 2

    # page 2 -> 1 item
    response = manager.get("/api/v1/blocklist?page=2&page_size=2")
    assert response.status_code == 200
    body = response.json()
    assert len(body["items"]) == 1
    assert body["total"] == 3
    assert body["page"] == 2


def test_get_blocklist_page_size_201_returns_422(manager):
    response = manager.get("/api/v1/blocklist?page_size=201")
    assert response.status_code == 422


def test_get_blocklist_viewer_role_returns_403(client):
    login_as(client, Role.VIEWER, name="Viewer")
    response = client.get("/api/v1/blocklist")
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# DELETE /api/v1/blocklist/{id}
# ---------------------------------------------------------------------------


def test_delete_one_blocklist_entry(manager, session):
    title = seed_title(manager, name="Delete One Movie")
    idx = seed_indexer(manager)
    session.commit()

    entry = seed_blocklist_entry(session, title.id, idx.id)
    entry_id = entry.id

    response = manager.delete(f"/api/v1/blocklist/{entry_id}")
    assert response.status_code == 204

    session.expire_all()
    assert session.get(BlocklistEntry, entry_id) is None


def test_delete_missing_blocklist_entry(manager):
    response = manager.delete("/api/v1/blocklist/999999")
    assert response.status_code == 404


# ---------------------------------------------------------------------------
# DELETE /api/v1/blocklist (all)
# ---------------------------------------------------------------------------


def test_delete_all_blocklist(admin, session):
    title = seed_title(admin, name="Delete All Movie")
    idx = seed_indexer(admin)
    session.commit()

    seed_blocklist_entry(session, title.id, idx.id, name="A")
    seed_blocklist_entry(session, title.id, idx.id, name="B")

    response = admin.delete("/api/v1/blocklist")
    assert response.status_code == 200
    body = response.json()
    assert body["deleted"] == 2

    assert session.query(BlocklistEntry).count() == 0


def test_delete_all_blocklist_manager_returns_403(manager, session):
    response = manager.delete("/api/v1/blocklist")
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Unblocking: search accepts the release again
# ---------------------------------------------------------------------------


def test_after_unblocking_search_accepts_release(manager, session, monkeypatch):
    """A blocklisted release is rejected; after deleting the blocklist entry, search accepts it."""
    import all_togetharr.indexers.routes as routes_mod

    title = seed_title(manager, name="Unblock Movie")
    idx = seed_indexer(manager)
    session.commit()

    # Add a blocklist entry
    seed_blocklist_entry(
        session, title.id, idx.id,
        name="Unblock Movie 2024 1080p WEB-DL x264",
        reason="client_error",
    )

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            from all_togetharr.indexers.torznab import Caps
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw):
            from all_togetharr.indexers.torznab import TorznabRelease
            return [
                TorznabRelease(
                    guid="http://example.com/unblock-guid",
                    title="Unblock Movie 2024 1080p WEB-DL x264",
                    size_bytes=1073741824,
                    seeders=10,
                    peers=5,
                    download_url="http://example.com/dl",
                    magnet_url="magnet:...",
                    published_at=None,
                    info_url="http://example.com/info",
                    flags=frozenset(),
                ),
            ]

    monkeypatch.setattr(routes_mod, "TorznabClient", MockClient)  # type: ignore

    # Before unblocking: release is rejected
    response = manager.get(f"/api/v1/titles/{title.id}/releases?refresh=true")
    assert response.status_code == 200
    body = response.json()
    releases = body["releases"]
    blocklisted_rel = next(r for r in releases if r["guid"] == "http://example.com/unblock-guid")
    assert blocklisted_rel["accepted"] is False
    assert any(r["code"] == "blocklisted" for r in blocklisted_rel["rejections"])

    # Delete the blocklist entry
    entry_id = session.query(BlocklistEntry).first().id
    response = manager.delete(f"/api/v1/blocklist/{entry_id}")
    assert response.status_code == 204

    # After unblocking: release is accepted
    response = manager.get(f"/api/v1/titles/{title.id}/releases?refresh=true")
    assert response.status_code == 200
    body = response.json()
    releases = body["releases"]
    blocklisted_rel = next(r for r in releases if r["guid"] == "http://example.com/unblock-guid")
    assert blocklisted_rel["accepted"] is True
    assert all(r["code"] != "blocklisted" for r in blocklisted_rel["rejections"])


# ---------------------------------------------------------------------------
# Monitor: immediate re-search after failure
# ---------------------------------------------------------------------------


@pytest.fixture()
def monitor_db_session(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from all_togetharr.platform.migrations import run_migrations
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def monitor_secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


@pytest.fixture()
def monitor_indexer(monitor_db_session, monitor_secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=monitor_secret_box.encrypt(API_KEY),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    monitor_db_session.add(idx)
    monitor_db_session.commit()
    monitor_db_session.refresh(idx)
    return idx


@pytest.fixture()
def monitor_client_config(monitor_db_session, monitor_secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=monitor_secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    monitor_db_session.add(c)
    monitor_db_session.commit()
    monitor_db_session.refresh(c)
    return c


@pytest.fixture()
def monitor_title_session(monitor_db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.DOWNLOADING,
    )
    monitor_db_session.add(t)
    monitor_db_session.commit()
    monitor_db_session.refresh(t)
    return t


def make_monitor_fake_client(tag_map=None):
    _tag_map = tag_map or {}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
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


def test_monitor_failure_creates_one_auto_search_job(
    monitor_db_session, monitor_title_session, monitor_indexer,
    monitor_client_config, monitor_secret_box,
):
    """A download that fails (stalled past timeout) creates one PENDING auto_search_title job."""
    from all_togetharr.downloads.monitor import STALL_TIMEOUT, monitor_downloads

    d = Download(
        title_id=monitor_title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Test.Movie.2024.1080p",
        indexer_id=monitor_indexer.id,
        indexer_name="TestIndexer",
        size_bytes=2_000_000_000,
        state="stalled",
        progress=0.4,
        grabbed_at=datetime.now(UTC) - timedelta(hours=7),
    )
    monitor_db_session.add(d)
    monitor_db_session.commit()
    monitor_db_session.refresh(d)

    now = datetime.now(UTC)
    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.STALLED,
        raw_state="stalledDL",
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_monitor_fake_client(tag_map={d.client_tag: status})

    # First stall: set stalled_since
    monitor_downloads(
        monitor_db_session,
        secret_box=monitor_secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    monitor_db_session.commit()

    # Second stall: past timeout -> fails, should enqueue auto_search_title
    monitor_downloads(
        monitor_db_session,
        secret_box=monitor_secret_box,
        client_factory=lambda u, k, p: client,
        now=now + STALL_TIMEOUT + timedelta(seconds=1),
    )
    monitor_db_session.commit()

    # Should have one PENDING auto_search_title job
    pending_jobs = (
        monitor_db_session.query(Job)
        .filter(Job.name == "auto_search_title", Job.status == "pending")
        .all()
    )
    assert len(pending_jobs) == 1
    assert pending_jobs[0].payload["title_id"] == monitor_title_session.id
    assert pending_jobs[0].max_attempts == 3


def test_monitor_second_failure_no_duplicate_job(
    monitor_db_session, monitor_title_session, monitor_indexer,
    monitor_client_config, monitor_secret_box,
):
    """A second failure for the same title while the job is still pending does not add another."""
    from all_togetharr.downloads.monitor import STALL_TIMEOUT, monitor_downloads

    d = Download(
        title_id=monitor_title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Test.Movie.2024.1080p",
        indexer_id=monitor_indexer.id,
        indexer_name="TestIndexer",
        size_bytes=2_000_000_000,
        state="stalled",
        progress=0.4,
        grabbed_at=datetime.now(UTC) - timedelta(hours=7),
    )
    monitor_db_session.add(d)
    monitor_db_session.commit()
    monitor_db_session.refresh(d)

    now = datetime.now(UTC)
    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state=DownloadState.STALLED,
        raw_state="stalledDL",
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Test.Movie.2024.1080p",
        category="movies",
    )

    client = make_monitor_fake_client(tag_map={d.client_tag: status})

    # First failure: stall timeout -> fails, enqueues auto_search_title
    monitor_downloads(
        monitor_db_session,
        secret_box=monitor_secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    monitor_db_session.commit()

    monitor_downloads(
        monitor_db_session,
        secret_box=monitor_secret_box,
        client_factory=lambda u, k, p: client,
        now=now + STALL_TIMEOUT + timedelta(seconds=1),
    )
    monitor_db_session.commit()

    # Second failure: same title, already pending -> no new job
    monitor_downloads(
        monitor_db_session,
        secret_box=monitor_secret_box,
        client_factory=lambda u, k, p: client,
        now=now + STALL_TIMEOUT * 2 + timedelta(seconds=2),
    )
    monitor_db_session.commit()

    pending_jobs = (
        monitor_db_session.query(Job)
        .filter(Job.name == "auto_search_title", Job.status == "pending")
        .all()
    )
    assert len(pending_jobs) == 1
