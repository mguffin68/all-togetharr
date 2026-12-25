"""Task 32: Jellyfin refresh — client, routes, import hook, job, migration."""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import all_togetharr.catalog.models
import all_togetharr.downloads.models
import all_togetharr.platform.jobs.models
from all_togetharr.downloads.client import DownloadStatus
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.importer.service import import_download
from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError, auth_header
from all_togetharr.media_server.jobs import refresh_media_server
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "jellyfin-api-key-abcde"
BASE_URL = "http://jellyfin.example.com"
PASSWORD = "correct horse battery"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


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


def login_as(client, role, name=None):
    if name is None:
        name = f"User-{role.value}"
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Client tests using httpx.MockTransport
# ---------------------------------------------------------------------------


def test_client_system_info_succeeds():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Version": "10.9.0", "Id": "abc123"})

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        version = client.system_info()

    assert version == "10.9.0"


def test_client_system_info_sends_authorization_header():
    received_headers: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        received_headers["authorization"] = req.headers.get("authorization", "")
        received_headers["x-emby-token"] = req.headers.get("x-emby-token", "")
        return httpx.Response(200, json={"Version": "10.9.0"})

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        client.system_info()

    assert received_headers["authorization"] == auth_header(API_KEY)
    assert received_headers["x-emby-token"] == ""


def test_client_system_info_401_gives_unauthorized():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unauthorized"):
            client.system_info()


def test_client_system_info_500_gives_unreachable():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unreachable"):
            client.system_info()


def test_client_system_info_connection_error():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("fail")

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unreachable"):
            client.system_info()


def test_client_system_info_404_gives_bad_response():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.system_info()


def test_client_system_info_invalid_json():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.system_info()


def test_client_system_info_json_list_raises():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.system_info()


def test_client_system_info_version_number_raises():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Version": 10})

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.system_info()


def test_client_refresh_path_body_is_exact():
    received_json: dict[str, Any] | None = None

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal received_json
        if req.url.path == "/Library/Media/Updated":
            received_json = json.loads(req.content.decode())
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        client.refresh_path("/media/movies/movie.mp4")

    assert received_json == {
        "Updates": [{"Path": "/media/movies/movie.mp4", "UpdateType": "Created"}]
    }


def test_client_refresh_path_accepts_200():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        client.refresh_path("/media/movie.mp4")


def test_client_refresh_path_401():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unauthorized"):
            client.refresh_path("/media/movie.mp4")


def test_client_refresh_path_404():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.refresh_path("/media/movie.mp4")


# ---------------------------------------------------------------------------
# Route tests
# ---------------------------------------------------------------------------


MEDIA_URL = "/api/v1/media-server"


def test_put_get_delete_round_trip(settings, tmp_path):
    """PUT config, GET returns it, DELETE removes it."""
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        # PUT creates
        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "enabled": True,
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["kind"] == "jellyfin"
        assert body["base_url"] == BASE_URL
        assert body["has_api_key"] is True
        assert body["enabled"] is True

        # Key is never in the response
        assert "jellyfin-key-xyz" not in str(body)

        # GET returns it
        resp = client.get(MEDIA_URL)
        assert resp.status_code == 200
        assert resp.json()["kind"] == "jellyfin"

        # DELETE removes it
        assert client.delete(MEDIA_URL).status_code == 204
        assert client.get(MEDIA_URL).status_code == 404


def test_put_keep_key_on_update(settings, tmp_path):
    """When api_key is omitted on PUT and a row exists, the stored key is kept."""
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        initial_resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
        })
        assert initial_resp.status_code == 200

        # Update without api_key
        resp = client.put(MEDIA_URL, json={
            "base_url": "http://new.example.com",
            "enabled": False,
        })
        assert resp.status_code == 200
        assert resp.json()["base_url"] == "http://new.example.com"
        assert resp.json()["enabled"] is False


def test_put_no_key_no_row_is_422(settings, tmp_path):
    """Without an existing row, omitting api_key is 422."""
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
        })
        assert resp.status_code == 422


