"""Tests for task 120b: bounded streaming body read in CardigannClient."""

import gzip

import httpx
import pytest

from all_togetharr.indexers.cardigann.client import (
    MAX_BODY_BYTES,
    CardigannClient,
    CardigannError,
    ErrorKind,
)

SITE = "https://tracker.test/"


class TrackedStream(httpx.SyncByteStream):
    """Stream that records whether the response was closed."""

    def __init__(self, chunks):  # chunks: an iterable that may raise
        self._chunks = chunks
        self.closed = False

    def __iter__(self):
        yield from self._chunks

    def close(self):
        self.closed = True


def _client(handler, **kwargs):
    return CardigannClient(SITE, transport=httpx.MockTransport(handler), **kwargs)


def test_max_body_bytes_constant():
    assert MAX_BODY_BYTES == 5 * 1024 * 1024


def test_body_at_limit_returned_in_full():
    body = b"x" * MAX_BODY_BYTES
    c = _client(lambda req: httpx.Response(200, content=body))
    resp = c.request("GET", "a")
    assert len(resp.content) == MAX_BODY_BYTES


def test_body_over_limit_raises_and_closes():
    body = b"x" * (MAX_BODY_BYTES + 1)
    stream = TrackedStream([body])
    c = _client(lambda req: httpx.Response(200, stream=stream))
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == f"response larger than {MAX_BODY_BYTES} bytes"
    assert stream.closed is True


def test_reading_stops_early():
    pulled = 0

    def gen():
        nonlocal pulled
        for _ in range(100):
            pulled += 1
            yield b"x" * 4

    c = _client(lambda req: httpx.Response(200, content=gen()), max_body_bytes=10)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert pulled <= 4


def test_encoding_definition_wins_over_header():
    content = "привет".encode("cp1251")

    def handler(req):
        return httpx.Response(200, content=content, headers={"content-type": "text/html"})

    c = _client(handler, encoding="windows-1251")
    assert c.request("GET", "a").text == "привет"

    def handler_utf8_header(req):
        return httpx.Response(
            200,
            content=content,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    c = _client(handler_utf8_header, encoding="windows-1251")
    assert c.request("GET", "a").text == "привет"


def test_encoding_default_utf8():
    def handler(req):
        return httpx.Response(
            200,
            content="привет".encode(),
            headers={"content-type": "text/html"},
        )

    c = _client(handler)
    assert c.request("GET", "a").text == "привет"


def test_json_still_works():
    c = _client(lambda req: httpx.Response(200, content=b'{"a": 1}'))
    assert c.request("GET", "a").json() == {"a": 1}


def test_read_timeout_mid_body_is_unreachable_and_closes():
    def gen():
        yield b"abc"
        raise httpx.ReadTimeout("slow")

    stream = TrackedStream(gen())
    c = _client(lambda req: httpx.Response(200, stream=stream))
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.UNREACHABLE
    assert stream.closed is True


def test_gzip_inflating_past_cap_trips():
    content = gzip.compress(b"x" * 100_000)
    assert len(content) < 1000

    def handler(req):
        return httpx.Response(200, content=content, headers={"content-encoding": "gzip"})

    c = _client(handler, max_body_bytes=1000)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE


def test_broken_gzip_is_bad_response():
    def handler(req):
        return httpx.Response(
            200, content=b"not gzip", headers={"content-encoding": "gzip"}
        )

    c = _client(handler)
    with pytest.raises(CardigannError) as excinfo:
        c.request("GET", "a")
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE


def test_redirect_followed_with_stream():
    def handler(req):
        if req.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        return httpx.Response(200, text="done")

    c = _client(handler)
    assert c.request("GET", "a").text == "done"
