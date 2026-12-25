"""Tests for CardigannIndexer.download (task 125e)."""

from datetime import date

import httpx
import pytest

from all_togetharr.downloads.fetch import ReleaseFetchError, ReleaseFetchErrorKind
from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient, CardigannError
from all_togetharr.indexers.cardigann.indexer import CardigannIndexer, _fetch_kind
from all_togetharr.indexers.cardigann.pacing import IndexerPacer
from all_togetharr.indexers.torznab import TorznabErrorKind

TODAY = date(2026, 12, 3)
LINK = "https://t.test/download.php?id=7&passkey=PK123456"
TORRENT = b"d8:announce3:urle"

BASE_DEFINITION = """\
id: t
name: T
links: ["https://t.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
search:
  paths:
    - path: browse.php
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
"""

SELECTORS_DEFINITION = """\
id: t
name: T
links: ["https://t.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
download:
  selectors:
    - {selector: a.dl, attribute: href}
search:
  paths:
    - path: browse.php
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
"""

LOGIN_DEFINITION = """\
id: t
name: T
links: ["https://t.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: username, type: text, label: U}
  - {name: password, type: password, label: P}
login:
  method: post
  path: login.php
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
  test:
    path: index.php
    selector: "a.logout"
search:
  paths:
    - path: browse.php
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
"""

LOGGED_IN_HTML = """\
<html><body>
<a class="logout" href="/logout">logout</a>
</body></html>
"""

LOGGED_OUT_HTML = "<html><body><p>please log in</p></body></html>"


def make_client(handler, site_link):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = CardigannClient(site_link, transport=httpx.MockTransport(wrapped))
    return client, calls


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def make_indexer(definition_text, handler, values=None, *, pacer=None):
    definition = load_definition_text(definition_text, source="t.yml")
    client, calls = make_client(handler, "https://t.test/")
    indexer = CardigannIndexer(definition, values or {}, client, pacer=pacer, today=TODAY)
    return indexer, calls


def torrent_handler(request):
    return httpx.Response(
        200, content=TORRENT, headers={"content-type": "application/x-bittorrent"}
    )


def test_no_download_block_returns_torrent_bytes():
    indexer, _ = make_indexer(BASE_DEFINITION, torrent_handler)
    assert indexer.download(LINK).torrent_bytes == TORRENT


def test_magnet_redirect_returns_magnet():
    def handler(request):
        return httpx.Response(302, headers={"location": "magnet:?xt=urn:btih:abc"})

    indexer, _ = make_indexer(BASE_DEFINITION, handler)
    assert indexer.download(LINK).magnet == "magnet:?xt=urn:btih:abc"


def test_body_size_cap_and_restore():
    def handler(request):
        return httpx.Response(200, content=b"d" + b"x" * (6 * 1024 * 1024 - 1))

    indexer, _ = make_indexer(BASE_DEFINITION, handler)
    small = indexer.download(LINK)
    assert len(small.torrent_bytes) == 6 * 1024 * 1024

    def big_handler(request):
        return httpx.Response(200, content=b"d" + b"x" * (11 * 1024 * 1024 - 1))

    indexer2, _ = make_indexer(BASE_DEFINITION, big_handler)
    with pytest.raises(ReleaseFetchError) as excinfo:
        indexer2.download(LINK)
    assert excinfo.value.kind == ReleaseFetchErrorKind.TOO_LARGE

    assert indexer.client.max_body_bytes == 5 * 1024 * 1024
    assert indexer2.client.max_body_bytes == 5 * 1024 * 1024


def test_error_kinds_and_no_secret_leak():
    def handler_404(request):
        return httpx.Response(404, text="nope")

    def handler_429(request):
        return httpx.Response(429, text="slow down")

    def handler_403(request):
        return httpx.Response(403, text="forbidden")

    def handler_connect_error(request):
        raise httpx.ConnectError("boom")

    def handler_html(request):
        return httpx.Response(200, text="<html><body><p>hi</p></body></html>")

    cases = [
        (handler_404, ReleaseFetchErrorKind.BAD_RESPONSE),
        (handler_429, ReleaseFetchErrorKind.RATE_LIMITED),
        (handler_403, ReleaseFetchErrorKind.UNAUTHORIZED),
        (handler_connect_error, ReleaseFetchErrorKind.UNREACHABLE),
        (handler_html, ReleaseFetchErrorKind.BAD_RESPONSE),
    ]
    for handler, kind in cases:
        indexer, _ = make_indexer(BASE_DEFINITION, handler)
        with pytest.raises(ReleaseFetchError) as excinfo:
            indexer.download(LINK)
        assert excinfo.value.kind == kind
        assert "PK123456" not in str(excinfo.value)


