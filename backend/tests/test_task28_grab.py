"""Task 28: Grab a release."""

import logging
import uuid

import pytest
from alembic import command
from sqlalchemy import inspect as sa_inspect

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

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
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


# ---------------------------------------------------------------------------
# Helpers – seed data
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


def seed_release(client, title_id, accepted=True, **kwargs):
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


# ---------------------------------------------------------------------------
# Successful grab
# ---------------------------------------------------------------------------


def test_successful_grab_returns_201(admin, session):
    """A successful grab returns 201 with the download body."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    seed_release(admin, title.id, accepted=True)

    with admin.app.state.session_factory() as db_session:
        release = db_session.query(Release).first()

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
        def close(self):
            pass

    admin.app.dependency_overrides.clear()
    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher
    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab")
    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["title_id"] == title.id
    assert body["state"] == "queued"
    assert body["manual_override"] is False
    assert body["grabbed_at"] is not None

    # Check DB state
    download = session.query(Download).first()
    assert download is not None
    assert download.title_id == title.id
    assert download.state == "queued"
    assert download.manual_override is False

    # Title status changed to downloading
    title = session.get(Title, title.id)
    assert title.status == TitleStatus.DOWNLOADING

    # History event recorded
    event = session.query(HistoryEvent).first()
    assert event is not None
    assert event.type == "grabbed"
    payload = event.payload
    assert payload["download_id"] == download.id
    assert payload["manual_override"] is False
    assert payload["user_id"] is not None


def test_successful_grab_magnet_skips_fetch(admin, session):
    """A release with a magnet URL skips the fetcher entirely."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)

    with admin.app.state.session_factory() as db_session:
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/magnet-rel",
            name="Movie.Magnet.2024.1080p.WEB-DL.x264",
            size_bytes=2_000_000_000,
            seeders=10,
            quality="Web-DL-1080p",
            accepted=True,
            magnet_url="magnet:?xt=urn:btih:magnet-only",
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        release = r

    fetch_called = []

    def mock_fetcher(url):
        fetch_called.append(url)
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet=url)

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher

    class MockClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    # The fetcher is NOT called when a magnet URL is present
    assert fetch_called == []


# ---------------------------------------------------------------------------
# API key is restored and never leaked
# ---------------------------------------------------------------------------


def test_apikey_restored_and_not_leaked(admin, session, caplog):
    """The indexer API key is restored in the download URL and never appears in response or logs."""
    caplog.set_level(logging.DEBUG)

    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)

    # Create a release with an encrypted download URL containing the API key
    with admin.app.state.session_factory() as db_session:
        secret_box = admin.app.state.secret_box
        # The stored URL has the key replaced with ***
        cleaned_url = "https://indexer.example.com/download?pass=***&auth=xyz"
        encrypted = secret_box.encrypt(cleaned_url)
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/guid",
            name="Movie.KeyRestore.2024.1080p.WEB-DL.x264",
            size_bytes=2_000_000_000,
            seeders=10,
            quality="Web-DL-1080p",
            accepted=True,
            download_url_encrypted=encrypted,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        release = r

    received_url = []

    def mock_fetcher(url):
        received_url.append(url)
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet="magnet:?xt=urn:btih:test")

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher

    class MockClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    # The key should have been restored in the URL passed to the fetcher
    assert API_KEY in received_url[0]
    # The key should NOT appear in the response
    assert API_KEY not in response.text
    # The key should NOT appear in logs
    assert API_KEY not in caplog.text


# ---------------------------------------------------------------------------
# Rejected release: without override (409) and with override (201)
# ---------------------------------------------------------------------------


def test_rejected_without_override_returns_409(admin, session):
    """A rejected release without override returns 409."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    release = seed_release(admin, title.id, accepted=False)

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    assert response.status_code == 409

    # No download row, no status change, no history
    assert session.query(Download).count() == 0
    t = session.get(Title, title.id)
    assert t.status == TitleStatus.SEARCHING
    assert session.query(HistoryEvent).count() == 0


def test_rejected_with_override_returns_201(admin, session):
    """A rejected release with override returns 201 and manual_override=true."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    release = seed_release(admin, title.id, accepted=False)

    def mock_fetcher(url):
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet="magnet:?xt=urn:btih:test")

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher

    class MockClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab",
                          json={"override": True})

    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["manual_override"] is True

    download = session.query(Download).first()
    assert download.manual_override is True


