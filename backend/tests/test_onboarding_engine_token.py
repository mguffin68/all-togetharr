"""Onboarding B1: engine token from the container environment (server)."""

import logging

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from all_togetharr.downloads.client import DownloadClientError, DownloadClientErrorKind
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.routes import get_embedded_factory
from all_togetharr.main import create_app
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.logging import get_log_buffer
from all_togetharr.platform.settings import Settings

PASSWORD = "correct horse battery"
CLIENT_URL = "/api/v1/download-client"
TOKEN_URL = f"{CLIENT_URL}/engine-token"
ENGINE_URL = "http://engine:8081"
# Made-up marker for tests only; it is not a real secret.
MARKER = "onb-b1-made-up-marker-token-7f3a9c2e"

NO_CONTAINER_TOKEN = "This container has no ENGINE_TOKEN. Enter the engine token instead."
WRONG_TARGET = (
    "The container's token only works with the built-in engine at http://engine:8081."
)
BOTH = "Send either a password or use_container_token, not both."
NEED_AGAIN = "Enter the password or token again after changing the type or address."


def login_as(client, role=Role.ADMIN, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def marked_client(settings):
    marked = settings.model_copy(
        update={"engine_token": SecretStr(MARKER), "log_level": "DEBUG"}
    )
    with TestClient(create_app(marked)) as client:
        yield client


@pytest.fixture
def marked_admin(marked_client):
    login_as(marked_client)
    return marked_client


@pytest.fixture
def plain_admin(client):
    login_as(client)
    return client


def save_with_container_token(api, **overrides):
    body = {
        "kind": "embedded",
        "base_url": ENGINE_URL,
        "username": "",
        "use_container_token": True,
    }
    body.update(overrides)
    return api.put(CLIENT_URL, json=body)


# ---------------------------------------------------------------------------
# Settings: SecretStr, blank becomes None, never printed
# ---------------------------------------------------------------------------


def test_engine_token_from_environment_is_a_secret_str(monkeypatch):
    monkeypatch.setenv("ENGINE_TOKEN", MARKER)

    loaded = Settings()

    assert isinstance(loaded.engine_token, SecretStr)
    assert loaded.engine_token.get_secret_value() == MARKER
    assert str(loaded.engine_token) == "**********"
    assert MARKER not in repr(loaded)
    assert MARKER not in str(loaded)
    assert "**********" in repr(loaded)


@pytest.mark.parametrize("blank", ["", "   ", "\n\t"])
def test_blank_engine_token_from_environment_is_none(monkeypatch, blank):
    monkeypatch.setenv("ENGINE_TOKEN", blank)

    assert Settings().engine_token is None


def test_blank_engine_token_keyword_is_none():
    assert Settings(engine_token="").engine_token is None
    assert Settings(engine_token="  ").engine_token is None


def test_unset_engine_token_is_none():
    assert Settings().engine_token is None


# ---------------------------------------------------------------------------
# GET /api/v1/download-client/engine-token: yes or no only, admin only
# ---------------------------------------------------------------------------


def test_engine_token_endpoint_reports_available_when_set(marked_admin):
    response = marked_admin.get(TOKEN_URL)

    assert response.status_code == 200
    assert response.json() == {"available": True}
    assert MARKER not in response.text


def test_engine_token_endpoint_reports_unavailable_when_missing(plain_admin):
    response = plain_admin.get(TOKEN_URL)

    assert response.status_code == 200
    assert response.json() == {"available": False}


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER, Role.VIEWER])
def test_engine_token_endpoint_refuses_non_admins(marked_client, role):
    login_as(marked_client, role, "Someone")

    response = marked_client.get(TOKEN_URL)

    assert response.status_code == 403
    assert MARKER not in response.text


def test_engine_token_endpoint_requires_sign_in(marked_client):
    response = marked_client.get(TOKEN_URL)

    assert response.status_code == 401
    assert MARKER not in response.text


# ---------------------------------------------------------------------------
# Saving with use_container_token
# ---------------------------------------------------------------------------


def test_use_container_token_saves_the_encrypted_marker(marked_admin):
    response = save_with_container_token(marked_admin)

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "embedded"
    assert body["base_url"] == ENGINE_URL
    assert body["has_password"] is True
    assert "password" not in body
    assert "password_encrypted" not in body
    assert MARKER not in response.text

    with marked_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.password_encrypted != MARKER
        assert MARKER not in stored.password_encrypted
        assert stored.base_url == ENGINE_URL
    secret_box = marked_admin.app.state.secret_box
    assert secret_box.decrypt(stored.password_encrypted) == MARKER

    get_response = marked_admin.get(CLIENT_URL)
    assert get_response.status_code == 200
    assert MARKER not in get_response.text


