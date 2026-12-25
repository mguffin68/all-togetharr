"""Task 125d: Cardigann download request generation."""

from __future__ import annotations

import copy
import logging

import httpx
import pytest
import yaml

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.download import (
    TRACKERS,
    infohash_magnet,
    resolve_download,
    to_fetched,
    uri_variables,
)

LINK = "https://t.test/details.php?id=7"
TORRENT = b"d8:announce3:urle"
POST_TORRENT = b"dpost-torrent"
HASH = "ABCDEF0123456789ABCDEF0123456789ABCDEF01"
VARIABLES = {"Config": {"k": "secret-k"}}
SITE_LINK = "https://t.test/"

BASE = {
    "id": "t",
    "name": "T",
    "links": ["https://t.test/"],
    "caps": {
        "categorymappings": [{"id": 1, "cat": "Movies"}],
        "modes": {"search": ["q"]},
    },
    "search": {
        "paths": [{"path": "b.php"}],
        "rows": {"selector": "tr"},
        "fields": {"title": {"selector": "a"}},
    },
}


def definition(*, download=None, search_headers=None):
    data = copy.deepcopy(BASE)
    if search_headers is not None:
        data["search"]["headers"] = search_headers
    if download is not None:
        data["download"] = download
    return load_definition_text(yaml.safe_dump(data), source="t.yml")


def response(status=200, content=b"", headers=None, *, method="GET", url=LINK):
    return httpx.Response(
        status,
        content=content,
        headers=headers,
        request=httpx.Request(method, url),
    )


class FakeRequest:
    """Records calls and pops canned responses in order."""

    def __init__(self, answers):
        self.answers = {(m, u): list(v) for (m, u), v in answers.items()}
        self.calls: list[tuple[str, str, object, object]] = []

    def __call__(self, method, url, *, data=None, headers=None):
        self.calls.append((method, url, data, headers))
        queue = self.answers.get((method, url))
        assert queue, f"unexpected request {method} {url}"
        return queue.pop(0)

    @property
    def targets(self):
        return [(method, url) for method, url, _data, _headers in self.calls]


def test_uri_variables():
    v = uri_variables("https://t.test/dl.php?id=7&id=8&k=x")

    assert v["Query"] == {"id": "7", "k": "x"}
    assert v["Host"] == "t.test"
    assert v["Port"] == "443"
    assert v["AbsolutePath"] == "/dl.php"
    assert v["PathAndQuery"] == "/dl.php?id=7&id=8&k=x"
    assert v["Scheme"] == "https"


def test_infohash_magnet():
    magnet = infohash_magnet(HASH, "My Show S01")

    assert magnet is not None
    assert magnet.startswith(
        "magnet:?xt=urn:btih:abcdef0123456789abcdef0123456789abcdef01"
        "&dn=My%20Show%20S01&tr="
    )
    assert magnet.count("&tr=") == 20
    assert len(TRACKERS) == 20
    assert infohash_magnet("xyz", "t") is None
    assert infohash_magnet(HASH, None) is None
    assert infohash_magnet("", "t") is None
    assert infohash_magnet("A" * 39, "t") is None
    assert infohash_magnet("A" * 41, "t") is None


def test_no_download_block_fetches_link():
    request = FakeRequest({("GET", LINK): [response(200, TORRENT)]})

    fetched = resolve_download(definition(), LINK, VARIABLES, request, site_link=SITE_LINK)

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("GET", LINK)]


def test_infohash_selectors_build_magnet():
    html = (
        f'<html><body><span id="h">{HASH}</span>'
        '<span id="t">My Show</span></body></html>'
    )
    request = FakeRequest({("GET", LINK): [response(200, html.encode())]})
    dl = {"infohash": {"hash": {"selector": "#h"}, "title": {"selector": "#t"}}}

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.magnet is not None
    assert fetched.magnet.startswith("magnet:?xt=urn:btih:abcdef")
    assert request.targets == [("GET", LINK)]