# ---------------------------------------------------------------------------
# 409 cases
# ---------------------------------------------------------------------------


def test_409_title_requested(admin):
    """Title in REQUESTED status returns 409."""
    with admin.app.state.session_factory() as db_session:
        t = Title(type=TitleType.MOVIE, tmdb_id=8888, name="Requester",
                  year=2024, status=TitleStatus.REQUESTED)
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        r = Release(
            title_id=t.id, indexer_id=1, indexer_name="Idx",
            guid="http://x.com", name="Movie.2024.1080p",
            size_bytes=1_000_000_000, seeders=5,
            accepted=True,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)

    response = admin.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


def test_409_title_importing(admin):
    """Title in IMPORTING status returns 409."""
    with admin.app.state.session_factory() as db_session:
        t = Title(type=TitleType.MOVIE, tmdb_id=7777, name="Importer",
                  year=2024, status=TitleStatus.IMPORTING)
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        r = Release(
            title_id=t.id, indexer_id=1, indexer_name="Idx",
            guid="http://x.com", name="Movie.2024.1080p",
            size_bytes=1_000_000_000, seeders=5,
            accepted=True,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)

    response = admin.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


def test_409_title_available(admin):
    """Title in AVAILABLE status returns 409."""
    with admin.app.state.session_factory() as db_session:
        t = Title(type=TitleType.MOVIE, tmdb_id=6666, name="Avail",
                  year=2024, status=TitleStatus.AVAILABLE)
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        r = Release(
            title_id=t.id, indexer_id=1, indexer_name="Idx",
            guid="http://x.com", name="Movie.2024.1080p",
            size_bytes=1_000_000_000, seeders=5,
            accepted=True,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)

    response = admin.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


def test_409_active_download(admin, session):
    """Title with an active download returns 409."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    release = seed_release(admin, title.id, accepted=True)

    with admin.app.state.session_factory() as db_session:
        d = Download(
            title_id=title.id,
            client_kind="qbittorrent",
            client_tag=f"at-{uuid.uuid4().hex}",
            release_name="Existing",
            indexer_id=1,
            indexer_name="Idx",
            size_bytes=1_000_000_000,
            state=DownloadState.DOWNLOADING,
        )
        db_session.add(d)
        db_session.commit()

    response = admin.post(f"/api/v1/releases/{release.id}/grab")
    assert response.status_code == 409


def test_409_no_client_configured(admin):
    """No download client configured returns 409."""
    title = seed_title(admin)
    seed_indexer(admin)
    release = seed_release(admin, title.id, accepted=True)

    # Delete the client config
    with admin.app.state.session_factory() as db_session:
        db_session.query(DownloadClientModel).delete()
        db_session.commit()

    response = admin.post(f"/api/v1/releases/{release.id}/grab")
    assert response.status_code == 409


def test_409_missing_indexer(admin):
    """Missing indexer for the release returns 409."""
    title = seed_title(admin)
    seed_client_config(admin)

    with admin.app.state.session_factory() as db_session:
        r = Release(
            title_id=title.id,
            indexer_id=99999,  # Doesn't exist
            indexer_name="Ghost",
            guid="http://x.com",
            name="Movie.2024.1080p",
            size_bytes=1_000_000_000,
            seeders=5,
            accepted=True,
            download_url_encrypted=admin.app.state.secret_box.encrypt(
                "https://indexer.example.com/missing"
            ),
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)

    response = admin.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


def test_409_no_magnet_or_url(admin):
    """Release with neither magnet nor download URL returns 409."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)

    with admin.app.state.session_factory() as db_session:
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://x.com",
            name="Movie.2024.1080p",
            size_bytes=1_000_000_000,
            seeders=5,
            accepted=True,
            magnet_url=None,
            download_url_encrypted=None,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)

    response = admin.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


