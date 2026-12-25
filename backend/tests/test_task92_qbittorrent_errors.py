"""Task 92a: qBittorrent Test says why it fails."""

import logging
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.qbittorrent import (
    _HTML_RESPONSE_DETAIL,
    QBittorrentClient,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

BASE_URL = "http://qbittorrent:8080"
USERNAME = "admin"
PASSWORD = "secretpass-do-not-leak"

HTML_PAGE = (
    b"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"/>"
    b"<title>All-Togetharr</title></head><body>All-Togetharr</body></html>"
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_client(handler, base_url: str = BASE_URL) -> QBittorrentClient:
    return QBittorrentClient(
        base_url,
        USERNAME,
        PASSWORD,
        transport=httpx.MockTransport(handler),
    )


def login_responds(response_factory):
    """Return a handler that answers the login request with the given response."""

    def handler(request):
        if request.url.path.endswith("/api/v2/auth/login"):
            return response_factory(request)
        return httpx.Response(200, text="v5.0.0")

    return handler


def login_then(handler):
    """Answer the login with ``Ok.`` and delegate everything else."""

    def inner(request):
        if request.url.path.endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="Ok.")
        return handler(request)

    return inner


def version_error(handler, base_url: str = BASE_URL) -> DownloadClientError:
    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler, base_url=base_url) as client:
            client.version()
    return caught.value


# ---------------------------------------------------------------------------
# DownloadClientError keeps its message and gains a detail
# ---------------------------------------------------------------------------


def test_error_message_unchanged_and_detail_defaults_to_none():
    exc = DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    assert str(exc) == "Download client returned an unexpected response"
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail is None


def test_error_detail_is_stored():
    exc = DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED, detail="wrong password")
    assert str(exc) == "Download client authentication failed"
    assert exc.kind is DownloadClientErrorKind.UNAUTHORIZED
    assert exc.detail == "wrong password"


# ---------------------------------------------------------------------------
# Login success
# ---------------------------------------------------------------------------


def test_login_200_ok_succeeds():
    handler = login_responds(lambda request: httpx.Response(200, text="Ok."))
    with make_client(handler) as client:
        assert client.version() == "v5.0.0"


def test_login_204_empty_body_succeeds():
    handler = login_responds(lambda request: httpx.Response(204))
    with make_client(handler) as client:
        assert client.version() == "v5.0.0"


# ---------------------------------------------------------------------------
# Login failures
# ---------------------------------------------------------------------------


def test_login_401_is_unauthorized_with_detail():
    exc = version_error(login_responds(lambda request: httpx.Response(401)))
    assert exc.kind is DownloadClientErrorKind.UNAUTHORIZED
    assert exc.detail == "qBittorrent rejected the username or password."


def test_login_fails_body_is_unauthorized_with_detail():
    exc = version_error(login_responds(lambda request: httpx.Response(200, text="Fails.")))
    assert exc.kind is DownloadClientErrorKind.UNAUTHORIZED
    assert exc.detail == "qBittorrent rejected the username or password."


def test_login_403_explains_the_ip_ban():
    exc = version_error(login_responds(lambda request: httpx.Response(403)))
    assert exc.kind is DownloadClientErrorKind.UNAUTHORIZED
    assert exc.detail is not None
    assert "refused the login" in exc.detail
    assert "bans an" in exc.detail
    assert "IP" in exc.detail


def test_login_404_is_bad_response_with_host_and_port_hint():
    exc = version_error(login_responds(lambda request: httpx.Response(404)))
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail is not None
    assert "not a qBittorrent WebUI" in exc.detail
    assert f"{BASE_URL}/api/v2/auth/login" in exc.detail
    assert "HTTP 404" in exc.detail
    assert "Check the host and port." in exc.detail


def test_login_405_json_method_not_allowed_is_bad_response():
    """The symptom seen on a real server: the request hit All-Togetharr itself."""

    def respond(request):
        return httpx.Response(
            405,
            json={"detail": "Method Not Allowed"},
            headers={"Content-Type": "application/json"},
        )

    exc = version_error(login_responds(respond))
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail is not None
    assert "not a qBittorrent WebUI" in exc.detail
    assert "HTTP 405" in exc.detail
    assert "Method Not Allowed" not in exc.detail


