"""Tests for backend/src/all_togetharr/indexers/cardigann/indexer.py (task 123k)."""

from datetime import UTC, date, datetime, timedelta
from urllib.parse import parse_qsl

import httpx

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient, SessionBlob
from all_togetharr.indexers.cardigann.indexer import CardigannIndexer, _form_data
from all_togetharr.indexers.cardigann.pacing import IndexerPacer

TODAY = date(2026, 12, 3)

LOGIN_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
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
    download:
      selector: a
      attribute: href
"""

LOGGED_IN_HTML = """\
<html><body>
<a class="logout" href="/logout">logout</a>
<table>
<tr class="row"><td><a href="/torrent/1/">Title One</a></td></tr>
<tr class="row"><td><a href="/torrent/2/">Title Two</a></td></tr>
</table>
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


def login_site_handler(request):
    path = request.url.path
    if path == "/login.php":
        return httpx.Response(200, headers={"set-cookie": "sid=1"})
    if path in ("/index.php", "/browse.php"):
        if "sid=1" in (request.headers.get("cookie") or ""):
            return httpx.Response(200, text=LOGGED_IN_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, text=LOGGED_OUT_HTML, headers={"content-type": "text/html"})
    return httpx.Response(404)


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# ---------------------------------------------------------------------------
# 1. _form_data keeps repeated keys
# ---------------------------------------------------------------------------

POST_SEARCH_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
search:
  inputs: {"$raw": "cat[]=1&cat[]=2"}
  paths: [{path: "s.php", method: post}]
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def test_form_data_keeps_repeated_keys():
    assert _form_data([("a", "1"), ("c", "x"), ("a", "2"), ("a", "3")]) == {
        "a": ["1", "2", "3"],
        "c": "x",
    }


def test_post_search_sends_repeated_keys():
    definition = load_definition_text(POST_SEARCH_DEFINITION, source="t.yml")

    def handler(request):
        return httpx.Response(200, text="<html><body></body></html>",
                              headers={"content-type": "text/html"})

    client, calls = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, {}, client, today=TODAY)
    adapter.rss([2000])
    assert len(calls) == 1
    body = parse_qsl(calls[0].content.decode())
    assert ("cat[]", "1") in body
    assert ("cat[]", "2") in body


# ---------------------------------------------------------------------------
# 2. Session expiry
# ---------------------------------------------------------------------------

def test_session_expiry_after_login():
    definition = load_definition_text(LOGIN_DEFINITION, source="t.yml")
    values = {"username": "bob", "password": "hunter2"}
    client, _ = make_client(login_site_handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, values, client, today=TODAY)
    adapter.search_tv(adapter.caps(), query="The Wire", categories=[2000])
    expires_at = adapter.export_session().expires_at
    assert expires_at is not None
    assert timedelta(days=29) < expires_at - datetime.now(UTC) <= timedelta(days=30)


def test_session_expiry_from_loaded_blob():
    definition = load_definition_text(LOGIN_DEFINITION, source="t.yml")
    client, _ = make_client(login_site_handler, "https://tracker.test/")
    blob = SessionBlob({"sid": "1"}, datetime(2027, 1, 1, tzinfo=UTC), "agent")
    adapter = CardigannIndexer(
        definition, {"username": "bob", "password": "hunter2"}, client,
        session=blob, today=TODAY,
    )
    assert adapter.export_session().expires_at == datetime(2027, 1, 1, tzinfo=UTC)


# ---------------------------------------------------------------------------
# 3. Secrets include defaults
# ---------------------------------------------------------------------------

SECRETS_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: passkey, type: text, default: "defpk"}
  - {name: cookie, type: text}
  - {name: apikey, type: text}
  - {name: rsskey, type: text}
  - {name: pw, type: password}
search:
  paths: [{path: browse.php}]
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def test_secrets_include_defaults():
    definition = load_definition_text(SECRETS_DEFINITION, source="t.yml")

    def handler(request):
        return httpx.Response(200, text="<html><body></body></html>",
                              headers={"content-type": "text/html"})

    client, _ = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(
        definition,
        {"cookie": "ck1", "apikey": "ak1", "rsskey": "rk1", "pw": "pw1"},
        client,
        today=TODAY,
    )
    assert sorted(adapter.secrets) == ["ak1", "ck1", "defpk", "pw1", "rk1"]


