"""Tests for Task E11: engine settings passthrough routes.

Covers:
- EmbeddedEngineClient.get_engine_settings / put_engine_settings
  (GET/PUT path, Bearer header, parsed model, error mapping, token not leaked)
- Routes: GET/PUT 200, 422 client validation, 409 kind/config/disabled,
  502 engine error, 403 MANAGER, 401 no auth.
"""

import json
from typing import Any

import httpx
import pytest

from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.routes import (
    get_embedded_factory,
)
from all_togetharr.downloads.service import get_client_config
from all_togetharr.engine.settings import EngineSettings
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASSWORD = "correct horse battery"
ENGINE_TOKEN = "super-secret-engine-token"


def _login_as(test_client, role, name="Admin"):
    with test_client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = test_client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as(client, Role.ADMIN, name="AdminE11")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


@pytest.fixture(autouse=True)
def _clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


class _RecordingTransport(httpx.BaseTransport):
    """Transport that records every request and answers from a handler."""

    def __init__(self, handler: Any = None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._handler is None:
            return httpx.Response(200, text="Ok.")
        return self._handler(request)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def last_json(self) -> Any:
        return json.loads(self.requests[-1].content.decode("utf-8"))


# ---------------------------------------------------------------------------
# Default settings used across tests
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS = EngineSettings.defaults()
DEFAULT_JSON = DEFAULT_SETTINGS.model_dump()


def _make_client(transport) -> EmbeddedEngineClient:
    return EmbeddedEngineClient(
        "http://engine:8080", "user", ENGINE_TOKEN, transport=transport,
    )


# ===========================================================================
# 1. Client — GET /engine/v1/settings
# ===========================================================================

class TestClientGetEngineSettings:
    """EmbeddedEngineClient.get_engine_settings."""

    def test_gets_correct_path(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        client.get_engine_settings()
        assert transport.paths() == ["/engine/v1/settings"]
        client.close()

    def test_sends_bearer_header(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        client.get_engine_settings()
        assert transport.requests[-1].headers["authorization"] == (
            f"Bearer {ENGINE_TOKEN}"
        )
        client.close()

    def test_returns_parsed_model(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        result = client.get_engine_settings()
        assert isinstance(result, EngineSettings)
        assert result.download_limit_kib == 0
        assert result.listen_port == 6881
        assert result.encryption == "prefer"
        client.close()

    def test_malformed_body_missing_key(self):
        """Missing a required key → BAD_RESPONSE."""
        bad = {k: v for k, v in DEFAULT_JSON.items() if k != "dht"}
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(200, json=bad))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_malformed_body_wrong_type(self):
        """encryption: 'weird' → BAD_RESPONSE (not a valid literal)."""
        bad = {**DEFAULT_JSON, "encryption": "weird"}
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(200, json=bad))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    @pytest.mark.parametrize("status_code", [401, 403])
    def test_401_and_403_are_unauthorized(self, status_code):
        """403 means the token lacks the admin scope; still an auth failure."""
        client = _make_client(
            _RecordingTransport(
                lambda request: httpx.Response(status_code)
            )
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.UNAUTHORIZED
        client.close()

    def test_422_is_rejected(self):
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(422))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_500_is_bad_response(self):
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(500))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_connect_error_maps_like_action(self):
        """A connection error raises UNREACHABLE, matching action/detail."""
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")
        client = _make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.get_engine_settings()
        assert exc_info.value.kind == DownloadClientErrorKind.UNREACHABLE
        client.close()

    def test_token_not_in_error_string(self):
        """The engine token must never appear in an error or log."""
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")
        client = _make_client(_RecordingTransport(handler))
        try:
            client.get_engine_settings()
        except DownloadClientError as exc:
            error_str = str(exc)
        client.close()
        assert ENGINE_TOKEN not in error_str


# ===========================================================================
# 2. Client — PUT /engine/v1/settings
# ===========================================================================

class TestClientPutEngineSettings:
    """EmbeddedEngineClient.put_engine_settings."""

    def test_put_correct_path_and_body(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        client.put_engine_settings(DEFAULT_SETTINGS)
        assert transport.paths() == ["/engine/v1/settings"]
        assert transport.requests[-1].method == "PUT"
        assert transport.last_json() == DEFAULT_JSON
        client.close()

    def test_put_sends_bearer_header(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        client.put_engine_settings(DEFAULT_SETTINGS)
        assert transport.requests[-1].headers["authorization"] == (
            f"Bearer {ENGINE_TOKEN}"
        )
        client.close()

    def test_returns_parsed_model(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=DEFAULT_JSON))
        client = _make_client(transport)
        result = client.put_engine_settings(DEFAULT_SETTINGS)
        assert isinstance(result, EngineSettings)
        assert result.download_limit_kib == 0
        client.close()

    def test_malformed_body_missing_key(self):
        bad = {k: v for k, v in DEFAULT_JSON.items() if k != "dht"}
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(200, json=bad))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.put_engine_settings(DEFAULT_SETTINGS)
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    @pytest.mark.parametrize("status_code", [401, 403])
    def test_401_and_403_are_unauthorized(self, status_code):
        client = _make_client(
            _RecordingTransport(
                lambda request: httpx.Response(status_code)
            )
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.put_engine_settings(DEFAULT_SETTINGS)
        assert exc_info.value.kind == DownloadClientErrorKind.UNAUTHORIZED
        client.close()

    def test_422_is_rejected(self):
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(422))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.put_engine_settings(DEFAULT_SETTINGS)
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_500_is_bad_response(self):
        client = _make_client(
            _RecordingTransport(lambda request: httpx.Response(500))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.put_engine_settings(DEFAULT_SETTINGS)
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_connect_error_maps_like_action(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")
        client = _make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.put_engine_settings(DEFAULT_SETTINGS)
        assert exc_info.value.kind == DownloadClientErrorKind.UNREACHABLE
        client.close()

    def test_token_not_in_error_string(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("Connection refused")
        client = _make_client(_RecordingTransport(handler))
        try:
            client.put_engine_settings(DEFAULT_SETTINGS)
        except DownloadClientError as exc:
            error_str = str(exc)
        client.close()
        assert ENGINE_TOKEN not in error_str


# ===========================================================================
# 3. Route tests
# ===========================================================================

class TestRouteEngineSettings:
    """GET/PUT /api/v1/download-client/engine-settings routes."""

    def _use_engine_client(self, test_client, fake) -> None:
        test_client.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: fake
        )

    def _use_recording_factory(self, test_client) -> list[Any]:
        """Install a factory that records every client it builds.

        The returned list stays empty when the route refuses the request
        before building a client.
        """
        built: list[Any] = []

        def factory(u, k, p) -> _RecordingClient:
            client = _RecordingClient(settings=DEFAULT_SETTINGS)
            built.append(client)
            return client

        test_client.app.dependency_overrides[get_embedded_factory] = lambda: factory
        return built

    def _get_engine_settings(self, test_client):
        return test_client.get("/api/v1/download-client/engine-settings")

    def _put_engine_settings(self, test_client, body=None):
        if body is None:
            body = DEFAULT_JSON
        return test_client.put(
            "/api/v1/download-client/engine-settings",
            json=body,
        )

    def _save_embedded_config(self, test_client, enabled=True):
        """Save an embedded download client config through the admin API."""
        response = test_client.put(
            "/api/v1/download-client",
            json={
                "base_url": "http://engine:8080",
                "kind": "embedded",
                "username": "",
                "password": ENGINE_TOKEN,
                "enabled": enabled,
            },
        )
        assert response.status_code == 200

    # -- success: GET -----------------------------------------------------

    def test_get_200_with_all_keys(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(settings=DEFAULT_SETTINGS)
        self._use_engine_client(admin, fake)

        response = self._get_engine_settings(admin)

        assert response.status_code == 200
        body = response.json()
        assert set(body.keys()) == {
            "download_limit_kib", "upload_limit_kib",
            "max_active_downloads", "max_active_seeds",
            "max_active_torrents", "listen_port",
            "dht", "lsd", "encryption",
            "pex", "max_active_checking", "queueing_enabled",
            "dont_count_slow_torrents", "slow_download_kib",
            "slow_upload_kib", "inactivity_timer_seconds",
            "restart_required",
        }
        assert len(body) == 17
        assert fake.closed

    def test_get_200_round_trip(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(settings=DEFAULT_SETTINGS)
        self._use_engine_client(admin, fake)

        response = self._get_engine_settings(admin)

        assert response.status_code == 200
        body = response.json()
        assert body["listen_port"] == 6881
        assert body["encryption"] == "prefer"
        assert body["dht"] is True
        assert body["lsd"] is True

    # -- success: PUT -----------------------------------------------------

    def test_put_200_round_trip(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(settings=DEFAULT_SETTINGS)
        self._use_engine_client(admin, fake)

        response = self._put_engine_settings(admin)

        assert response.status_code == 200
        body = response.json()
        assert body["listen_port"] == 6881
        assert fake.settings_received == DEFAULT_SETTINGS
        assert fake.closed

    def test_put_200_returns_what_the_engine_stored(self, admin):
        """The PUT response carries the engine's value, not the request's."""
        self._save_embedded_config(admin)
        stored = DEFAULT_SETTINGS.model_copy(update={"listen_port": 7000})
        fake = _RecordingClient(settings=stored)
        self._use_engine_client(admin, fake)

        response = self._put_engine_settings(admin)

        assert response.status_code == 200
        body = response.json()
        assert body["listen_port"] == 7000
        assert fake.settings_received == DEFAULT_SETTINGS

    def test_put_200_fake_received_model(self, admin):
        self._save_embedded_config(admin)
        custom = EngineSettings(
            download_limit_kib=100,
            upload_limit_kib=50,
            max_active_downloads=10,
            max_active_seeds=20,
            max_active_torrents=100,
            listen_port=9999,
            dht=False,
            lsd=False,
            encryption="require",
            pex=True,
            max_active_checking=3,
            queueing_enabled=True,
            dont_count_slow_torrents=True,
            slow_download_kib=5,
            slow_upload_kib=6,
            inactivity_timer_seconds=120,
        )
        fake = _RecordingClient(settings=custom)
        self._use_engine_client(admin, fake)

        self._put_engine_settings(admin, custom.model_dump())

        assert fake.settings_received == custom

    # -- 422: client validation -------------------------------------------

    def test_put_422_listen_port_out_of_range(self, admin):
        self._save_embedded_config(admin)
        bad = {**DEFAULT_JSON, "listen_port": 80}

        response = self._put_engine_settings(admin, bad)

        assert response.status_code == 422

    def test_put_422_encryption_weird(self, admin):
        self._save_embedded_config(admin)
        bad = {**DEFAULT_JSON, "encryption": "weird"}

        response = self._put_engine_settings(admin, bad)

        assert response.status_code == 422

    def test_put_422_missing_key(self, admin):
        self._save_embedded_config(admin)
        bad = {k: v for k, v in DEFAULT_JSON.items() if k != "dht"}

        response = self._put_engine_settings(admin, bad)

        assert response.status_code == 422

    def test_put_422_extra_key(self, admin):
        self._save_embedded_config(admin)
        bad = {**DEFAULT_JSON, "extra_key": "value"}

        response = self._put_engine_settings(admin, bad)

        assert response.status_code == 422

    def test_put_422_fake_not_called(self, admin):
        self._save_embedded_config(admin)
        bad = {**DEFAULT_JSON, "listen_port": 80}
        built = self._use_recording_factory(admin)

        self._put_engine_settings(admin, bad)

        assert built == []

    @pytest.mark.parametrize(
        "field, value", [("dht", "yes"), ("download_limit_kib", True)]
    )
    def test_put_422_bool_rejection(self, admin, field, value):
        """Strict types: no bool/str coercion, so the engine is never called."""
        self._save_embedded_config(admin)
        bad = {**DEFAULT_JSON, field: value}
        built = self._use_recording_factory(admin)

        response = self._put_engine_settings(admin, bad)

        assert response.status_code == 422
        assert built == []

    # -- 409: not configured / disabled / wrong kind ----------------------

    def test_409_qbittorrent_configured(self, admin):
        response = admin.put(
            "/api/v1/download-client",
            json={
                "base_url": "http://qb:8080",
                "kind": "qbittorrent",
                "username": "admin",
                "password": "pass",
            },
        )
        assert response.status_code == 200
        built = self._use_recording_factory(admin)

        for response in (
            self._get_engine_settings(admin),
            self._put_engine_settings(admin),
        ):
            assert response.status_code == 409
            assert response.json()["detail"] == _ENGINE_NOT_CONFIGURED
        assert built == []

    def test_409_no_client_configured(self, admin):
        built = self._use_recording_factory(admin)

        for response in (
            self._get_engine_settings(admin),
            self._put_engine_settings(admin),
        ):
            assert response.status_code == 409
            assert response.json()["detail"] == _ENGINE_NOT_CONFIGURED
        assert built == []

    def test_409_disabled(self, admin):
        self._save_embedded_config(admin, enabled=False)
        built = self._use_recording_factory(admin)

        for response in (
            self._get_engine_settings(admin),
            self._put_engine_settings(admin),
        ):
            assert response.status_code == 409
            assert response.json()["detail"] == _ENGINE_NOT_CONFIGURED
        assert built == []

    # -- 502: engine error -----------------------------------------------

    def test_get_502_with_error_kind(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(
            get_error=DownloadClientError(
                DownloadClientErrorKind.UNREACHABLE, "connection refused"
            ),
        )
        self._use_engine_client(admin, fake)

        response = self._get_engine_settings(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unreachable"
        assert body["detail"] == "connection refused"
        assert fake.closed

    def test_put_502_with_error_kind(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(
            put_error=DownloadClientError(
                DownloadClientErrorKind.UNREACHABLE, "connection refused"
            ),
        )
        self._use_engine_client(admin, fake)

        response = self._put_engine_settings(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unreachable"
        assert body["detail"] == "connection refused"
        assert fake.closed

    def test_get_502_decrypt_failure(self, admin, session):
        """An unreadable stored secret is UNAUTHORIZED through build_client."""
        self._save_embedded_config(admin)
        get_client_config(session).password_encrypted = "not-a-fernet-token"
        session.commit()
        built = self._use_recording_factory(admin)

        response = self._get_engine_settings(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unauthorized"
        assert body["detail"] == "Download client authentication failed"
        assert built == []

    def test_put_502_decrypt_failure(self, admin, session):
        self._save_embedded_config(admin)
        get_client_config(session).password_encrypted = "not-a-fernet-token"
        session.commit()
        built = self._use_recording_factory(admin)

        response = self._put_engine_settings(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unauthorized"
        assert built == []

    # -- 403: MANAGER role -----------------------------------------------

    def test_403_manager_role(self, admin):
        self._save_embedded_config(admin)
        fake = _RecordingClient(settings=DEFAULT_SETTINGS)
        self._use_engine_client(admin, fake)
        _login_as(admin, Role.MANAGER, name="ManagerE11")

        response = self._get_engine_settings(admin)

        assert response.status_code == 403

    # -- 401: no auth ----------------------------------------------------

    def test_401_no_auth(self, client):
        response = client.get("/api/v1/download-client/engine-settings")

        assert response.status_code == 401


# ===========================================================================
# 4. Fake embedded client for route tests
# ===========================================================================

_ENGINE_NOT_CONFIGURED = (
    "The built-in engine is not the configured download client"
)


class _RecordingClient:
    """A minimal EmbeddedEngineClient stand-in for route tests."""

    def __init__(
        self,
        *,
        settings: EngineSettings | None = None,
        get_error: DownloadClientError | None = None,
        put_error: DownloadClientError | None = None,
        restart_required: bool = False,
    ) -> None:
        self.settings_received: EngineSettings | None = None
        self._settings = settings
        self._get_error = get_error
        self._put_error = put_error
        self._restart_required = restart_required
        self.closed = False

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def get_engine_settings(self) -> EngineSettings:
        if self._get_error is not None:
            raise self._get_error
        if self._settings is None:
            return EngineSettings.defaults()
        return self._settings

    def get_engine_status(self) -> bool:
        return self._restart_required

    def put_engine_settings(self, settings: EngineSettings) -> EngineSettings:
        if self._put_error is not None:
            raise self._put_error
        self.settings_received = settings
        if self._settings is None:
            return EngineSettings.defaults()
        return self._settings
