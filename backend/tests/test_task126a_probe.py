"""Tests for backend/src/all_togetharr/indexers/cardigann/probe.py (task 126a)."""

import base64
from urllib.parse import parse_qs

import httpx

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient
from all_togetharr.indexers.cardigann.indexer import config_variables
from all_togetharr.indexers.cardigann.probe import CaptchaStore, probe
from all_togetharr.indexers.cardigann.session import login

SITE = "https://tracker.test/"

YAML = """\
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
  path: account/login.php
  method: form
  form: form#login
  captcha:
    type: image
    selector: img[alt="CAPTCHA"]
    input: imagestring
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
  error:
    - selector: div.error
  test:
    path: index.php
    selector: a[href="logout.php"]
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""

YAML_NO_CAPTCHA = YAML.replace("""  captcha:
    type: image
    selector: img[alt="CAPTCHA"]
    input: imagestring
""", "")

YAML_NO_LOGIN = """\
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
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""

YAML_BROKEN = YAML_NO_CAPTCHA.replace("      selector: a\n", "      selector: a:::bad\n")
YAML_BAD_MODES = YAML_NO_CAPTCHA.replace("    search: [q]", "    search: 5")
YAML_LOGIN_COOKIES = YAML_NO_CAPTCHA.replace(
    "  inputs:\n", '  cookies: ["JAVA=OK"]\n  inputs:\n'
)
YAML_PASSKEY = YAML_NO_CAPTCHA.replace(
    "  - {name: password, type: password, label: P}\n",
    "  - {name: password, type: password, label: P}\n"
    "  - {name: passkey, type: text, label: K}\n",
)
YAML_FLARESOLVRR = YAML_NO_CAPTCHA.replace(
    "settings:\n",
    "settings:\n  - {name: fs, type: info_flaresolverr}\n",
)

YAML_DOWNLOAD = YAML_NO_CAPTCHA

LANDING = (
    '<form id="login" action="takelogin.php">'
    '<input type="hidden" name="token" value="t1">'
    '<img alt="CAPTCHA" src="captcha.php"><input name="imagestring"></form>'
)

FAKE_IMAGE = b"fake-png-bytes"

ROWS = """\
<html><body>
<a href="logout.php">out</a>
<table>
<tr><td><a href="/torrent/1/?passkey=SECRETPK">Title One</a></td></tr>
<tr><td><a href="/torrent/2/?passkey=SECRETPK">Title Two</a></td></tr>
<tr><td><a href="/torrent/3/?passkey=SECRETPK">Title Three</a></td></tr>
<tr><td><a href="/torrent/4/?passkey=SECRETPK">Title Four</a></td></tr>
</table>
</body></html>
"""

VALUES = {"username": "bob", "password": "hunter2"}


def make_handler(calls, *, post_body="<html>ok</html>", browse_status=200, browse_body=ROWS):
    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(200, text=post_body, headers={"content-type": "text/html"})
        if request.url.path == "/account/login.php":
            return httpx.Response(200, text=LANDING, headers={"content-type": "text/html"})
        if request.url.path == "/index.php":
            return httpx.Response(
                200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
            )
        if request.url.path == "/browse.php":
            return httpx.Response(
                browse_status, text=browse_body, headers={"content-type": "text/html"}
            )
        return httpx.Response(404)

    return handler


def make_captcha_handler(calls):
    def handler(request):
        calls.append(request)
        if request.method == "POST":
            return httpx.Response(
                200, text="<html>ok</html>", headers={"content-type": "text/html"}
            )
        if request.url.path == "/account/login.php":
            return httpx.Response(
                200, text=LANDING,
                headers={"content-type": "text/html", "set-cookie": "sid=s1"},
            )
        if request.url.path == "/account/captcha.php":
            return httpx.Response(200, content=FAKE_IMAGE, headers={"content-type": "image/png"})
        if request.url.path == "/index.php":
            return httpx.Response(
                200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
            )
        if request.url.path == "/browse.php":
            return httpx.Response(200, text=ROWS, headers={"content-type": "text/html"})
        return httpx.Response(404)

    return handler


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def test_no_captcha_success():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_NO_CAPTCHA, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(calls)),
    )
    assert result.ok is True
    assert result.login_ok is True
    assert result.result_count == 4
    assert result.sample == ["Title One", "Title Two", "Title Three"]
    assert result.modes == ["search"]
    assert result.categories
    assert result.session is not None


