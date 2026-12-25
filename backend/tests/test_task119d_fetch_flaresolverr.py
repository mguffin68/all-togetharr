"""Tests for backend/src/all_togetharr/indexers/cardigann/session.py (task 119d)."""

import json

import httpx
import pytest

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient, CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient
from all_togetharr.indexers.cardigann.session import fetch

SITE = "https://tracker.test/"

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

CONFIG = {"username": "bob", "password": "hunter2"}

LOGGED_IN = '<html><a href="logout.php">out</a></html>'

OK_SOLUTION = {
    "status": "ok",
    "message": "",
    "solution": {
        "url": "https://tracker.test/browse.php",
        "status": 200,
        "response": "<html>ok</html>",
        "cookies": [{"name": "cf_clearance", "value": "cf1"}],
        "userAgent": "Mozilla/5.0 FS",
    },
}


def challenge() -> httpx.Response:
    return httpx.Response(
        403,
        headers={"server": "cloudflare", "content-type": "text/html"},
        text="<html><title>Just a moment...</title></html>",
    )


def logged_in_response() -> httpx.Response:
    return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})


def make_def(login_block: str = LOGIN, *, skeleton: str = SKELETON):
    return load_definition_text(skeleton.replace("__LOGIN__", login_block), source="t.yml")


def make_client(handler, site: str = SITE):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request, len(calls))

    return CardigannClient(site, transport=httpx.MockTransport(wrapped), secrets=[]), calls


def make_fs(handler):
    fs_calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        fs_calls.append(request)
        return handler(request, len(fs_calls))

    fs = FlareSolverrClient("http://fs.test:8191", transport=httpx.MockTransport(wrapped))
    return fs, fs_calls


# 1. challenge cleared by FlareSolverr


def test_challenge_cleared_by_flaresolverr():
    def handler(request, n):
        if request.url.path != "/browse.php":
            raise AssertionError(f"unexpected path {request.url.path}")
        if "cf_clearance=cf1" in request.headers.get("cookie", ""):
            return logged_in_response()
        return challenge()

    def fs_handler(request, n):
        return httpx.Response(200, json=OK_SOLUTION)

    client, calls = make_client(handler)
    client.set_cookies({"keep_me": "abc"})
    fs, fs_calls = make_fs(fs_handler)

    resp = fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert resp.text == LOGGED_IN
    assert len(fs_calls) == 1
    body = json.loads(fs_calls[0].content)
    assert body["url"] == "https://tracker.test/browse.php"
    assert calls[1].headers.get("user-agent") == "Mozilla/5.0 FS"
    cookie_header = calls[1].headers.get("cookie", "")
    assert "keep_me=abc" in cookie_header
    assert "cf_clearance=cf1" in cookie_header
    assert client.cookies["keep_me"] == "abc"
    assert client.cookies["cf_clearance"] == "cf1"
    assert [c.url.path for c in calls] == ["/browse.php", "/browse.php"]


# 2. challenge without FlareSolverr


def test_challenge_without_flaresolverr_raises():
    def handler(request, n):
        return challenge()

    client, calls = make_client(handler)
    with pytest.raises(CardigannError) as excinfo:
        fetch(client, make_def(), CONFIG, "GET", "browse.php")

    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "blocked by a Cloudflare challenge; set up FlareSolverr"
    assert len(calls) == 1


# 3. challenge not cleared


def test_challenge_not_cleared_raises():
    def handler(request, n):
        return challenge()

    def fs_handler(request, n):
        return httpx.Response(200, json=OK_SOLUTION)

    client, _ = make_client(handler)
    fs, fs_calls = make_fs(fs_handler)
    with pytest.raises(CardigannError) as excinfo:
        fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "Cloudflare challenge not cleared by FlareSolverr"
    assert len(fs_calls) == 1


# 4. FlareSolverr unreachable


def test_flaresolverr_unreachable():
    def handler(request, n):
        return challenge()

    def fs_handler(request, n):
        raise httpx.ConnectError("refused")

    client, _ = make_client(handler)
    fs, _ = make_fs(fs_handler)
    with pytest.raises(CardigannError) as excinfo:
        fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert excinfo.value.kind == ErrorKind.UNREACHABLE
    assert excinfo.value.detail == "FlareSolverr unreachable at http://fs.test:8191"


# 5. FlareSolverr error detail redacted


def test_flaresolverr_error_detail_redacted():
    def handler(request, n):
        return challenge()

    def fs_handler(request, n):
        return httpx.Response(
            200,
            json={
                "status": "error",
                "message": "timeout on url: https://tracker.test/browse.php?passkey=hunter2",
            },
        )

    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request, len(calls))

    client = CardigannClient(
        SITE, transport=httpx.MockTransport(wrapped), secrets=["hunter2"]
    )
    fs, _ = make_fs(fs_handler)
    with pytest.raises(CardigannError) as excinfo:
        fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert "hunter2" not in excinfo.value.detail


# 6. FlareSolverr null solution


def test_flaresolverr_null_solution():
    def handler(request, n):
        return challenge()

    def fs_handler(request, n):
        return httpx.Response(200, json={"status": "ok", "solution": None})

    client, _ = make_client(handler)
    fs, _ = make_fs(fs_handler)
    with pytest.raises(CardigannError) as excinfo:
        fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "FlareSolverr: invalid solution"


# 7. POST: FlareSolverr gets the POST body, retried site POST keeps it


def test_post_challenge_solve_and_retry():
    bodies: list[str] = []

    def handler(request, n):
        if request.url.path != "/browse.php":
            raise AssertionError(f"unexpected path {request.url.path}")
        bodies.append(request.read().decode())
        if len(bodies) == 1:
            return challenge()
        return logged_in_response()

    def fs_handler(request, n):
        return httpx.Response(200, json=OK_SOLUTION)

    client, _ = make_client(handler)
    fs, fs_calls = make_fs(fs_handler)

    resp = fetch(client, make_def(), CONFIG, "POST", "browse.php", flaresolverr=fs, data={"q": "x"})

    assert resp.text == LOGGED_IN
    body = json.loads(fs_calls[0].content)
    assert body["cmd"] == "request.post"
    assert body["postData"] == "q=x"
    assert bodies == ["q=x", "q=x"]


# 8. no challenge: FlareSolverr never called


def test_no_challenge_flaresolverr_not_called():
    def handler(request, n):
        return logged_in_response()

    def fs_handler(request, n):
        raise AssertionError("FlareSolverr must not be called")

    client, _ = make_client(handler)
    fs, fs_calls = make_fs(fs_handler)

    resp = fetch(client, make_def(), CONFIG, "GET", "browse.php", flaresolverr=fs)

    assert resp.text == LOGGED_IN
    assert fs_calls == []