def test_use_container_token_never_returns_or_logs_the_marker(marked_admin, caplog):
    stream_records: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record):
            stream_records.append(self.format(record))

    handler = Capture()
    root = logging.getLogger()
    root.addHandler(handler)
    caplog.set_level(logging.DEBUG)
    assert root.level == logging.DEBUG
    try:
        token_response = marked_admin.get(TOKEN_URL)
        settings_response = marked_admin.get("/api/v1/settings")
        one_setting_response = marked_admin.get("/api/v1/settings/engine_token")
        put_response = save_with_container_token(marked_admin)
        get_response = marked_admin.get(CLIENT_URL)

        class FakeClient:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return None

            def version(self):
                return "test/1.0"

        received = {}

        def factory(username, kind, password):
            received["password"] = password
            return FakeClient()

        marked_admin.app.dependency_overrides[get_embedded_factory] = lambda: factory
        try:
            test_response = marked_admin.post(f"{CLIENT_URL}/test")
        finally:
            marked_admin.app.dependency_overrides.clear()
    finally:
        root.removeHandler(handler)

    assert token_response.json() == {"available": True}
    assert settings_response.status_code == 200
    assert one_setting_response.status_code == 404
    assert put_response.status_code == 200
    assert get_response.status_code == 200
    assert test_response.status_code == 200
    assert test_response.json()["ok"] is True
    assert test_response.json()["version"] == "test/1.0"
    assert received["password"] == MARKER

    responses = (
        token_response,
        settings_response,
        one_setting_response,
        put_response,
        get_response,
        test_response,
    )
    for response in responses:
        assert MARKER not in response.text
    assert "engine_token" not in settings_response.text

    settings = marked_admin.app.state.settings
    assert MARKER not in repr(settings)
    assert MARKER not in str(settings)
    assert MARKER not in caplog.text
    assert MARKER not in "\n".join(stream_records)
    assert MARKER not in str(get_log_buffer().records())


@pytest.mark.parametrize("password", ["typed-secret", ""])
def test_use_container_token_and_a_password_are_refused(marked_admin, password):
    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": ENGINE_URL,
            "username": "",
            "password": password,
            "use_container_token": True,
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == BOTH
    assert MARKER not in response.text

    with marked_admin.app.state.session_factory() as db_session:
        assert db_session.query(DownloadClientModel).count() == 0


def test_use_container_token_with_null_password_is_allowed(marked_admin):
    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": ENGINE_URL,
            "username": "",
            "password": None,
            "use_container_token": True,
        },
    )

    assert response.status_code == 200
    assert response.json()["has_password"] is True


def test_use_container_token_needs_a_configured_token(plain_admin):
    response = save_with_container_token(plain_admin)

    assert response.status_code == 422
    assert response.json()["detail"] == NO_CONTAINER_TOKEN

    with plain_admin.app.state.session_factory() as db_session:
        assert db_session.query(DownloadClientModel).count() == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"kind": "qbittorrent", "username": "admin"},
        {"base_url": "http://engine:8080"},
        {"base_url": "https://engine:8081"},
        {"base_url": "http://other:8081"},
        {"base_url": "http://engine:8081/path"},
        {"base_url": "http://engine:8081?x=1"},
        {"base_url": "http://user@engine:8081"},
    ],
)
def test_use_container_token_only_for_the_builtin_engine_at_the_exact_url(
    marked_admin, overrides
):
    response = save_with_container_token(marked_admin, **overrides)

    assert response.status_code == 422
    assert response.json()["detail"] == WRONG_TARGET
    assert MARKER not in response.text

    with marked_admin.app.state.session_factory() as db_session:
        assert db_session.query(DownloadClientModel).count() == 0


def test_typed_password_still_works_for_another_address(marked_admin):
    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": "http://engine:8080",
            "username": "",
            "password": "typed-by-hand",
        },
    )

    assert response.status_code == 200
    assert response.json()["has_password"] is True


# ---------------------------------------------------------------------------
# Changing type or address needs the secret again
# ---------------------------------------------------------------------------


def test_changing_the_saved_engine_address_without_a_secret_is_refused(
    marked_admin, caplog
):
    caplog.set_level(logging.DEBUG)
    assert save_with_container_token(marked_admin).status_code == 200
    with marked_admin.app.state.session_factory() as db_session:
        before = db_session.query(DownloadClientModel).one().password_encrypted

    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": "http://other:8081",
            "username": "",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == NEED_AGAIN
    assert MARKER not in response.text
    assert MARKER not in caplog.text
    with marked_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.base_url == ENGINE_URL
        assert stored.password_encrypted == before


