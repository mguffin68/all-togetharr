"""Tests for task 120c: manual redirect following in CardigannClient."""

import httpx
import pytest

from all_togetharr.indexers.cardigann.client import (
    MAX_REDIRECTS,
    CardigannClient,
    CardigannError,
    ErrorKind,
)

SITE = "https://tracker.test/"

_recorded: list[httpx.Request] = []


class TrackedStream(httpx.SyncByteStream):
    """Stream that records whether the response was closed."""

    def __init__(self, chunks):
        self._chunks = chunks
        self.closed = False

    def __iter__(self):
        yield from self._chunks

    def close(self):
        self.closed = True


def _client(handler, **kwargs):
    def recording_handler(req):
        _recorded.append(req)
        return handler(req)

    return CardigannClient(SITE, transport=httpx.MockTransport(recording_handler), **kwargs)


@pytest.fixture(autouse=True)
def _reset_recorded():
    _recorded.clear()
    yield
    _recorded.clear()


def test_redirect_followed():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        return httpx.Response(200, text="done")

    c = _client(handler)
    resp = c.request("GET", "a")
    assert resp.text == "done"
    assert [r.url.path for r in _recorded] == ["/a", "/b"]


def test_redirect_chain_at_limit_succeeds():
    def handler(req):
        path = req.url.path
        if path == f"/r{MAX_REDIRECTS}":
            return httpx.Response(200, text="end")
        return httpx.Response(302, headers={"location": f"/r{int(path[2:]) + 1}"})

    c = _client(handler)
    resp = c.request("GET", "r0")
    assert resp.text == "end"
    assert [r.url.path for r in _recorded] == [f"/r{i}" for i in range(MAX_REDIRECTS + 1)]


def test_redirect_chain_over_limit_raises():
    def handler(req):
        path = req.url.path
        if path == f"/r{MAX_REDIRECTS + 1}":
            return httpx.Response(200, text="end")
        return httpx.Response(302, headers={"location": f"/r{int(path[2:]) + 1}"})

    c = _client(handler)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "r0")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == f"more than {MAX_REDIRECTS} redirects"


def test_magnet_location_returned_as_is():
    def handler(req):
        return httpx.Response(302, headers={"location": "magnet:?xt=urn:btih:abc"})

    c = _client(handler)
    resp = c.request("GET", "a")
    assert resp.status_code == 302
    assert resp.headers["location"] == "magnet:?xt=urn:btih:abc"
    assert resp.next_request is None
    assert len(_recorded) == 1


def test_unsupported_scheme_raises():
    def handler_file(req):
        return httpx.Response(302, headers={"location": "file:///etc/passwd"})

    c = _client(handler_file)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "redirect to unsupported scheme 'file'"

    def handler_ftp(req):
        return httpx.Response(302, headers={"location": "ftp://x.test/f"})

    c = _client(handler_ftp)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE


def test_javascript_location_raises():
    def handler(req):
        return httpx.Response(302, headers={"location": "javascript:alert(1)"})

    c = _client(handler)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE


def test_data_location_raises():
    def handler(req):
        return httpx.Response(302, headers={"location": "data:text/html,hi"})

    c = _client(handler)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE


def test_follow_redirects_false_returns_302():
    def handler(req):
        return httpx.Response(302, headers={"location": "/b"})

    c = _client(handler)
    resp = c.request("GET", "a", follow_redirects=False)
    assert resp.status_code == 302
    assert len(_recorded) == 1


def test_post_then_302_becomes_get_with_cookie():
    def handler(req):
        if req.url.path == "/login":
            return httpx.Response(302, headers={"location": "/home", "set-cookie": "sid=1; Path=/"})
        return httpx.Response(200, text="home")

    c = _client(handler)
    resp = c.request("POST", "login", data={"u": "bob"})
    assert resp.text == "home"
    assert len(_recorded) == 2
    second = _recorded[1]
    assert second.method == "GET"
    assert second.url.path == "/home"
    assert second.content == b""
    assert "sid=1" in second.headers["cookie"]
    assert second.headers["user-agent"] == c.user_agent


def test_intermediate_body_capped():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"}, content=b"x" * 3000)
        return httpx.Response(200, text="done")

    c = _client(handler, max_body_bytes=1000)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert [r.url.path for r in _recorded] == ["/a"]


def test_later_hop_body_capped():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        if req.url.path == "/b":
            return httpx.Response(302, headers={"location": "/c"}, content=b"x" * 3000)
        return httpx.Response(200, text="done")

    c = _client(handler, max_body_bytes=1000)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert [r.url.path for r in _recorded] == ["/a", "/b"]


def test_302_without_location_returned_as_is():
    def handler(req):
        return httpx.Response(302)

    c = _client(handler)
    resp = c.request("GET", "a")
    assert resp.status_code == 302
    assert len(_recorded) == 1


def test_scheme_relative_location_resolves_scheme_and_host():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "//cdn.test/x"})
        return httpx.Response(200, text="cdn")

    c = _client(handler)
    assert c.request("GET", "a").text == "cdn"
    assert [str(r.url) for r in _recorded] == ["https://tracker.test/a", "https://cdn.test/x"]


def test_cross_host_hop_does_not_carry_tracker_cookie():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(
                302,
                headers={"location": "https://cdn.test/f", "set-cookie": "sid=1; Path=/"},
            )
        return httpx.Response(200, text="cdn")

    c = _client(handler)
    assert c.request("GET", "a").text == "cdn"
    assert c.cookies == {"sid": "1"}
    assert "sid=1" not in _recorded[1].headers.get("cookie", "")


def test_cross_host_redirect_allowed():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "https://cdn.test/f"})
        return httpx.Response(200, text="cdn")

    c = _client(handler)
    assert c.request("GET", "a").text == "cdn"


def test_streamed_body_kept_and_closed():
    stream = TrackedStream([b"hel", b"lo"])

    def handler(req):
        return httpx.Response(200, stream=stream)

    c = _client(handler)
    assert c.request("GET", "a").text == "hello"
    assert stream.closed is True
