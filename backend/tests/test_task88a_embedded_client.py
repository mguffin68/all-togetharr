"""Tests for EmbeddedEngineClient, build_client, routes, and real round trip."""

import base64
import os
from pathlib import Path
from typing import Any

import httpx
import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

from all_togetharr.downloads.client import (
    AddRequest,
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.service import build_client
from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.secrets import SecretBox

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

PASSWORD = "correct horse battery"


def _login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_torrent_file(path: Path) -> Path:
    """Create a single-file torrent (16 KiB) in *path*."""
    path.mkdir(parents=True, exist_ok=True)
    test_file = path / "data.bin"
    test_file.write_bytes(os.urandom(16 * 1024))
    ct = lt.create_torrent(
        [lt.create_file_entry("data.bin", 16 * 1024)], piece_size=16 * 1024
    )
    ct.add_tracker("http://127.0.0.1:1/announce")
    lt.set_piece_hashes(ct, str(path))
    torrent_bytes = lt.bencode(ct.generate())
    (path / "data.torrent").write_bytes(torrent_bytes)
    return path


def _make_config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )


def _make_session(tmp_path: Path, listen: str = "127.0.0.1:0") -> EngineSession:
    return EngineSession(
        state_dir=tmp_path / "engine_state",
        download_dir=tmp_path / "downloads",
        listen_interfaces=listen,
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )


class _TestClientTransportAdapter(httpx.BaseTransport):
    """Sync httpx transport that delegates to a Starlette TestClient."""

    def __init__(self, client: TestClient) -> None:
        self._client = client

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        return self._client.request(
            request.method,
            str(request.url),
            content=request.content,
            headers=request.headers,
        )


class _CapturingTransport(httpx.BaseTransport):
    """Transport that records the last request."""

    def __init__(self) -> None:
        self.last_request: httpx.Request | None = None
        self._handler: Any = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.last_request = request
        if self._handler:
            return self._handler(request)
        return httpx.Response(200, json={})

    def set_handler(self, handler: Any) -> None:
        self._handler = handler

    def get_json_body(self) -> dict[str, Any] | None:
        """Parse the JSON body of the last request."""
        if self.last_request is None:
            return None
        import json

        return json.loads(self.last_request.content.decode("utf-8"))


def _mock_response(status_code: int, json_data: dict | None = None, text: str = ""):
    """Return a handler that returns a fixed response."""

    def handler(request: httpx.Request) -> httpx.Response:
        if json_data is not None:
            return httpx.Response(status_code, json=json_data)
        return httpx.Response(status_code, text=text)

    return handler


# ---------------------------------------------------------------------------
# 1. Protocol methods through MockTransport
# ---------------------------------------------------------------------------


