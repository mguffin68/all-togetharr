"""Task 91: Detect a web-page response from a Torznab indexer URL."""

from pathlib import Path

import httpx
import pytest

from all_togetharr.indexers.torznab import (
    _HTML_RESPONSE_DETAIL,
    Caps,
    TorznabClient,
    TorznabError,
    TorznabErrorKind,
)

API_KEY = "test-api-key-do-not-leak"
BASE_URL = "http://prowlarr:9696"

FIXTURES = Path(__file__).parent / "fixtures" / "torznab"


def fixture(name):
    return (FIXTURES / name).read_bytes()


def client_for(handler):
    return TorznabClient(
        BASE_URL,
        API_KEY,
        transport=httpx.MockTransport(handler),
    )


HTML_PAGE = (
    b"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"/>"
    b"<meta name=\"theme-color\" content=\"#e66001\"/></head>"
    b"<body>Prowlarr</body></html>"
)


def test_caps_rejects_html_with_text_html_content_type():
    def handler(request):
        return httpx.Response(
            200,
            content=HTML_PAGE,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    with client_for(handler) as client:
        with pytest.raises(TorznabError) as exc:
            client.caps()

    assert exc.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert exc.value.detail == _HTML_RESPONSE_DETAIL
    assert API_KEY not in exc.value.detail


def test_search_rejects_html_with_text_html_content_type():
    caps = Caps(frozenset(["q"]), [2000])

    def handler(request):
        return httpx.Response(
            200,
            content=HTML_PAGE,
            headers={"Content-Type": "text/html; charset=utf-8"},
        )

    with client_for(handler) as client:
        with pytest.raises(TorznabError) as exc:
            client.search_movie(caps, query="matrix")

    assert exc.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert exc.value.detail == _HTML_RESPONSE_DETAIL
    assert API_KEY not in exc.value.detail


def test_caps_rejects_html_served_as_xml_with_bom_and_spaces():
    body = b"\xef\xbb\xbf   " + HTML_PAGE

    def handler(request):
        return httpx.Response(200, content=body, headers={"Content-Type": "application/xml"})

    with client_for(handler) as client:
        with pytest.raises(TorznabError) as exc:
            client.caps()

    assert exc.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert exc.value.detail == _HTML_RESPONSE_DETAIL


def test_caps_rejects_uppercase_html_tag():
    body = b"<HTML><HEAD><TITLE>Prowlarr</TITLE></HEAD><BODY></BODY></HTML>"

    def handler(request):
        return httpx.Response(200, content=body, headers={"Content-Type": "application/xml"})

    with client_for(handler) as client:
        with pytest.raises(TorznabError) as exc:
            client.caps()

    assert exc.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert exc.value.detail == _HTML_RESPONSE_DETAIL


def test_caps_still_parses_valid_xml():
    def handler(request):
        return httpx.Response(200, content=fixture("caps.xml"))

    with client_for(handler) as client:
        caps = client.caps()

    assert caps.categories == [2000, 2010, 2020, 5000]


def test_search_still_parses_valid_xml():
    caps = Caps(frozenset(["q"]), [2000])

    def handler(request):
        return httpx.Response(200, content=fixture("search.xml"))

    with client_for(handler) as client:
        releases = client.search_movie(caps, query="matrix")

    assert len(releases) == 3