def login_download_handler(request):
    path = request.url.path
    if path == "/login.php":
        return httpx.Response(200, headers={"set-cookie": "sid=1"})
    if path == "/index.php":
        if "sid=1" in (request.headers.get("cookie") or ""):
            return httpx.Response(200, text=LOGGED_IN_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, text=LOGGED_OUT_HTML, headers={"content-type": "text/html"})
    if path == "/download.php":
        return httpx.Response(
            200, content=TORRENT, headers={"content-type": "application/x-bittorrent"}
        )
    return httpx.Response(404)


def test_login_once_then_reuse_and_session_export():
    values = {"username": "bob", "password": "hunter2"}
    indexer, calls = make_indexer(LOGIN_DEFINITION, login_download_handler, values)
    first = indexer.download(LINK)
    second = indexer.download(LINK)
    assert first.torrent_bytes == TORRENT
    assert second.torrent_bytes == TORRENT
    assert len([c for c in calls if c.method == "POST"]) == 1
    blob = indexer.export_session()
    assert blob.cookies["sid"] == "1"


def test_download_goes_through_pacer_slot():
    clock = FakeClock()
    pacer = IndexerPacer(2.0, clock=clock)
    indexer, _ = make_indexer(BASE_DEFINITION, torrent_handler, pacer=pacer)
    indexer.download(LINK)
    indexer.download(LINK)
    assert clock.sleeps == [2.0]


def test_download_follows_redirect_without_followredirect():
    # The definition has no followredirect, so only download's own request can follow the 302.
    def handler(request):
        if request.url.path == "/download.php":
            return httpx.Response(302, headers={"location": "/files/7.torrent"})
        if request.url.path == "/files/7.torrent":
            return httpx.Response(
                200, content=TORRENT, headers={"content-type": "application/x-bittorrent"}
            )
        return httpx.Response(404)

    indexer, _ = make_indexer(BASE_DEFINITION, handler)
    assert indexer.definition.follow_redirect is None
    assert indexer.definition.login is None
    assert indexer.download(LINK).torrent_bytes == TORRENT


@pytest.mark.parametrize(
    ("kind", "detail", "expected"),
    [
        (TorznabErrorKind.CAPTCHA_FAILED, "x", ReleaseFetchErrorKind.UNAUTHORIZED),
        (TorznabErrorKind.UNAUTHORIZED, "HTTP 401", ReleaseFetchErrorKind.UNAUTHORIZED),
        (TorznabErrorKind.RATE_LIMITED, "HTTP 429", ReleaseFetchErrorKind.RATE_LIMITED),
        (TorznabErrorKind.UNREACHABLE, "boom", ReleaseFetchErrorKind.UNREACHABLE),
        (
            TorznabErrorKind.BAD_RESPONSE,
            "response larger than 10 bytes",
            ReleaseFetchErrorKind.TOO_LARGE,
        ),
        (TorznabErrorKind.BAD_RESPONSE, "HTTP 404", ReleaseFetchErrorKind.BAD_RESPONSE),
        (TorznabErrorKind.DEFINITION, "no match", ReleaseFetchErrorKind.BAD_RESPONSE),
    ],
)
def test_fetch_kind_maps_error_kinds(kind, detail, expected):
    assert _fetch_kind(CardigannError(kind, detail)) == expected


def test_selectors_block_fetches_target_torrent():
    def handler(request):
        path = request.url.path
        if path == "/download.php":
            return httpx.Response(
                200,
                text='<a class="dl" href="/f/7.torrent">get</a>',
                headers={"content-type": "text/html"},
            )
        if path == "/f/7.torrent":
            return httpx.Response(
                200, content=TORRENT, headers={"content-type": "application/x-bittorrent"}
            )
        return httpx.Response(404)

    indexer, _ = make_indexer(SELECTORS_DEFINITION, handler)
    assert indexer.download(LINK).torrent_bytes == TORRENT
