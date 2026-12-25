"""Tests for backend/src/all_togetharr/indexers/cardigann/client.py."""

import logging
from datetime import UTC, datetime

import httpx
import pytest

from all_togetharr.indexers.cardigann.client import (
    CardigannClient,
    CardigannError,
    ErrorKind,
    SessionBlob,
    parse_cookie_header,
)

SITE_LINK = "https://tracker.test/"


def _make_client(
    *,
    secrets: list[str] | None = None,
    user_agent: str | None = None,
    transport: httpx.BaseTransport | None = None,
) -> CardigannClient:
    kwargs: dict = {
        "site_link": SITE_LINK,
        "secrets": secrets or [],
        "transport": transport,
    }
    if user_agent is not None:
        kwargs["user_agent"] = user_agent
    return CardigannClient(**kwargs)


# ---------------------------------------------------------------------------
# 1. User-Agent handling
# ---------------------------------------------------------------------------


def test_default_user_agent():
    handler_calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        handler_calls.append(req)
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    client.request("GET", "/")
    assert len(handler_calls) == 1
    ua = "Mozilla/5.0 (X11; Linux x86_64;"
    ua += " rv:128.0) Gecko/20100101 Firefox/128.0"
    assert handler_calls[0].headers["user-agent"] == ua


def test_passed_header_is_sent():
    handler_calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        handler_calls.append(req)
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    client.request("GET", "/", headers={"X-Custom": "val"})
    assert handler_calls[0].headers["x-custom"] == "val"


def test_passed_user_agent_overrides():
    handler_calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        handler_calls.append(req)
        return httpx.Response(200)

    client = _make_client(
        transport=httpx.MockTransport(handler),
        user_agent="CustomUA/1.0",
    )
    client.request("GET", "/")
    assert handler_calls[0].headers["user-agent"] == "CustomUA/1.0"


# ---------------------------------------------------------------------------
# 2. resolve()
# ---------------------------------------------------------------------------


def test_resolve_relative():
    client = _make_client()
    assert client.resolve("login.php") == "https://tracker.test/login.php"


def test_resolve_with_base():
    client = _make_client()
    assert client.resolve("x.php", base="https://tracker.test/a/b.php") == "https://tracker.test/a/x.php"


# ---------------------------------------------------------------------------
# 3. Cookie persistence from Set-Cookie header
# ---------------------------------------------------------------------------


def test_response_set_cookie_persists():
    def handler(req: httpx.Request) -> httpx.Response:
        # First request: set a cookie
        if "/login" in str(req.url):
            return httpx.Response(200, headers={"Set-Cookie": "sid=abc123; Path=/"})
        # Second request: should carry the cookie
        assert "sid=abc123" in req.headers.get("cookie", "")
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    client.request("GET", "/login")
    assert client.cookies == {"sid": "abc123"}
    client.request("GET", "/")


# ---------------------------------------------------------------------------
# 4. 302 redirect with cookie, then 200
# ---------------------------------------------------------------------------


def test_redirect_followed_cookies_stick():
    def handler(req: httpx.Request) -> httpx.Response:
        if "/login" in str(req.url):
            return httpx.Response(302, headers={"Location": "/home", "Set-Cookie": "uid=1"})
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    resp = client.request("GET", "/login", follow_redirects=True)
    assert resp.status_code == 200
    assert client.cookies["uid"] == "1"


# ---------------------------------------------------------------------------
# 5. set_cookies replaces, not merges
# ---------------------------------------------------------------------------


def test_set_cookies_replaces():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Set-Cookie": "sid=abc123; Path=/"})

    client = _make_client(transport=httpx.MockTransport(handler))
    client.request("GET", "/login")
    assert client.cookies == {"sid": "abc123"}
    client.set_cookies({"a": "1"})
    assert client.cookies == {"a": "1"}


# ---------------------------------------------------------------------------
# 6. parse_cookie_header
# ---------------------------------------------------------------------------