# ---------------------------------------------------------------------------
# 4. Encoding reaches the parser
# ---------------------------------------------------------------------------

ENCODING_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
encoding: windows-1251
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
search:
  paths: [{path: browse.php}]
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def test_encoding_reaches_parser(monkeypatch):
    definition = load_definition_text(ENCODING_DEFINITION, source="t.yml")
    recorded = []

    def recorder(body, search_block, variables, *, language=None, encoding="UTF-8", source=None):
        recorded.append({"encoding": encoding, "language": language})
        return []

    monkeypatch.setattr("all_togetharr.indexers.cardigann.indexer.parse_rows", recorder)

    def handler(request):
        return httpx.Response(200, text="<html><body></body></html>",
                              headers={"content-type": "text/html"})

    client, _ = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, {}, client, today=TODAY)
    adapter.rss([2000])
    assert recorded
    assert recorded[0]["encoding"] == "windows-1251"


# ---------------------------------------------------------------------------
# 5. Pacer around login
# ---------------------------------------------------------------------------

def test_pacer_around_login():
    definition = load_definition_text(LOGIN_DEFINITION, source="t.yml")
    values = {"username": "bob", "password": "hunter2"}
    clock = FakeClock()
    pacer = IndexerPacer(2.0, clock=clock)
    seen = []

    def handler(request):
        path = request.url.path
        if path == "/login.php":
            seen.append(("login", clock.now))
            return httpx.Response(200, headers={"set-cookie": "sid=1"})
        if path == "/browse.php":
            seen.append(("search", clock.now))
            return httpx.Response(200, text=LOGGED_IN_HTML,
                                  headers={"content-type": "text/html"})
        if path == "/index.php":
            return httpx.Response(200, text=LOGGED_IN_HTML,
                                  headers={"content-type": "text/html"})
        return httpx.Response(404)

    client, _ = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, values, client, pacer=pacer, today=TODAY)
    caps = adapter.caps()
    adapter.search_tv(caps, query="The Wire", categories=[2000])
    login_now = next(t for kind, t in seen if kind == "login")
    search_now = next(t for kind, t in seen if kind == "search")
    assert login_now == 1000.0
    assert search_now == login_now
    assert clock.sleeps == []
    adapter.search_tv(caps, query="The Wire", categories=[2000])
    assert clock.sleeps == [2.0]


# ---------------------------------------------------------------------------
# 6. Search headers are rendered and sent
# ---------------------------------------------------------------------------

HEADERS_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: apikey, type: text}
search:
  headers: {"X-Key": "{{ .Config.apikey }}"}
  paths: [{path: browse.php}]
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def test_search_headers_rendered_and_sent():
    definition = load_definition_text(HEADERS_DEFINITION, source="t.yml")

    def handler(request):
        return httpx.Response(200, text="<html><body></body></html>",
                              headers={"content-type": "text/html"})

    client, calls = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, {"apikey": "k9"}, client, today=TODAY)
    adapter.rss([2000])
    assert calls[0].headers["x-key"] == "k9"


# ---------------------------------------------------------------------------
# 7. Int path categories
# ---------------------------------------------------------------------------

INT_CATEGORIES_DEFINITION = """\
id: t
name: T
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {id: 1, cat: Movies}
    - {id: 2, cat: TV}
  modes:
    search: [q]
search:
  paths:
    - {path: a.php, categories: [1]}
    - {path: b.php, categories: [2]}
  rows:
    selector: tr.row
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""


def test_int_path_categories():
    definition = load_definition_text(INT_CATEGORIES_DEFINITION, source="t.yml")

    def handler(request):
        return httpx.Response(200, text="<html><body></body></html>",
                              headers={"content-type": "text/html"})

    client, calls = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, {}, client, today=TODAY)
    adapter.rss([2000])
    assert [c.url.path for c in calls] == ["/a.php"]

    client, calls = make_client(handler, "https://tracker.test/")
    adapter = CardigannIndexer(definition, {}, client, today=TODAY)
    adapter.rss([5000])
    assert [c.url.path for c in calls] == ["/b.php"]