def test_infohash_miss_falls_back_to_link(caplog):
    caplog.set_level(logging.DEBUG)
    request = FakeRequest(
        {
            ("GET", LINK): [
                response(200, b"<html><body>nothing here</body></html>"),
                response(200, TORRENT),
            ]
        }
    )
    dl = {"infohash": {"hash": {"selector": "#h"}, "title": {"selector": "#t"}}}

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("GET", LINK), ("GET", LINK)]
    messages = [record.getMessage() for record in caplog.records]
    assert all("details.php" not in message for message in messages)


def test_infohash_miss_does_not_use_selectors():
    """An infohash block with selectors present falls back to the plain link."""
    html = b'<a class="dl" href="/files/1.torrent">'
    request = FakeRequest(
        {
            ("GET", LINK): [response(200, html), response(200, TORRENT)],
            ("GET", "https://t.test/files/1.torrent"): [response(200, TORRENT)],
        }
    )
    dl = {
        "infohash": {"hash": {"selector": "#h"}, "title": {"selector": "#t"}},
        "selectors": [{"selector": "a.dl", "attribute": "href"}],
    }

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("GET", LINK), ("GET", LINK)]
    assert ("GET", "https://t.test/files/1.torrent") not in request.targets


def test_infohash_bad_selector_falls_back_to_link():
    """Prowlarr parity: an uncompilable hash selector is a miss, not an error."""
    request = FakeRequest(
        {
            ("GET", LINK): [
                response(200, b"<html><body>x</body></html>"),
                response(200, TORRENT),
            ]
        }
    )
    dl = {"infohash": {"hash": {"selector": "[[["}, "title": {"selector": "#t"}}}

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("GET", LINK), ("GET", LINK)]


class RaisingRequest:
    """Raises the same error on every request."""

    def __init__(self, error):
        self.error = error
        self.targets = []

    def __call__(self, method, url, *, data=None, headers=None):
        self.targets.append((method, url))
        raise self.error


def test_non_bad_response_errors_propagate():
    request = RaisingRequest(CardigannError(ErrorKind.UNAUTHORIZED, "login"))
    dl = {"selectors": [{"selector": "a.dl", "attribute": "href"}]}

    with pytest.raises(CardigannError) as excinfo:
        resolve_download(
            definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
        )

    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert excinfo.value.detail == "login"
    assert request.targets == [("GET", LINK)]


def test_selectors_skip_miss_and_reuse_tested_download():
    html = b'<a class="dl" href="/files/1.torrent">'
    target = "https://t.test/files/1.torrent"
    request = FakeRequest(
        {
            ("GET", LINK): [response(200, html), response(200, html)],
            ("GET", target): [response(200, TORRENT, url=target)],
        }
    )
    dl = {
        "selectors": [
            {"selector": "a.missing", "attribute": "href"},
            {"selector": "a.dl", "attribute": "href"},
        ]
    }

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("GET", LINK), ("GET", LINK), ("GET", target)]


def test_test_link_rejects_non_torrent_and_tries_next_selector():
    html = b'<a class="dl" href="/files/bad">'
    html2 = b'<a class="dl" href="/files/good">'
    good = "https://t.test/files/good"
    request = FakeRequest(
        {
            ("GET", LINK): [response(200, html), response(200, html2)],
            ("GET", "https://t.test/files/bad"): [response(200, b"<html>")],
            ("GET", good): [response(200, TORRENT, url=good)],
        }
    )
    dl = {"selectors": [{"selector": "a.dl", "attribute": "href"}]}
    first_selector = {"selector": "a.dl", "attribute": "href"}

    fetched = resolve_download(
        definition(download={"selectors": [first_selector, first_selector]}),
        LINK,
        VARIABLES,
        request,
        site_link=SITE_LINK,
    )
    assert fetched.torrent_bytes == TORRENT

    # testlinktorrent: false skips the probe; the download itself raises.
    request = FakeRequest(
        {
            ("GET", LINK): [response(200, b'<a class="dl" href="/files/bad">')],
            ("GET", "https://t.test/files/bad"): [response(200, b"<html>")],
        }
    )
    data = copy.deepcopy(BASE)
    data["testlinktorrent"] = False
    data["download"] = dl
    definition_off = load_definition_text(yaml.safe_dump(data), source="t.yml")

    with pytest.raises(CardigannError) as excinfo:
        resolve_download(definition_off, LINK, VARIABLES, request, site_link=SITE_LINK)
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "not a torrent file"


