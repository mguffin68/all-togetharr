"""Tests for backend/src/all_togetharr/indexers/cardigann/session.py (task 125b)."""

import httpx
import pytest

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.client import CardigannClient
from all_togetharr.indexers.cardigann.session import LoginError, fetch

SITE = "https://t.test/"

SKELETON = """\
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

SKELETON_NO_LOGIN_FOLLOW = SKELETON_FOLLOW.replace("login:\n__LOGIN__\n", "", 1)

LOGIN = """\
  path: login.php
  method: post
  inputs:
    user: u
  test:
    path: index.php
    selector: a.logout
"""

CONFIG = {"username": "bob", "password": "hunter2"}

LOGGED_IN = '<html><a class="logout">x</a></html>'

TORRENT_BODY = b"d8:announce...e"


def make_def(login_block: str = LOGIN, *, skeleton: str = SKELETON):
    return load_definition_text(skeleton.replace("__LOGIN__", login_block), source="t.yml")


def make_client(handler, site: str = SITE):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request, len(calls))

    return CardigannClient(site, transport=httpx.MockTransport(wrapped), secrets=[]), calls


def site_handler(request, n):
    path = request.url.path
    if path == "/login.php":
        return httpx.Response(200, text="<html>ok</html>")
    if path == "/index.php":
        return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
    if path == "/dl/1":
        return httpx.Response(302, headers={"location": "/files/1.torrent"})
    if path == "/files/1.torrent":
        return httpx.Response(
            200,
            content=TORRENT_BODY,
            headers={"content-type": "application/x-bittorrent"},
        )
    if path == "/dl/2":
        return httpx.Response(302, headers={"location": "magnet:?xt=urn:btih:abc"})
    if path == "/dl/3":
        return httpx.Response(302, headers={"location": "MAGNET:?xt=urn:btih:abc"})
    raise AssertionError(f"unexpected path {path}")


def test_download_redirect_followed_no_login():
    client, calls = make_client(site_handler)
    resp = fetch(client, make_def(), CONFIG, "GET", "https://t.test/dl/1", follow_redirects=True)

    assert resp.status_code == 200
    assert resp.content.startswith(b"d")
    assert [c.url.path for c in calls] == ["/dl/1", "/files/1.torrent"]


def test_default_no_follow_relogs_then_raises():
    client, calls = make_client(site_handler)
    with pytest.raises(LoginError):
        fetch(client, make_def(), CONFIG, "GET", "https://t.test/dl/1")

    assert [c.url.path for c in calls] == ["/dl/1", "/login.php", "/index.php", "/dl/1"]
    assert sum(1 for c in calls if c.url.path == "/login.php") == 1


def test_magnet_redirect_returned_no_login():
    client, calls = make_client(site_handler)
    resp = fetch(client, make_def(), CONFIG, "GET", "https://t.test/dl/2", follow_redirects=True)

    assert resp.is_redirect
    assert resp.headers["location"] == "magnet:?xt=urn:btih:abc"
    assert [c.url.path for c in calls] == ["/dl/2"]


def test_magnet_redirect_uppercase_location_returned_no_login():
    client, calls = make_client(site_handler)
    resp = fetch(client, make_def(), CONFIG, "GET", "https://t.test/dl/3", follow_redirects=True)

    assert resp.is_redirect
    assert resp.headers["location"] == "MAGNET:?xt=urn:btih:abc"
    assert [c.url.path for c in calls] == ["/dl/3"]


def test_override_wins_over_definition_follow():
    client, calls = make_client(site_handler)
    definition = load_definition_text(SKELETON_NO_LOGIN_FOLLOW, source="t.yml")

    resp = fetch(client, definition, CONFIG, "GET", "https://t.test/dl/1", follow_redirects=False)

    assert resp.is_redirect
    assert resp.headers["location"] == "/files/1.torrent"
    assert [c.url.path for c in calls] == ["/dl/1"]


def test_definition_follow_applies_without_keyword():
    client, calls = make_client(site_handler)
    definition = load_definition_text(SKELETON_NO_LOGIN_FOLLOW, source="t.yml")

    resp = fetch(client, definition, CONFIG, "GET", "https://t.test/dl/1")

    assert resp.status_code == 200
    assert resp.content.startswith(b"d")
    assert [c.url.path for c in calls] == ["/dl/1", "/files/1.torrent"]



def test_expired_session_then_magnet_redirect_returns_magnet():
    posts: list[httpx.Request] = []
    downloads: list[int] = []

    def handler(request: httpx.Request, n: int) -> httpx.Response:
        path = request.url.path
        if path == "/dl/3":
            downloads.append(n)
            if len(downloads) == 1:
                return httpx.Response(302, headers={"location": "/login.php"})
            return httpx.Response(302, headers={"location": "magnet:?xt=urn:btih:abc"})
        if path == "/login.php" and request.method == "POST":
            posts.append(request)
            return httpx.Response(200, text="<html>ok</html>")
        if path == "/login.php":
            # The followed redirect lands on the logged-out page.
            return httpx.Response(
                200, text="<html><form></form></html>", headers={"content-type": "text/html"}
            )
        if path == "/index.php":
            return httpx.Response(200, text=LOGGED_IN, headers={"content-type": "text/html"})
        raise AssertionError(f"unexpected path {path}")

    client, calls = make_client(handler)
    resp = fetch(client, make_def(), CONFIG, "GET", "https://t.test/dl/3", follow_redirects=True)

    assert resp.is_redirect
    assert resp.headers["location"] == "magnet:?xt=urn:btih:abc"
    assert [c.url.path for c in calls] == [
        "/dl/3",
        "/login.php",
        "/login.php",
        "/index.php",
        "/dl/3",
    ]
    assert len(posts) == 1