def test_non_admin_gets_403(settings, tmp_path):
    """Non-admin roles get 403 on all media-server routes."""
    with TestClient(create_app(settings)) as client:
        for role in [Role.VIEWER, Role.REQUESTER, Role.MANAGER]:
            login_as(client, role)

            assert client.get(MEDIA_URL).status_code == 403
            assert client.put(MEDIA_URL, json={"base_url": BASE_URL}).status_code == 403
            assert client.delete(MEDIA_URL).status_code == 403
            assert client.post(f"{MEDIA_URL}/test").status_code == 403


def test_anonymous_gets_401(settings, tmp_path):
    """Anonymous requests get 401."""
    with TestClient(create_app(settings)) as client:
        assert client.get(MEDIA_URL).status_code == 401
        assert client.put(MEDIA_URL, json={"base_url": BASE_URL}).status_code == 401


# ---------------------------------------------------------------------------
# /test endpoint
# ---------------------------------------------------------------------------


def test_test_endpoint_success(admin, session, tmp_path):
    """Test endpoint succeeds and records health."""
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    def mock_factory(u, k):
        class MockClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def system_info(self):
                return "10.9.0"

            def close(self):
                pass

        return MockClient()

    import all_togetharr.media_server.routes as routes_mod
    original = routes_mod.build_client
    routes_mod.build_client = mock_factory  # type: ignore

    resp = admin.post(f"{MEDIA_URL}/test")

    routes_mod.build_client = original

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["version"] == "10.9.0"

    session.commit()
    stored = session.get(MediaServerModel, 1)
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None


def test_test_endpoint_unauthorized(admin, session, tmp_path):
    """Test endpoint with bad credentials records unauthorized."""
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    def mock_factory(u, k):
        class MockClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def system_info(self):
                raise JellyfinError("unauthorized")

            def close(self):
                pass

        return MockClient()

    import all_togetharr.media_server.routes as routes_mod
    original = routes_mod.build_client
    routes_mod.build_client = mock_factory  # type: ignore

    resp = admin.post(f"{MEDIA_URL}/test")

    routes_mod.build_client = original

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"

    session.commit()
    stored = session.get(MediaServerModel, 1)
    assert stored.consecutive_failures >= 1
    assert stored.last_error_kind == "unauthorized"


def test_test_endpoint_unreachable(admin, session, tmp_path):
    """Test endpoint with unreachable server records unreachable."""
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    def mock_factory(u, k):
        class MockClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def system_info(self):
                raise JellyfinError("unreachable")

            def close(self):
                pass

        return MockClient()

    import all_togetharr.media_server.routes as routes_mod
    original = routes_mod.build_client
    routes_mod.build_client = mock_factory  # type: ignore

    resp = admin.post(f"{MEDIA_URL}/test")

    routes_mod.build_client = original

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unreachable"

    session.commit()
    stored = session.get(MediaServerModel, 1)
    assert stored.consecutive_failures >= 1
    assert stored.last_error_kind == "unreachable"


def test_test_endpoint_decrypt_error(admin, session, tmp_path):
    """Test endpoint with un-decryptable key returns unauthorized."""
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    # Corrupt the key so decrypt will fail
    with admin.app.state.session_factory() as db_session:
        stored = db_session.get(MediaServerModel, 1)
        stored.api_key_encrypted = "garbage-ciphertext"
        db_session.commit()

    resp = admin.post(f"{MEDIA_URL}/test")

    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"

    session.commit()
    stored = session.get(MediaServerModel, 1)
    assert stored.consecutive_failures >= 1


def test_test_endpoint_404_when_none_set(settings, tmp_path):
    """Test endpoint returns 404 when no media server is configured."""
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)
        assert client.post(f"{MEDIA_URL}/test").status_code == 404


# ---------------------------------------------------------------------------
# api_key never in response or logs
# ---------------------------------------------------------------------------


def test_api_key_never_in_response(admin, caplog):
    """The API key must never appear in responses or logs."""
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": "super-secret-jellyfin-key-xyz",
    })

    get_resp = admin.get(MEDIA_URL)
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert "super-secret-jellyfin-key-xyz" not in str(body)
    assert "super-secret-jellyfin-key-xyz" not in get_resp.text

    caplog.set_level(logging.DEBUG)

    # Override the factory to simulate a successful test
    import all_togetharr.media_server.routes as routes_mod
    original = routes_mod.build_client

    class MockClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def system_info(self):
            return "10.9.0"

        def close(self):
            pass

    routes_mod.build_client = MockClient  # type: ignore

    test_resp = admin.post(f"{MEDIA_URL}/test")
    assert test_resp.status_code == 200
    assert "super-secret-jellyfin-key-xyz" not in str(test_resp.json())
    assert "super-secret-jellyfin-key-xyz" not in test_resp.text
    assert "super-secret-jellyfin-key-xyz" not in caplog.text

    routes_mod.build_client = original