def test_parse_cookie_header_basic():
    assert parse_cookie_header("a=1; b=x=y; ; c") == {"a": "1", "b": "x=y"}


def test_parse_cookie_header_none():
    assert parse_cookie_header(None) == {}


# ---------------------------------------------------------------------------
# 7. SessionBlob round-trip and export/load_session
# ---------------------------------------------------------------------------


def test_session_blob_round_trip():
    blob = SessionBlob(
        {"a": "1"},
        datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC),
        "UA",
    )
    text = blob.to_json()
    restored = SessionBlob.from_json(text)
    assert restored.cookies == {"a": "1"}
    assert restored.expires_at == datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)
    assert restored.user_agent == "UA"


def test_session_blob_round_trip_no_expiry():
    blob = SessionBlob({"a": "1"}, None, "UA")
    text = blob.to_json()
    restored = SessionBlob.from_json(text)
    assert restored.cookies == {"a": "1"}
    assert restored.expires_at is None
    assert restored.user_agent == "UA"


def test_export_load_session():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Set-Cookie": "sid=abc123; Path=/"})

    client1 = _make_client(transport=httpx.MockTransport(handler))
    client1.request("GET", "/login")
    blob = client1.export_session(None)

    client2 = _make_client()
    client2.load_session(blob)
    assert client2.cookies == {"sid": "abc123"}


def test_load_session_sends_loaded_user_agent():
    """After load_session, the UA from the blob is sent on the wire."""
    received: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        received.append(req)
        return httpx.Response(200)

    blob = SessionBlob({"sid": "abc123"}, None, "LoadedUA/9.9")
    client = _make_client(transport=httpx.MockTransport(handler))
    client.load_session(blob)
    client.request("GET", "/")
    assert received[0].headers["user-agent"] == "LoadedUA/9.9"


def test_passed_user_agent_header_overrides():
    """An explicit headers={'User-Agent': ...} overrides the default on the wire."""
    received: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        received.append(req)
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    client.request("GET", "/", headers={"User-Agent": "Custom/1"})
    assert received[0].headers["user-agent"] == "Custom/1"


def test_redact_cookie_value_len_ge_4():
    """Cookie values of length >= 4 are masked by redact()."""
    client = _make_client()
    client.set_cookies({"sid": "abcdef"})
    assert "REDACTED" in client.redact("x abcdef y")
    assert "abcdef" not in client.redact("x abcdef y")


def test_redact_removes_bare_and_query_passkey():
    """redact() masks a bare passkey, not only the ?passkey= URL query form."""
    client = _make_client()

    bare = client.redact("proxy error: passkey=SEKRET99")
    assert "SEKRET99" not in bare
    assert "passkey=REDACTED" in bare

    query = client.redact("https://tracker.test/api?passkey=SEKRET98")
    assert "SEKRET98" not in query
    assert "passkey=REDACTED" in query


def test_redact_cookie_value_len_lt_4_unchanged():
    """Cookie values shorter than 4 characters are not masked."""
    client = _make_client()
    client.set_cookies({"sid": "abc"})
    assert "abc" in client.redact("x abc y")


def test_add_secret_empty_and_none_add_nothing():
    """add_secret('') and add_secret(None) add nothing to redaction."""
    client = _make_client()
    client.add_secret("")
    client.add_secret(None)
    assert client.redact("x") == "x"


def test_malformed_url_brackets_raises_bad_response():
    """A URL urljoin cannot parse raises CardigannError with BAD_RESPONSE."""
    client = _make_client(
        secrets=["hunter2"],
        transport=httpx.MockTransport(lambda req: httpx.Response(200)),
    )
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", 'http://[::1/x?p=hunter2')
    exc = exc_info.value
    assert exc.kind == ErrorKind.BAD_RESPONSE
    assert isinstance(exc.detail, str) and exc.detail
    assert "hunter2" not in exc.detail