def test_no_captcha_login_replaces_cookie_jar():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_LOGIN_COOKIES, source="t.yml")
    client = CardigannClient(SITE, transport=httpx.MockTransport(make_handler(calls)))
    try:
        client.set_cookies({"old": "stale"})
        login(client, definition, config_variables(definition, VALUES, SITE))
        posts = [c for c in calls if c.method == "POST"]
        assert len(posts) == 1
        assert posts[0].headers.get("cookie") == "JAVA=OK"
    finally:
        client.close()


def test_bad_caps_modes_is_definition_error():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_BAD_MODES, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(calls)),
    )
    assert result.ok is False
    assert result.login_ok is True
    assert result.error_kind == "definition"


def test_rss_relogin_error_detail_is_redacted():
    calls: list[httpx.Request] = []
    posts = 0
    base = make_handler(calls, browse_status=500)

    def handler(request):
        nonlocal posts
        if request.method == "POST":
            posts += 1
            body = (
                "<html>ok</html>" if posts == 1
                else '<div class="error">bad password hunter2</div>'
            )
            return httpx.Response(200, text=body, headers={"content-type": "text/html"})
        return base(request)

    definition = load_definition_text(YAML_NO_CAPTCHA, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(handler),
    )
    assert result.ok is False
    assert result.login_ok is True
    assert result.error_kind == "unauthorized"
    assert posts == 2
    assert "hunter2" not in (result.detail or "")
    assert "REDACTED" in (result.detail or "")


def test_non_password_secret_is_redacted_in_login_error():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_PASSKEY, source="t.yml")
    result = probe(
        definition, {**VALUES, "passkey": "SECRETPK2"}, site_link=SITE,
        captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(
            calls, post_body='<div class="error">bad passkey SECRETPK2</div>'
        )),
    )
    assert result.ok is False
    assert result.error_kind == "unauthorized"
    assert "SECRETPK2" not in (result.detail or "")
    assert "REDACTED" in (result.detail or "")


def test_clients_closed_on_success_and_failure(monkeypatch):
    closed: list[str] = []
    monkeypatch.setattr(
        "all_togetharr.indexers.cardigann.probe.CardigannClient.close",
        lambda self: closed.append("client"),
    )
    definition = load_definition_text(YAML_NO_CAPTCHA, source="t.yml")
    probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler([])),
    )
    assert closed == ["client"]
    probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(
            [], post_body='<div class="error">nope hunter2</div>'
        )),
    )
    assert closed == ["client", "client"]


def test_flaresolverr_client_closed(monkeypatch):
    closed: list[str] = []
    monkeypatch.setattr(
        "all_togetharr.indexers.cardigann.probe.CardigannClient.close",
        lambda self: closed.append("client"),
    )
    monkeypatch.setattr(
        "all_togetharr.indexers.cardigann.probe.FlareSolverrClient.close",
        lambda self: closed.append("fs"),
    )
    definition = load_definition_text(YAML_FLARESOLVRR, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler([])),
        flaresolverr_url="http://solver.test",
        flaresolverr_transport=httpx.MockTransport(lambda r: httpx.Response(500)),
    )
    assert result.ok is True
    assert closed == ["client", "fs"]


def test_wrong_password_is_unauthorized_and_redacted():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_NO_CAPTCHA, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(
            make_handler(calls, post_body='<div class="error">Invalid password hunter2</div>')
        ),
    )
    assert result.ok is False
    assert result.login_ok is False
    assert result.error_kind == "unauthorized"
    assert "hunter2" not in (result.detail or "")


