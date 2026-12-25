"""Tests for backend/src/all_togetharr/indexers/cardigann/session.py (task 118d)."""

import logging
from datetime import UTC, datetime

import httpx
import pytest

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient, ErrorKind
from all_togetharr.indexers.cardigann.session import LoginError, fetch, login, login_needed

SITE = "https://tracker.test/"
NOW = datetime(2026, 3, 1, 12, 0, 0, tzinfo=UTC)

SKELETON = """\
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
__LOGIN__
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
"""

SKELETON_FOLLOW = SKELETON.replace("id: t\n", "id: t\nfollowredirect: true\n", 1)

SKELETON_NO_LOGIN = SKELETON.replace("login:\n__LOGIN__\n", "", 1)

POST_LOGIN = """\
  path: takelogin.php
  method: post
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
    remember: on
"""


def make_def(login_block: str = POST_LOGIN, *, skeleton: str = SKELETON):
    return load_definition_text(skeleton.replace("__LOGIN__", login_block), source="t.yml")


def make_client(handler, site: str = SITE) -> tuple[CardigannClient, list[httpx.Request]]:
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request, len(calls))

    return CardigannClient(site, transport=httpx.MockTransport(wrapped), secrets=[]), calls


CONFIG = {"username": "bob", "password": "hunter2"}

LOGIN = """\
  path: takelogin.php
  method: post
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
  test:
    path: index.php
    selector: a[href="logout.php"]
"""

NO_TEST_LOGIN = """\
  path: takelogin.php
  method: post
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
"""

LOGGED_IN = '<html><a href="logout.php">out</a></html>'
LOGGED_OUT = '<html><form id="login"></form></html>'

COOKIE_LOGIN = """\
  method: cookie
  inputs:
    cookie: "{{ .Config.cookie }}"
  test:
    path: index.php
    selector: a[href="logout.php"]
"""


# ---------------------------------------------------------------------------
# 1. login_needed
# ---------------------------------------------------------------------------


def test_login_needed_logged_in():
    response = httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
    assert login_needed(response, make_def(LOGIN)) is False


def test_login_needed_logged_out():
    response = httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})
    assert login_needed(response, make_def(LOGIN)) is True


def test_login_needed_redirect():
    # A logged-in body and a redirect status: only rule 2 (is_redirect) makes
    # this True, since the selector would match the logout link.
    response = httpx.Response(
        302, headers={"location": "/login.php", "content-type": "text/html"}, text=LOGGED_IN
    )
    assert login_needed(response, make_def(LOGIN)) is True


def test_login_needed_error_status():
    # A logged-in body and a 500: only rule 3 (status >= 400) makes this True.
    response = httpx.Response(500, headers={"content-type": "text/html"}, text=LOGGED_IN)
    assert login_needed(response, make_def(LOGIN)) is True


def test_login_needed_non_html_response_skips_selector():
    response = httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "application/json"})
    assert login_needed(response, make_def(LOGIN)) is False


def test_login_needed_no_login_block():
    # Rule 1: a definition without a login: block never needs a re-login,
    # whatever the response says.
    definition = load_definition_text(SKELETON_NO_LOGIN, source="t.yml")
    assert definition.login is None
    assert login_needed(httpx.Response(500), definition) is False


def test_login_needed_no_test_block():
    response = httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})
    assert login_needed(response, make_def(NO_TEST_LOGIN)) is False


def test_login_needed_no_content_type_defaults_to_html():
    # No content-type header at all: the selector rule still applies
    # (text/html default), and a body without the test link means logged out.
    # (Built from bytes: httpx.Response(..., text=...) would auto-set
    # "text/plain", defeating the point.)
    response = httpx.Response(200, content=LOGGED_OUT.encode())
    assert "content-type" not in response.headers
    assert login_needed(response, make_def(LOGIN)) is True


# ---------------------------------------------------------------------------
# 2. login() with a test block
# ---------------------------------------------------------------------------


def test_login_test_block_passes():
    def handler(request, n):
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    login(client, make_def(LOGIN), CONFIG, now=NOW)

    assert len(calls) == 2
    assert calls[1].url.path == "/index.php"


def test_login_test_block_fails():
    def handler(request, n):
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        login(client, make_def(LOGIN), CONFIG, now=NOW)
    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert excinfo.value.detail == "login test failed"


# ---------------------------------------------------------------------------
# 2b. login() with the cookie method and a test block
# ---------------------------------------------------------------------------