def test_changing_the_client_type_without_a_secret_is_refused(marked_admin):
    assert save_with_container_token(marked_admin).status_code == 200
    with marked_admin.app.state.session_factory() as db_session:
        before = db_session.query(DownloadClientModel).one().password_encrypted

    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "qbittorrent",
            "base_url": ENGINE_URL,
            "username": "admin",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == NEED_AGAIN
    with marked_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.kind == "embedded"
        assert stored.password_encrypted == before


def test_changing_from_qbittorrent_to_embedded_without_a_secret_is_refused(
    plain_admin,
):
    first = plain_admin.put(
        CLIENT_URL,
        json={
            "kind": "qbittorrent",
            "base_url": "http://qb.example.com",
            "username": "admin",
            "password": "typed-by-hand",
        },
    )
    assert first.status_code == 200

    response = plain_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": ENGINE_URL,
            "username": "",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"] == NEED_AGAIN
    with plain_admin.app.state.session_factory() as db_session:
        assert db_session.query(DownloadClientModel).one().kind == "qbittorrent"


def test_changing_the_saved_engine_address_with_a_password_works(marked_admin):
    assert save_with_container_token(marked_admin).status_code == 200

    response = marked_admin.put(
        CLIENT_URL,
        json={
            "kind": "embedded",
            "base_url": "http://other:8081",
            "username": "",
            "password": "typed-again",
        },
    )

    assert response.status_code == 200
    with marked_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.base_url == "http://other:8081"
    assert (
        marked_admin.app.state.secret_box.decrypt(stored.password_encrypted)
        == "typed-again"
    )


def test_keeping_the_saved_engine_address_without_a_secret_keeps_the_token(
    marked_admin,
):
    assert save_with_container_token(marked_admin).status_code == 200
    with marked_admin.app.state.session_factory() as db_session:
        before = db_session.query(DownloadClientModel).one().password_encrypted

    response = marked_admin.put(
        CLIENT_URL,
        json={"kind": "embedded", "base_url": ENGINE_URL, "username": ""},
    )

    assert response.status_code == 200
    with marked_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.password_encrypted == before


def test_changing_qbittorrent_address_without_a_secret_keeps_stored_password(
    plain_admin,
):
    first = plain_admin.put(
        CLIENT_URL,
        json={
            "kind": "qbittorrent",
            "base_url": "http://qb-one.example.com",
            "username": "admin",
            "password": "typed-by-hand",
        },
    )
    assert first.status_code == 200
    with plain_admin.app.state.session_factory() as db_session:
        before = db_session.query(DownloadClientModel).one().password_encrypted

    response = plain_admin.put(
        CLIENT_URL,
        json={
            "kind": "qbittorrent",
            "base_url": "http://qb-two.example.com",
            "username": "admin",
        },
    )

    assert response.status_code == 200
    with plain_admin.app.state.session_factory() as db_session:
        stored = db_session.query(DownloadClientModel).one()
        assert stored.base_url == "http://qb-two.example.com"
        assert stored.password_encrypted == before


# ---------------------------------------------------------------------------
# The token never follows a redirect to another address
# ---------------------------------------------------------------------------


def test_embedded_client_does_not_follow_redirects_or_forward_the_token():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/engine/v1/version":
            return httpx.Response(
                302, headers={"Location": "http://engine:8081/steal"}
            )
        return httpx.Response(200, json={"version": "1.0"})

    client = EmbeddedEngineClient(
        "http://engine:8081", "", MARKER, transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(DownloadClientError) as excinfo:
            client.version()
    finally:
        client.close()

    assert excinfo.value.kind == DownloadClientErrorKind.BAD_RESPONSE
    assert [str(request.url) for request in requests] == [
        "http://engine:8081/engine/v1/version"
    ]
    assert requests[0].headers["authorization"] == f"Bearer {MARKER}"
    assert all(str(request.url).endswith("/steal") is False for request in requests)


def test_embedded_client_does_not_follow_a_redirect_to_another_host():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.host == "engine":
            return httpx.Response(
                307, headers={"Location": "http://elsewhere.example/engine/v1/version"}
            )
        return httpx.Response(200, json={"version": "1.0"})

    client = EmbeddedEngineClient(
        "http://engine:8081", "", MARKER, transport=httpx.MockTransport(handler)
    )
    try:
        with pytest.raises(DownloadClientError):
            client.version()
    finally:
        client.close()

    assert [request.url.host for request in requests] == ["engine"]