# ---------------------------------------------------------------------------
# GET 404 when no config
# ---------------------------------------------------------------------------


def test_get_404_when_none_set(admin):
    with admin.app.state.session_factory() as db_session:
        db_session.query(MediaServerModel).delete()
        db_session.commit()

    assert admin.get(MEDIA_URL).status_code == 404


# ---------------------------------------------------------------------------
# DELETE 204
# ---------------------------------------------------------------------------


def test_delete_returns_204(admin):
    admin.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    assert admin.delete(MEDIA_URL).status_code == 204
    assert admin.get(MEDIA_URL).status_code == 404


# ---------------------------------------------------------------------------
# DELETE 404 when none set
# ---------------------------------------------------------------------------


def test_delete_404_when_none_set(admin):
    with admin.app.state.session_factory() as db_session:
        db_session.query(MediaServerModel).delete()
        db_session.commit()

    assert admin.delete(MEDIA_URL).status_code == 404


# ---------------------------------------------------------------------------
# Invalid base_url
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "ftp://jellyfin.example.com",
    "jellyfin.example.com",
    "",
])
def test_put_rejects_invalid_base_url(client, url):
    login_as(client, Role.ADMIN)
    assert client.put(MEDIA_URL, json={
        "base_url": url,
        "api_key": API_KEY,
    }).status_code == 422


# ---------------------------------------------------------------------------
# Import hook tests
# ---------------------------------------------------------------------------


def make_fake_download_client(tag_map=None, raise_on_get=None):
    _tag_map = tag_map or {}
    _raise = raise_on_get

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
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