def test_malformed_url_bad_port_raises_bad_response():
    """An invalid port makes build_request raise httpx.InvalidURL -> BAD_RESPONSE."""
    client = _make_client(transport=httpx.MockTransport(lambda req: httpx.Response(200)))
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "https://tracker.test:abc/x")
    exc = exc_info.value
    assert exc.kind == ErrorKind.BAD_RESPONSE
    assert isinstance(exc.detail, str) and exc.detail


def test_too_many_redirects_raises_bad_response():
    """A handler that always answers 302 to itself raises CardigannError with BAD_RESPONSE."""
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": str(req.url)})

    client = _make_client(transport=httpx.MockTransport(handler))
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "/", follow_redirects=True)
    assert exc_info.value.kind == ErrorKind.BAD_RESPONSE


def test_too_many_redirects_detail_redacts_secrets():
    """The TooManyRedirects detail must not leak secrets from the loop URL."""
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": str(req.url)})

    client = _make_client(
        secrets=["hunter2"], transport=httpx.MockTransport(handler)
    )
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "/login?password=hunter2", follow_redirects=True)
    exc = exc_info.value
    assert exc.kind == ErrorKind.BAD_RESPONSE
    assert "hunter2" not in (exc.detail or "")


def test_gzip_header_with_non_gzip_body_raises_bad_response():
    """A DecodingError (RequestError, not TransportError) maps to BAD_RESPONSE."""
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            content=b"this is not gzip data",
        )

    client = _make_client(transport=httpx.MockTransport(handler))
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "/")
    assert exc_info.value.kind == ErrorKind.BAD_RESPONSE


def test_gzip_header_with_non_gzip_body_on_redirect_hop():
    """A bad gzip body on a 302 hop also raises BAD_RESPONSE, not a raw error."""
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/login":
            return httpx.Response(
                302,
                headers={"Content-Encoding": "gzip", "Location": "/home"},
                content=b"this is not gzip data",
            )
        return httpx.Response(200)

    client = _make_client(transport=httpx.MockTransport(handler))
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "/login", follow_redirects=True)
    assert exc_info.value.kind == ErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# 8. TransportError → CardigannError with redaction
# ---------------------------------------------------------------------------


def test_value_error_from_transport_propagates():
    """A ValueError raised inside the transport is a bug, not a CardigannError."""

    def handler(_req: httpx.Request) -> httpx.Response:
        raise ValueError("handler bug")

    client = _make_client(transport=httpx.MockTransport(handler))
    with pytest.raises(ValueError, match="handler bug") as exc_info:
        client.request("GET", "/")
    assert not isinstance(exc_info.value, CardigannError)


def test_transport_error_redacts_secrets():
    def handler(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom password=hunter2")

    client = _make_client(secrets=["hunter2"], transport=httpx.MockTransport(handler))
    with pytest.raises(CardigannError) as exc_info:
        client.request("GET", "/")
    err = exc_info.value
    assert err.kind == ErrorKind.UNREACHABLE
    assert "hunter2" not in (err.detail or "")


# ---------------------------------------------------------------------------
# 9. caplog DEBUG test — no secrets in captured logs
# ---------------------------------------------------------------------------


def test_no_secrets_in_debug_logs(caplog: pytest.LogCaptureFixture):
    """A GET with query-string secrets must not leak them in any captured log."""
    caplog.set_level(logging.DEBUG)

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200)

    client = _make_client(
        secrets=["hunter2"],
        transport=httpx.MockTransport(handler),
    )
    client.request(
        "GET",
        "/login.php?username=bob&password=hunter2&passkey=abcdef",
    )

    for record in caplog.records:
        msg = record.getMessage()
        assert "hunter2" not in msg, f"Found 'hunter2' in log: {msg}"
        assert "abcdef" not in msg, f"Found 'abcdef' in log: {msg}"