def test_login_html_page_with_text_html_header_is_bad_response():
    def respond(request):
        return httpx.Response(
            200,
            content=HTML_PAGE,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    exc = version_error(login_responds(respond))
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail == _HTML_RESPONSE_DETAIL
    assert "http://192.168.1.10:8080" in (exc.detail or "")


def test_login_html_page_served_as_plain_text_is_bad_response():
    def respond(request):
        return httpx.Response(
            200,
            content=b"\xef\xbb\xbf  " + HTML_PAGE,
            headers={"Content-Type": "text/plain"},
        )

    exc = version_error(login_responds(respond))
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail == _HTML_RESPONSE_DETAIL


def test_login_unexpected_reply_has_status_and_body_snippet():
    exc = version_error(login_responds(lambda request: httpx.Response(418, text="teapot")))
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail is not None
    assert "Unexpected reply from qBittorrent login (HTTP 418)" in exc.detail
    assert "teapot" in exc.detail


def test_login_5xx_stays_unreachable():
    exc = version_error(login_responds(lambda request: httpx.Response(502, text="bad gateway")))
    assert exc.kind is DownloadClientErrorKind.UNREACHABLE
    assert exc.detail is not None
    assert "HTTP 502" in exc.detail


def test_transport_error_stays_unreachable_with_exception_detail():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    exc = version_error(handler)
    assert exc.kind is DownloadClientErrorKind.UNREACHABLE
    assert exc.detail is not None
    assert exc.detail.startswith("ConnectError: ")
    assert "connection refused" in exc.detail


# ---------------------------------------------------------------------------
# Snippet length
# ---------------------------------------------------------------------------


def test_detail_body_snippet_is_capped_at_100_characters():
    body = "x" * 150 + "TAIL"

    def respond(request):
        return httpx.Response(418, text=body)

    exc = version_error(login_responds(respond))
    assert exc.detail is not None
    assert "TAIL" not in exc.detail
    assert exc.detail.endswith("x" * 100)
    assert not exc.detail.endswith("x" * 101)


# ---------------------------------------------------------------------------
# _request details
# ---------------------------------------------------------------------------


def test_version_404_reports_the_api_path():
    exc = version_error(
        login_then(lambda request: httpx.Response(404, text="Not Found"))
    )
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE
    assert exc.detail == "qBittorrent API path not found (/api/v2/app/version answered HTTP 404)"


def test_version_500_carries_status_path_and_snippet():
    exc = version_error(
        login_then(lambda request: httpx.Response(500, text="internal boom"))
    )
    assert exc.kind is DownloadClientErrorKind.UNREACHABLE
    assert exc.detail is not None
    assert "HTTP 500" in exc.detail
    assert "/api/v2/app/version" in exc.detail
    assert "internal boom" in exc.detail


# ---------------------------------------------------------------------------
# Loopback hint
# ---------------------------------------------------------------------------


def test_loopback_hint_names_the_container_ip(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        assert host == "nas"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.1.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    exc = version_error(
        login_responds(lambda request: httpx.Response(405)),
        base_url="http://nas:8080",
    )
    assert exc.detail is not None
    assert (
        "`nas` resolves to 127.0.1.1 inside the All-Togetharr container, which is "
        "the container itself." in exc.detail
    )
    assert "Use the server's LAN IP or the qBittorrent container name instead." in exc.detail


def test_loopback_hint_is_appended_to_login_failure_detail(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    exc = version_error(login_responds(lambda request: httpx.Response(401)))
    assert exc.detail is not None
    assert exc.detail.startswith("qBittorrent rejected the username or password.")
    assert "`qbittorrent` resolves to 127.0.0.1" in exc.detail


def test_no_loopback_hint_for_literal_localhost(monkeypatch):
    def fail_getaddrinfo(*args, **kwargs):
        raise AssertionError("getaddrinfo must not run for localhost")

    monkeypatch.setattr(socket, "getaddrinfo", fail_getaddrinfo)

    exc = version_error(
        login_responds(lambda request: httpx.Response(405)),
        base_url="http://localhost:8080",
    )
    assert exc.detail is not None
    assert "resolves to" not in exc.detail


def test_no_loopback_hint_when_host_is_not_loopback(monkeypatch):
    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.10", port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    exc = version_error(login_responds(lambda request: httpx.Response(405)))
    assert exc.detail is not None
    assert "resolves to" not in exc.detail


def test_no_loopback_hint_when_resolution_fails(monkeypatch):
    def fake_getaddrinfo(*args, **kwargs):
        raise socket.gaierror("name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    exc = version_error(login_responds(lambda request: httpx.Response(405)))
    assert exc.detail is not None
    assert "resolves to" not in exc.detail


# ---------------------------------------------------------------------------
# No secrets in details or logs
# ---------------------------------------------------------------------------


def test_password_never_in_detail_or_logs(caplog):
    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    exc = version_error(login_responds(lambda request: httpx.Response(401)))
    assert exc.detail is not None
    assert PASSWORD not in exc.detail
    assert PASSWORD not in caplog.text
    assert "password=" not in caplog.text


def test_password_scrubbed_from_transport_error_detail_and_logs(caplog):
    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    def handler(request):
        raise httpx.ConnectError(f"proxy at 10.0.0.1 rejected {PASSWORD}")

    exc = version_error(handler)
    assert exc.detail is not None
    assert PASSWORD not in exc.detail
    assert "REDACTED" in exc.detail
    assert PASSWORD not in caplog.text


def test_password_never_in_detail_on_html_page(caplog):
    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    def respond(request):
        return httpx.Response(
            200, content=HTML_PAGE, headers={"Content-Type": "text/html"}
        )

    exc = version_error(login_responds(respond))
    assert PASSWORD not in (exc.detail or "")
    assert PASSWORD not in caplog.text


def test_failure_is_logged_with_status_and_body_snippet(caplog):
    caplog.set_level(logging.WARNING, logger="all_togetharr.downloads.qbittorrent")

    exc = version_error(
        login_responds(lambda request: httpx.Response(418, text="I am a teapot"))
    )
    assert exc.kind is DownloadClientErrorKind.BAD_RESPONSE

    records = [
        r for r in caplog.records
        if r.name == "all_togetharr.downloads.qbittorrent" and r.levelno == logging.WARNING
    ]
    assert records, "expected a WARNING on all_togetharr.downloads.qbittorrent"
    text = "\n".join(r.getMessage() for r in records)
    assert "HTTP 418" in text
    assert "I am a teapot" in text
    assert PASSWORD not in text


def test_request_failure_is_logged_with_status_and_path(caplog):
    caplog.set_level(logging.WARNING, logger="all_togetharr.downloads.qbittorrent")

    version_error(login_then(lambda request: httpx.Response(404, text="Not Found")))

    text = "\n".join(
        r.getMessage()
        for r in caplog.records
        if r.name == "all_togetharr.downloads.qbittorrent"
    )
    assert "HTTP 404" in text
    assert "/api/v2/app/version" in text
    assert PASSWORD not in text


# ---------------------------------------------------------------------------
# /api/v1/download-client/test returns the detail
# ---------------------------------------------------------------------------

LOGIN_PASSWORD = "test-login-password"


def _login_as_admin(client) -> None:
    with client.app.state.session_factory() as db_session:
        create_user(db_session, "Admin", Role.ADMIN, password=LOGIN_PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login",
        json={"name": "Admin", "password": LOGIN_PASSWORD},
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as_admin(client)
    return client


def _override_qbittorrent(admin: TestClient, handler) -> None:
    import all_togetharr.downloads.routes as routes_mod

    def factory(base_url, username, password):
        return QBittorrentClient(
            base_url, username, password, transport=httpx.MockTransport(handler)
        )

    admin.app.dependency_overrides[routes_mod.get_qbittorrent_factory] = lambda: factory


def _save_config(admin: TestClient) -> None:
    response = admin.put(
        "/api/v1/download-client",
        json={
            "base_url": BASE_URL,
            "kind": "qbittorrent",
            "username": USERNAME,
            "password": PASSWORD,
        },
    )
    assert response.status_code == 200


def test_test_endpoint_returns_detail_on_method_not_allowed(admin):
    def handler(request):
        return httpx.Response(
            405,
            json={"detail": "Method Not Allowed"},
            headers={"Content-Type": "application/json"},
        )

    _save_config(admin)
    _override_qbittorrent(admin, handler)
    try:
        response = admin.post("/api/v1/download-client/test")
    finally:
        admin.app.dependency_overrides.clear()

    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is False
    assert data["version"] is None
    assert data["error_kind"] == "bad_response"
    assert "not a qBittorrent WebUI" in data["detail"]
    assert "HTTP 405" in data["detail"]
    assert PASSWORD not in data["detail"]


def test_test_endpoint_returns_detail_for_unauthorized(admin):
    def handler(request):
        return httpx.Response(200, text="Fails.")

    _save_config(admin)
    _override_qbittorrent(admin, handler)
    try:
        response = admin.post("/api/v1/download-client/test")
    finally:
        admin.app.dependency_overrides.clear()

    data = response.json()
    assert data["ok"] is False
    assert data["error_kind"] == "unauthorized"
    assert data["detail"] == "qBittorrent rejected the username or password."


def test_test_endpoint_has_null_detail_on_success(admin):
    def handler(request):
        if request.url.path.endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="Ok.")
        return httpx.Response(200, text="v5.0.0")

    _save_config(admin)
    _override_qbittorrent(admin, handler)
    try:
        response = admin.post("/api/v1/download-client/test")
    finally:
        admin.app.dependency_overrides.clear()

    data = response.json()
    assert data["ok"] is True
    assert data["version"] == "v5.0.0"
    assert data["error_kind"] is None
    assert data["detail"] is None