def test_rate_limited():
    calls: list[httpx.Request] = []

    def handler(request):
        calls.append(request)
        if request.url.path == "/browse.php":
            return httpx.Response(429, text="slow down")
        return httpx.Response(200, text="<html>ok</html>", headers={"content-type": "text/html"})

    definition = load_definition_text(YAML_NO_LOGIN, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(handler),
    )
    assert result.ok is False
    assert result.login_ok is True
    assert result.error_kind == "rate_limited"


def test_broken_selector_is_definition():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_BROKEN, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(calls)),
    )
    assert result.ok is False
    assert result.error_kind == "definition"


def test_captcha_first_call_returns_challenge():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML, source="t.yml")
    store = CaptchaStore()
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        transport=httpx.MockTransport(make_captcha_handler(calls)),
    )
    assert result.ok is False
    assert result.login_ok is False
    assert result.error_kind == "captcha_required"
    assert result.captcha is not None
    assert result.captcha["content_type"] == "image/png"
    assert base64.b64decode(result.captcha["image_base64"]) == FAKE_IMAGE
    assert result.captcha["token"]
    assert not [c for c in calls if c.method == "POST"]


def test_captcha_second_call_finishes_login():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML, source="t.yml")
    store = CaptchaStore()
    first = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        transport=httpx.MockTransport(make_captcha_handler(calls)),
    )
    token = first.captcha["token"]

    calls2: list[httpx.Request] = []
    second = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        captcha_answer=(token, "abc"),
        transport=httpx.MockTransport(make_captcha_handler(calls2)),
    )
    assert second.ok is True
    assert second.login_ok is True
    assert second.result_count == 4

    posts = [c for c in calls2 if c.method == "POST"]
    assert len(posts) == 1
    body = parse_qs(posts[0].content.decode())
    assert body["imagestring"] == ["abc"]
    assert body["token"] == ["t1"]
    assert "sid=s1" in (posts[0].headers.get("cookie") or "")


def test_captcha_token_is_single_use():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML, source="t.yml")
    store = CaptchaStore()
    first = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        transport=httpx.MockTransport(make_captcha_handler(calls)),
    )
    token = first.captcha["token"]

    second = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        captcha_answer=(token, "abc"),
        transport=httpx.MockTransport(make_captcha_handler([])),
    )
    assert second.ok is True

    third = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        captcha_answer=(token, "abc"),
        transport=httpx.MockTransport(make_captcha_handler([])),
    )
    assert third.ok is False
    assert third.error_kind == "captcha_failed"


def test_captcha_token_older_than_ttl_is_rejected():
    clock = FakeClock()
    store = CaptchaStore(clock=clock)
    definition = load_definition_text(YAML, source="t.yml")
    first = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        transport=httpx.MockTransport(make_captcha_handler([])),
    )
    token = first.captcha["token"]
    clock.now += 301
    second = probe(
        definition, VALUES, site_link=SITE, captcha_store=store,
        captcha_answer=(token, "abc"),
        transport=httpx.MockTransport(make_captcha_handler([])),
    )
    assert second.ok is False
    assert second.error_kind == "captcha_failed"


def test_captcha_store_purges_expired_entries_on_put():
    clock = FakeClock()
    store = CaptchaStore(clock=clock, ttl=10)
    store.put({"step": 1})
    clock.now += 11
    store.put({"step": 2})
    assert len(store._entries) == 1


def test_sample_titles_are_redacted():
    rows = ROWS.replace("Title One", "Title hunter2 KEEP")
    result = probe(
        load_definition_text(YAML_DOWNLOAD, source="t.yml"), VALUES, site_link=SITE,
        captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler([], browse_body=rows)),
    )
    assert result.ok is True
    assert "REDACTED" in result.sample[0]
    assert "hunter2" not in str(result.sample)


def test_sample_holds_titles_only():
    calls: list[httpx.Request] = []
    definition = load_definition_text(YAML_DOWNLOAD, source="t.yml")
    result = probe(
        definition, VALUES, site_link=SITE, captcha_store=CaptchaStore(),
        transport=httpx.MockTransport(make_handler(calls)),
    )
    assert result.ok is True
    assert "SECRETPK" not in str(result.sample)
    assert "SECRETPK" not in str(result.detail)