# ---------------------------------------------------------------------------
# 502 cases
# ---------------------------------------------------------------------------


def test_502_download_client_error(admin, session):
    """DownloadClientError returns 502 with error_kind."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)
    release = seed_release(admin, title.id, accepted=True)

    class MockClient502:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        def add(self, request):
            pass
        def close(self):
            pass

    def mock_fetcher_ok(url):
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet="magnet:?xt=urn:btih:test")

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher
    def cf502(u, k, p):
        return MockClient502()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf502
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher_ok

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 502
    body = response.json()
    assert body["error_kind"] == "client_unreachable"

    # No row, no status change
    assert session.query(Download).count() == 0
    t = session.get(Title, title.id)
    assert t.status == TitleStatus.SEARCHING


def test_502_release_fetch_error(admin, session):
    """ReleaseFetchError returns 502 with error_kind."""
    title = seed_title(admin)
    seed_indexer(admin)
    seed_client_config(admin)

    # Create a release with an encrypted download URL (no magnet) so the
    # fetcher is actually called.
    with admin.app.state.session_factory() as db_session:
        secret_box = admin.app.state.secret_box
        cleaned_url = "https://indexer.example.com/download?pass=***&auth=xyz"
        encrypted = secret_box.encrypt(cleaned_url)
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/guid",
            name="Movie.FetchErr.2024.1080p.WEB-DL.x264",
            size_bytes=2_000_000_000,
            seeders=10,
            quality="Web-DL-1080p",
            accepted=True,
            download_url_encrypted=encrypted,
            magnet_url=None,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        release = r

    class MockClientOk:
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
        def close(self):
            pass

    def mock_fetcher_bad(url):
        from all_togetharr.downloads.fetch import ReleaseFetchError, ReleaseFetchErrorKind
        raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher
    def cfok(u, k, p):
        return MockClientOk()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cfok
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher_bad

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 502
    body = response.json()
    assert body["error_kind"] == "indexer_unreachable"

    # No row, no status change
    assert session.query(Download).count() == 0
    t = session.get(Title, title.id)
    assert t.status == TitleStatus.SEARCHING


# ---------------------------------------------------------------------------
# 404 for unknown release
# ---------------------------------------------------------------------------


def test_404_unknown_release(admin):
    """Unknown release returns 404."""
    assert admin.post("/api/v1/releases/99999/grab").status_code == 404


# ---------------------------------------------------------------------------
# Role checks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.REQUESTER, Role.VIEWER])
def test_requester_and_viewer_get_403(client, role):
    """Requester and Viewer get 403 on grab."""
    login_as(client, role)
    assert client.post("/api/v1/releases/1/grab").status_code == 403


def test_anonymous_gets_401(client):
    """Anonymous user gets 401 on grab."""
    assert client.post("/api/v1/releases/1/grab").status_code == 401


# ---------------------------------------------------------------------------
# Migration upgrade/downgrade round trip
# ---------------------------------------------------------------------------


def test_migration_0016_upgrade_downgrade(settings, tmp_path, monkeypatch):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations

    engine = create_db_engine(settings)
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "downloads" in insp.get_table_names()

    cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "title_id" in cols
    assert "client_kind" in cols
    assert "client_tag" in cols
    assert "client_hash" in cols
    assert "release_name" in cols
    assert "release_guid" in cols
    assert "indexer_id" in cols
    assert "indexer_name" in cols
    assert "quality" in cols
    assert "size_bytes" in cols
    assert "score" in cols
    assert "accepted" in cols
    assert "rejections" in cols
    assert "manual_override" in cols
    assert "state" in cols
    assert "progress" in cols
    assert "error_kind" in cols
    assert "grabbed_by_user_id" in cols
    assert "grabbed_at" in cols
    assert "updated_at" in cols

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0015_download_clients")

    insp = sa_inspect(engine)
    assert "downloads" not in insp.get_table_names()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "downloads" in insp.get_table_names()

    engine.dispose()