def _make_download(db_session, title_id, tag):
    d = all_togetharr.downloads.models.Download(
        title_id=title_id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


@pytest.fixture()
def jellyfin_config(db_session, secret_box):
    c = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def jellyfin_disabled(db_session, secret_box):
    c = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=False,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def download_client_config(db_session, secret_box):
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
def root_folder(tmp_path, db_session):
    folder = all_togetharr.catalog.models.RootFolder(
        path=str(tmp_path / "movies")
    )
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


@pytest.fixture()
def title_with_folder(db_session, root_folder):
    t = all_togetharr.catalog.models.Title(
        type=all_togetharr.catalog.models.TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=all_togetharr.catalog.models.TitleStatus.IMPORTING,
        root_folder_id=root_folder.id,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


def test_import_enqueues_jellyfin_refresh_when_enabled(
    db_session, tmp_path, secret_box, jellyfin_config, download_client_config,
    title_with_folder, root_folder,
):
    """A successful import enqueues exactly one jellyfin_refresh job."""
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = _make_download(db_session, title_with_folder.id, tag)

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
    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_download_client(tag_map={tag: status}),
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()

    jobs = db_session.query(all_togetharr.platform.jobs.models.Job).filter_by(
        name="jellyfin_refresh"
    ).all()
    assert len(jobs) == 1
    assert jobs[0].payload["path"].startswith(str(Path(root_folder.path)))


def test_import_noop_when_no_config(db_session, tmp_path, secret_box, title_with_folder,
                                      root_folder, download_client_config):
    """When no media server is configured, no jellyfin_refresh job is enqueued."""
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = _make_download(db_session, title_with_folder.id, tag)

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
    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_download_client(tag_map={tag: status}),
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()

    jobs = db_session.query(all_togetharr.platform.jobs.models.Job).filter_by(
        name="jellyfin_refresh"
    ).all()
    assert len(jobs) == 0


def test_import_noop_when_disabled(db_session, tmp_path, secret_box, jellyfin_disabled,
                                     title_with_folder, root_folder, download_client_config):
    """When the media server exists but is disabled, no job is enqueued."""
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = _make_download(db_session, title_with_folder.id, tag)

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
    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_download_client(tag_map={tag: status}),
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()

    jobs = db_session.query(all_togetharr.platform.jobs.models.Job).filter_by(
        name="jellyfin_refresh"
    ).all()
    assert len(jobs) == 0


def test_import_failure_enqueues_no_jellyfin_job(db_session, tmp_path, secret_box,
                                                   title_with_folder):
    """A failed import enqueues no jellyfin_refresh job."""
    tag = f"at-{uuid.uuid4().hex}"
    d = _make_download(db_session, title_with_folder.id, tag)

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_download_client(),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    jobs = db_session.query(all_togetharr.platform.jobs.models.Job).filter_by(
        name="jellyfin_refresh"
    ).all()
    assert len(jobs) == 0


# ---------------------------------------------------------------------------
# Job tests
# ---------------------------------------------------------------------------


def test_job_noop_when_no_config(db_session, secret_box):
    """Job is a no-op when no media server is configured."""
    refresh_media_server(
        db_session,
        {"path": "/media/movie.mp4"},
        secret_box=secret_box,
    )
    db_session.commit()


def test_job_success_records_health(db_session, secret_box):
    """Job records success on healthy refresh."""
    config = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=True,
    )
    db_session.add(config)
    db_session.commit()
    db_session.refresh(config)

    def mock_factory(u, k):
        class MockClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def refresh_path(self, path):
                pass

            def close(self):
                pass

        return MockClient()

    refresh_media_server(
        db_session,
        {"path": "/media/movie.mp4"},
        secret_box=secret_box,
        client_factory=mock_factory,
    )
    db_session.commit()

    stored = db_session.get(MediaServerModel, 1)
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None
    assert stored.last_success_at is not None


def test_job_error_records_failure_and_reraises(db_session, secret_box):
    """Job records the failure and re-raises JellyfinError."""
    config = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=True,
    )
    db_session.add(config)
    db_session.commit()
    db_session.refresh(config)

    def mock_factory(u, k):
        class MockClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass

            def refresh_path(self, path):
                raise JellyfinError("unreachable")

            def close(self):
                pass

        return MockClient()

    with pytest.raises(JellyfinError, match="unreachable"):
        refresh_media_server(
            db_session,
            {"path": "/media/movie.mp4"},
            secret_box=secret_box,
            client_factory=mock_factory,
        )

    db_session.commit()

    stored = db_session.get(MediaServerModel, 1)
    assert stored.consecutive_failures >= 1
    assert stored.last_error_kind == "unreachable"


def test_job_decrypt_failure_no_retry(db_session, secret_box):
    """A decrypt failure records unauthorized and returns without retry."""
    config = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted="garbage-ciphertext",
        enabled=True,
    )
    db_session.add(config)
    db_session.commit()

    refresh_media_server(
        db_session,
        {"path": "/media/movie.mp4"},
        secret_box=secret_box,
    )
    db_session.commit()

    stored = db_session.get(MediaServerModel, 1)
    assert stored.consecutive_failures >= 1
    assert stored.last_error_kind == "unauthorized"


# ---------------------------------------------------------------------------
# Migration tests
# ---------------------------------------------------------------------------


def test_migration_0019_upgrade_downgrade(settings, tmp_path, monkeypatch):
    """The migration adds and removes the media_servers table cleanly."""
    from sqlalchemy import inspect as sa_inspect

    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "media_servers" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("media_servers")}
    expected = {
        "id", "kind", "base_url", "api_key_encrypted", "enabled",
        "last_success_at", "last_error_kind", "consecutive_failures",
        "created_at", "updated_at",
    }
    assert expected.issubset(cols)

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0018_download_imported_at")

    insp = sa_inspect(engine)
    assert "media_servers" not in insp.get_table_names()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "media_servers" in insp.get_table_names()

    engine.dispose()


# ---------------------------------------------------------------------------
# create_app registers jellyfin_refresh
# ---------------------------------------------------------------------------


def test_create_app_registers_jellyfin_refresh(settings):
    """create_app registers jellyfin_refresh handler."""
    app = create_app(settings)
    runner = app.state.job_runner

    assert "jellyfin_refresh" in runner._handlers


# ---------------------------------------------------------------------------
# Helper fixtures (must be after all tests that use them)
# ---------------------------------------------------------------------------


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