class TestAdd:
    def test_magnet(self):
        """POST /engine/v1/torrents with magnet."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(201, {"hash": "abcd1234"}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.add(
            AddRequest(magnet="magnet:?xt=abc", category="movies", tag="at-1")
        )
        assert transport.last_request is not None
        assert transport.last_request.method == "POST"
        assert transport.last_request.url.path == "/engine/v1/torrents"
        body = transport.get_json_body()
        assert body["magnet"] == "magnet:?xt=abc"
        assert body["category"] == "movies"
        assert body["tag"] == "at-1"
        client.close()

    def test_url(self):
        """POST /engine/v1/torrents with url."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(201, {"hash": "abcd1234"}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.add(
            AddRequest(
                url="http://example.com/torrent.torrent", category="tv", tag="at-2"
            )
        )
        body = transport.get_json_body()
        assert body["url"] == "http://example.com/torrent.torrent"
        client.close()

    def test_torrent_bytes(self):
        """POST /engine/v1/torrents with torrent_b64."""
        torrent_data = b"fake torrent content"
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(201, {"hash": "abcd1234"}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.add(
            AddRequest(torrent_bytes=torrent_data, category="movies", tag="at-3")
        )
        body = transport.get_json_body()
        assert body["torrent_b64"] == base64.b64encode(torrent_data).decode("ascii")
        client.close()

    def test_authorization_header(self):
        """Authorization header contains Bearer token."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(201, {"hash": "abcd1234"}))
        client = EmbeddedEngineClient(
            "http://engine:8080",
            "ignored_user",
            "my_secret_token",
            transport=transport,
        )
        client.add(
            AddRequest(magnet="magnet:?xt=abc", category="movies", tag="at-4")
        )
        auth = transport.last_request.headers["authorization"]
        assert auth == "Bearer my_secret_token"
        client.close()


class TestGetByTag:
    def _sample_item(self) -> dict[str, Any]:
        return {
            "hash": "abcd1234",
            "name": "Test Torrent",
            "state": "downloading",
            "raw_state": "downloading",
            "progress": 0.5,
            "size_bytes": 1024,
            "downloaded_bytes": 512,
            "eta_seconds": 60,
            "save_path": "/downloads/movies",
            "content_path": "/downloads/movies/Test Torrent",
            "category": "movies",
            "speed_bps": 1000,
        }

    def test_found(self):
        """GET /engine/v1/torrents?tag= returns first item as DownloadStatus."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"items": [self._sample_item()]}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        status = client.get_by_tag("at-1")
        assert status is not None
        assert status.hash == "abcd1234"
        assert status.name == "Test Torrent"
        assert status.state == DownloadState.DOWNLOADING
        assert status.progress == 0.5
        assert status.category == "movies"
        assert transport.last_request is not None
        assert transport.last_request.url.params["tag"] == "at-1"
        client.close()

    def test_not_found(self):
        """Empty items list returns None."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"items": []}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        status = client.get_by_tag("nonexistent")
        assert status is None
        client.close()

    def test_missing_hash(self):
        """Status JSON missing hash raises BAD_RESPONSE."""
        item = self._sample_item()
        del item["hash"]
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"items": [item]}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_by_tag("at-1")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_missing_state(self):
        """Status JSON missing state raises BAD_RESPONSE."""
        item = self._sample_item()
        del item["state"]
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"items": [item]}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_by_tag("at-1")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_unknown_state(self):
        """Status JSON with an unknown state value raises BAD_RESPONSE."""
        item = self._sample_item()
        item["state"] = "not_a_state"
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"items": [item]}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_by_tag("at-1")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()


class TestRemove:
    def test_success(self):
        """DELETE returns 204."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(204))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.remove("abcd1234")
        assert transport.last_request is not None
        assert transport.last_request.method == "DELETE"
        assert "abcd1234" in transport.last_request.url.path
        client.close()

    def test_already_gone_404(self):
        """404 on remove is fine (already gone)."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(404))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.remove("nonexistent")  # Should not raise
        client.close()


class TestVersion:
    def test_returns_version_string(self):
        """GET /engine/v1/version returns version string."""
        transport = _CapturingTransport()
        transport.set_handler(
            _mock_response(
                200, {"version": "all-togetharr-engine/1.0.0 libtorrent/1.2.19"}
            )
        )
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        ver = client.version()
        assert ver == "all-togetharr-engine/1.0.0 libtorrent/1.2.19"
        client.close()

    def test_missing_version(self):
        """Version reply without version raises BAD_RESPONSE."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(200, {"detail": "ok"}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()


class TestEnsureCategory:
    def test_success(self):
        """PUT /engine/v1/categories/{name} returns 204."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(204))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.ensure_category("movies")
        assert transport.last_request is not None
        assert transport.last_request.method == "PUT"
        assert "movies" in transport.last_request.url.path
        client.close()


# ---------------------------------------------------------------------------
# 2. Error mapping
# ---------------------------------------------------------------------------


class TestErrorMapping:
    def test_401_unauthorized(self):
        """401 → UNAUTHORIZED."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(401))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.UNAUTHORIZED
        assert "secret_token" not in str(exc_info.value)
        client.close()

    def test_connection_error(self):
        """Connection error → UNREACHABLE."""

        def handler(request):
            raise httpx.ConnectError("refused")

        transport = httpx.MockTransport(handler)
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.UNREACHABLE
        assert "secret_token" not in str(exc_info.value)
        client.close()

    def test_timeout_error(self):
        """Timeout error → UNREACHABLE."""

        def handler(request):
            raise httpx.ReadTimeout("timed out")

        transport = httpx.MockTransport(handler)
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.add(
                AddRequest(magnet="magnet:?xt=abc", category="movies", tag="at-1")
            )
        assert exc_info.value.kind == DownloadClientErrorKind.UNREACHABLE
        client.close()

    def test_422_rejected(self):
        """422 → REJECTED."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(422, {"detail": "Invalid category"}))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.add(
                AddRequest(magnet="magnet:?xt=abc", category="bad cat!", tag="at-1")
            )
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_500_bad_response(self):
        """500 → BAD_RESPONSE (not a connection error)."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(500))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_bad_json(self):
        """Non-JSON response → BAD_RESPONSE."""
        transport = httpx.MockTransport(lambda r: httpx.Response(200, text="not json"))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_502_bad_response(self):
        """502 → BAD_RESPONSE."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(502))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "secret_token", transport=transport,
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.version()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()


# ---------------------------------------------------------------------------
# 3. Duplicates and removal edge cases
# ---------------------------------------------------------------------------


class TestDuplicatesAndRemoval:
    def test_409_on_add_is_success(self):
        """409 on add → no exception (idempotent success)."""
        transport = _CapturingTransport()
        transport.set_handler(
            _mock_response(409, {"detail": "Torrent already added"})
        )
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.add(AddRequest(magnet="magnet:?xt=abc", category="movies", tag="at-1"))
        # No exception raised
        client.close()

    def test_404_on_remove_is_fine(self):
        """404 on remove → no exception."""
        transport = _CapturingTransport()
        transport.set_handler(_mock_response(404))
        client = EmbeddedEngineClient(
            "http://engine:8080", "user", "tok", transport=transport,
        )
        client.remove("nonexistent")
        client.close()


# ---------------------------------------------------------------------------
# 4. build_client
# ---------------------------------------------------------------------------


class TestBuildClient:
    def _make_secret_box(self, tmp_path: Path) -> SecretBox:
        from cryptography.fernet import Fernet

        key_path = tmp_path / "secret.key"
        key_path.write_bytes(Fernet.generate_key())
        return SecretBox(key_path.read_bytes())

    def _make_db_session(
        self,
        tmp_path: Path,
        kind: str = "qbittorrent",
        enabled: bool = True,
        base_url: str = "http://qbittorrent:8080",
        username: str = "admin",
        password: str = "pass",
    ):
        """Create a test DB session with a DownloadClient row."""
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from all_togetharr.downloads.models import DownloadClient
        from all_togetharr.platform.db import Base

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        Session = sessionmaker(engine)
        db = Session()

        secret_box = self._make_secret_box(tmp_path)
        encrypted = secret_box.encrypt(password)

        client = DownloadClient(
            kind=kind,
            base_url=base_url,
            username=username,
            password_encrypted=encrypted,
            category="movies",
            enabled=enabled,
        )
        db.add(client)
        db.commit()
        return db, secret_box

    def test_embedded_kind_returns_embedded_client(self, tmp_path):
        db, secret_box = self._make_db_session(tmp_path, kind="embedded")
        client = build_client(db, secret_box)
        assert isinstance(client, EmbeddedEngineClient)
        db.close()

    def test_qbittorrent_kind_uses_factory(self, tmp_path):
        db, secret_box = self._make_db_session(tmp_path, kind="qbittorrent")
        client = build_client(db, secret_box)
        assert isinstance(client, QBittorrentClient)
        db.close()

    def test_no_config_returns_none(self, tmp_path):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from all_togetharr.platform.db import Base

        engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(engine)
        Session = sessionmaker(engine)
        db = Session()
        secret_box = self._make_secret_box(tmp_path)

        client = build_client(db, secret_box)
        assert client is None
        db.close()

    def test_disabled_returns_none(self, tmp_path):
        db, secret_box = self._make_db_session(
            tmp_path, kind="embedded", enabled=False,
        )
        client = build_client(db, secret_box)
        assert client is None
        db.close()


# ---------------------------------------------------------------------------
# 5. PUT and Test routes
# ---------------------------------------------------------------------------


class TestRoutes:
    def test_put_embedded_with_empty_username(self, admin, session):
        """PUT with kind=embedded and empty username saves successfully."""
        r = admin.put("/api/v1/download-client", json={
            "base_url": "http://engine:8080",
            "kind": "embedded",
            "username": "",
            "password": "my_token",
            "category": "movies",
        })
        assert r.status_code == 200
        data = r.json()
        assert data["kind"] == "embedded"
        assert data["username"] == ""

    def test_get_embedded_kind(self, admin, session):
        """GET after PUT shows kind: embedded."""
        admin.put("/api/v1/download-client", json={
            "base_url": "http://engine:8080",
            "kind": "embedded",
            "username": "",
            "password": "my_token",
        })
        r = admin.get("/api/v1/download-client")
        assert r.status_code == 200
        assert r.json()["kind"] == "embedded"

    def test_put_qbittorrent_empty_username_422(self, admin, session):
        """PUT with kind=qbittorrent and empty username → 422."""
        r = admin.put("/api/v1/download-client", json={
            "base_url": "http://qbittorrent:8080",
            "kind": "qbittorrent",
            "username": "",
            "password": "admin",
        })
        assert r.status_code == 422

    def test_put_default_kind_is_embedded(self, admin, session):
        """PUT without kind defaults to embedded (the built-in engine)."""
        r = admin.put("/api/v1/download-client", json={
            "base_url": "http://engine:8081",
            "username": "admin",
            "password": "pass",
        })
        assert r.status_code == 200
        assert r.json()["kind"] == "embedded"
        stored = admin.get("/api/v1/download-client")
        assert stored.status_code == 200
        assert stored.json()["kind"] == "embedded"

    def test_test_route_embedded(self, admin, session):
        """Test route for embedded returns ok with version."""

        def mock_handler(request):
            if "/engine/v1/version" in str(request.url):
                return httpx.Response(200, json={"version": "test/1.0"})
            return httpx.Response(404)

        mock_transport = httpx.MockTransport(mock_handler)

        # Save embedded config
        admin.put("/api/v1/download-client", json={
            "base_url": "http://engine:8080",
            "kind": "embedded",
            "username": "",
            "password": "t0ken",
        })

        # Override the embedded factory to use MockTransport
        import all_togetharr.downloads.routes as routes_mod

        def mock_embedded_factory(u, k, p):
            return EmbeddedEngineClient(u, k, p, transport=mock_transport)

        admin.app.dependency_overrides[
            routes_mod.get_embedded_factory
        ] = lambda: mock_embedded_factory

        try:
            r = admin.post("/api/v1/download-client/test")
            assert r.status_code == 200
            data = r.json()
            assert data["ok"] is True
            assert data["version"] == "test/1.0"
        finally:
            admin.app.dependency_overrides.clear()

    def test_test_route_qbittorrent(self, admin, session):
        """Test route for qbittorrent returns ok with a mocked version."""

        def mock_handler(request):
            if request.url.path.endswith("/api/v2/auth/login"):
                return httpx.Response(200, text="Ok.")
            if request.url.path.endswith("/api/v2/app/version"):
                return httpx.Response(200, text="v4.6.0")
            return httpx.Response(404)

        import all_togetharr.downloads.routes as routes_mod

        def mock_qbittorrent_factory(u, k, p):
            return QBittorrentClient(
                u, k, p, transport=httpx.MockTransport(mock_handler)
            )

        admin.put("/api/v1/download-client", json={
            "base_url": "http://qbittorrent:8080",
            "kind": "qbittorrent",
            "username": "admin",
            "password": "pass",
        })

        admin.app.dependency_overrides[
            routes_mod.get_qbittorrent_factory
        ] = lambda: mock_qbittorrent_factory

        try:
            r = admin.post("/api/v1/download-client/test")
            assert r.status_code == 200
            data = r.json()
            assert data["ok"] is True
            assert data["version"] == "v4.6.0"
        finally:
            admin.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 6. Real round trip with engine
# ---------------------------------------------------------------------------


class TestRealRoundTrip:
    def test_ensure_category_add_get_by_tag(self, tmp_path):
        """EmbeddedEngineClient with real engine app: ensure_category, add, get_by_tag."""
        config = _make_config(tmp_path)

        def session_factory(cfg):
            return _make_session(tmp_path, listen=cfg.listen_interfaces)

        engine_app = create_engine_app(
            config, session_factory=session_factory,
        )

        with TestClient(engine_app) as tc:
            transport = _TestClientTransportAdapter(tc)
            client = EmbeddedEngineClient(
                "http://testserver", "user", "t0ken", transport=transport,
            )

            # Ensure category through the client
            client.ensure_category("movies")

            # Add a torrent through the client
            torrent1_path = _build_torrent_file(tmp_path / "roundtrip_torrent1")
            torrent1_bytes = (torrent1_path / "data.torrent").read_bytes()
            client.add(
                AddRequest(
                    torrent_bytes=torrent1_bytes,
                    category="movies",
                    tag="rt-1",
                )
            )

            status1 = client.get_by_tag("rt-1")
            assert status1 is not None
            assert status1.category == "movies"

            # Adding the same torrent again is idempotent (409 handled as success)
            client.add(
                AddRequest(
                    torrent_bytes=torrent1_bytes,
                    category="movies",
                    tag="rt-1",
                )
            )

            # Add a second distinct torrent through the client
            torrent2_path = _build_torrent_file(tmp_path / "roundtrip_torrent2")
            torrent2_bytes = (torrent2_path / "data.torrent").read_bytes()
            client.add(
                AddRequest(
                    torrent_bytes=torrent2_bytes,
                    category="tv",
                    tag="rt-2",
                )
            )

            status2 = client.get_by_tag("rt-2")
            assert status2 is not None
            assert status2.category == "tv"
            assert status2.hash != status1.hash

            client.close()


# ---------------------------------------------------------------------------
# 7. Migration downgrade
# ---------------------------------------------------------------------------


def test_downgrade_deletes_embedded_rows(tmp_path):
    """Downgrade from 0039 removes embedded rows before restoring the check."""
    from alembic import command
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker

    from all_togetharr.downloads.models import DownloadClient
    from all_togetharr.platform.migrations import alembic_config

    db_path = tmp_path / "migrate.db"
    engine = create_engine(f"sqlite:///{db_path}")
    config = alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    Session = sessionmaker(engine)
    db = Session()
    db.add(
        DownloadClient(
            kind="embedded",
            base_url="http://engine:8080",
            username="",
            password_encrypted="x",
            category="movies",
            enabled=True,
        )
    )
    db.commit()
    db.close()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0038_users_ntfy_topic")
        rows = connection.execute(
            text("SELECT kind FROM download_clients")
        ).fetchall()
        assert rows == []