def test_every_selector_misses():
    request = FakeRequest({("GET", LINK): [response(200, b"<html></html>")]})
    dl = {"selectors": [{"selector": "a.missing", "attribute": "href"}]}

    with pytest.raises(CardigannError) as excinfo:
        resolve_download(
            definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
        )

    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "download selectors didn't match"


def test_selector_magnet_needs_no_extra_request():
    request = FakeRequest(
        {("GET", LINK): [response(200, b'<a class="m" href="magnet:?xt=urn:btih:abc">')]}
    )
    dl = {"selectors": [{"selector": "a.m", "attribute": "href"}]}

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.magnet == "magnet:?xt=urn:btih:abc"
    assert request.targets == [("GET", LINK)]


def test_before_post_uses_before_response():
    html = b'<a class="dl" href="/f/7.torrent">'
    target = "https://t.test/f/7.torrent"
    request = FakeRequest(
        {
            ("POST", "https://t.test/ajax.php"): [response(200, html, method="POST")],
            ("GET", target): [response(200, TORRENT, url=target)],
        }
    )
    dl = {
        "before": {
            "path": "ajax.php",
            "method": "post",
            "inputs": {"id": "{{ .DownloadUri.Query.id }}", "action": "dl"},
        },
        "selectors": [
            {"selector": "a.dl", "attribute": "href", "usebeforeresponse": True}
        ],
    }

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == TORRENT
    assert request.targets == [("POST", "https://t.test/ajax.php"), ("GET", target)]
    method, url, data, headers = request.calls[0]
    assert data == {"id": "7", "action": "dl"}
    assert headers["Referer"] == LINK


def test_before_get_appends_query_with_separator():
    request = FakeRequest(
        {
            ("GET", "https://t.test/x.php?a=1;b=2"): [response(200, b"")],
            ("GET", LINK): [response(200, TORRENT)],
        }
    )
    dl = {
        "before": {
            "path": "x.php",
            "inputs": {"a": "1", "b": "2"},
            "queryseparator": ";",
        },
    }

    resolve_download(definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK)

    assert request.targets[0] == ("GET", "https://t.test/x.php?a=1;b=2")


def test_download_method_post_returns_posted_torrent():
    html = b'<a class="dl" href="/files/1.torrent">'
    target = "https://t.test/files/1.torrent"
    request = FakeRequest(
        {
            ("GET", LINK): [response(200, html)],
            ("GET", target): [response(200, TORRENT, url=target)],
            ("POST", target): [response(200, POST_TORRENT, method="POST", url=target)],
        }
    )
    dl = {"method": "post", "selectors": [{"selector": "a.dl", "attribute": "href"}]}

    fetched = resolve_download(
        definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK
    )

    assert fetched.torrent_bytes == POST_TORRENT
    assert request.targets == [("GET", LINK), ("GET", target), ("POST", target)]


def test_download_headers_are_rendered_on_every_request():
    request = FakeRequest({("GET", LINK): [response(200, TORRENT)]})
    dl = {"headers": {"X-K": ["{{ .Config.k }}"]}}

    resolve_download(definition(download=dl), LINK, VARIABLES, request, site_link=SITE_LINK)

    assert request.calls[0][3]["X-K"] == "secret-k"


def test_search_headers_used_when_download_headers_absent():
    request = FakeRequest({("GET", LINK): [response(200, TORRENT)]})

    resolve_download(
        definition(search_headers={"X-S": "s"}),
        LINK,
        VARIABLES,
        request,
        site_link=SITE_LINK,
    )

    assert request.calls[0][3]["X-S"] == "s"


def test_to_fetched_redirect_and_bad_body():
    for status in (301, 302, 307):
        redirect = response(status, b"", headers={"Location": "MAGNET:?xt=urn:btih:abc"})
        assert to_fetched(redirect).magnet == "MAGNET:?xt=urn:btih:abc"

    with pytest.raises(CardigannError) as excinfo:
        to_fetched(response(200, b"<html>"))
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