def test_login_cookie_method_test_block_passes():
    def handler(request, n):
        assert request.method == "GET"
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    login(client, make_def(COOKIE_LOGIN), {"cookie": "a=1"}, now=NOW)

    assert [c.url.path for c in calls] == ["/index.php"]


def test_login_cookie_method_test_block_fails():
    def handler(request, n):
        return httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        login(client, make_def(COOKIE_LOGIN), {"cookie": "a=1"}, now=NOW)
    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert excinfo.value.detail == "login test failed"


# ---------------------------------------------------------------------------
# 3. fetch with an expired session
# ---------------------------------------------------------------------------


def test_fetch_relogs_and_retries():
    browse_count = 0

    def handler(request, n):
        nonlocal browse_count
        if request.url.path == "/browse.php":
            browse_count += 1
            if browse_count == 1:
                return httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})
            return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    resp = fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    assert resp.text == LOGGED_IN
    assert [c.url.path for c in calls] == [
        "/browse.php", "/takelogin.php", "/index.php", "/browse.php",
    ]


# ---------------------------------------------------------------------------
# 4. fetch with persistent 401
# ---------------------------------------------------------------------------


def test_fetch_persistent_401_raises():
    def handler(request, n):
        if request.url.path == "/browse.php":
            return httpx.Response(401)
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    browse = [c.url.path for c in calls if c.url.path == "/browse.php"]
    assert browse == ["/browse.php", "/browse.php"]


def test_fetch_relogin_error_propagates():
    # The re-login itself fails (401 on the POST): that error propagates and
    # the original URL is not retried a second time.
    def handler(request, n):
        return httpx.Response(401)

    client, calls = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert [c.url.path for c in calls if c.url.path == "/browse.php"] == ["/browse.php"]


def test_fetch_retries_with_same_post_body():
    bodies: list[str] = []

    def handler(request, n):
        if request.url.path == "/browse.php":
            bodies.append(request.read().decode())
            if len(bodies) == 1:
                return httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})
            return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    resp = fetch(client, make_def(LOGIN), CONFIG, "POST", "browse.php", data={"q": "x"})

    assert resp.text == LOGGED_IN
    assert bodies == ["q=x", "q=x"]


def test_fetch_without_followredirect_leaves_redirect_unfollowed():
    # fetch() must pass follow_redirects=bool(definition.follow_redirect):
    # with no followredirect key the 302 to /login.php is NOT followed, so
    # login_needed sees the redirect, re-login happens, the retry redirects
    # again, and LoginError UNAUTHORIZED is raised — with no request to
    # /login.php ever made.
    def handler(request, n):
        if request.url.path == "/browse.php":
            return httpx.Response(302, headers={"location": "/login.php"})
        if request.method == "POST":
            return httpx.Response(200)
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert "/login.php" not in [c.url.path for c in calls]


def test_fetch_follows_redirects_when_definition_allows():
    def handler(request, n):
        if request.url.path == "/browse.php":
            return httpx.Response(302, headers={"location": "/browse2.php"})
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    definition = make_def(LOGIN, skeleton=SKELETON_FOLLOW)
    resp = fetch(client, definition, CONFIG, "GET", "browse.php")

    assert resp.status_code == 200
    assert resp.text == LOGGED_IN
    assert [c.url.path for c in calls] == ["/browse.php", "/browse2.php"]


# ---------------------------------------------------------------------------
# 5. fetch with a valid session
# ---------------------------------------------------------------------------


def test_fetch_valid_session_single_request():
    def handler(request, n):
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, calls = make_client(handler)
    resp = fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    assert resp.text == LOGGED_IN
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# 6. no secrets in logs
# ---------------------------------------------------------------------------


def test_no_secrets_in_logs(caplog):
    caplog.set_level(logging.DEBUG)
    browse_count = 0

    def handler(request, n):
        nonlocal browse_count
        if request.url.path == "/browse.php":
            browse_count += 1
            if browse_count == 1:
                return httpx.Response(200, text=LOGGED_OUT, headers={"content-type": "text/html"})
            return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
        if request.method == "POST":
            return httpx.Response(200, headers={"set-cookie": "sid=s3cr3tcookie"})
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    fetch(client, make_def(LOGIN), CONFIG, "GET", "browse.php")

    for record in caplog.records:
        assert "hunter2" not in record.getMessage()
        assert "s3cr3tcookie" not in record.getMessage()
