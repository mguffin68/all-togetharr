"""Tests for backend/src/all_togetharr/indexers/cardigann/session.py (task 119c)."""

import logging
from urllib.parse import parse_qs

import httpx
import pytest

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.captcha import CaptchaChallenge
from all_togetharr.indexers.cardigann.client import CardigannClient, CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.session import LoginError, login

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
"""

LANDING = (
    '<form id="login" action="takelogin.php">'
    '<input type="hidden" name="token" value="t1">'
    '<img alt="CAPTCHA" src="captcha.php"><input name="imagestring"></form>'
)

CHALLENGE = CaptchaChallenge(
    image=b"png",
    content_type="image/png",
    input_name="imagestring",
    landing_url="https://tracker.test/account/login.php",
    landing_html=LANDING,
)

CONFIG = {"username": "bob", "password": "hunter2"}


def make_client(handler):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return CardigannClient(SITE, transport=httpx.MockTransport(wrapped), secrets=[]), calls


def make_definition():
    return load_definition_text(YAML, source="t.yml")


def body_of(request: httpx.Request) -> dict[str, list[str]]:
    return parse_qs(request.content.decode())


def test_captcha_login_success():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, text="<html>ok</html>")
        return httpx.Response(
            200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
        )

    client, calls = make_client(handler)
    login(client, make_definition(), CONFIG, captcha=(CHALLENGE, "X7K2"))

    assert len(calls) == 2
    assert str(calls[0].url) == "https://tracker.test/account/takelogin.php"
    assert calls[0].method == "POST"
    assert str(calls[1].url) == "https://tracker.test/index.php"
    assert calls[1].method == "GET"
    assert body_of(calls[0]) == {
        "token": ["t1"],
        "imagestring": ["X7K2"],
        "username": ["bob"],
        "password": ["hunter2"],
    }


def test_captcha_error_block_becomes_captcha_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, text='<div class="error">Wrong code</div>')
        return httpx.Response(
            200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
        )

    client, _ = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        login(client, make_definition(), CONFIG, captcha=(CHALLENGE, "X7K2"))
    assert excinfo.value.kind == ErrorKind.CAPTCHA_FAILED
    assert excinfo.value.detail == "Error: Wrong code"


def test_captcha_login_test_failure_becomes_captcha_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, text="<html>ok</html>")
        return httpx.Response(200, text="<html>login</html>", headers={"content-type": "text/html"})

    client, _ = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        login(client, make_definition(), CONFIG, captcha=(CHALLENGE, "X7K2"))
    assert excinfo.value.kind == ErrorKind.CAPTCHA_FAILED
    assert excinfo.value.detail == "login test failed"


def test_captcha_required_without_captcha():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be made")

    client, calls = make_client(handler)
    with pytest.raises(LoginError) as excinfo:
        login(client, make_definition(), CONFIG)
    assert excinfo.value.kind == ErrorKind.CAPTCHA_FAILED
    assert excinfo.value.detail == "captcha required"
    assert calls == []


def test_captcha_code_not_leaked_in_error_detail():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom X7K2")

    client, _ = make_client(handler)
    with pytest.raises(CardigannError) as excinfo:
        login(client, make_definition(), CONFIG, captcha=(CHALLENGE, "X7K2"))
    assert "X7K2" not in (excinfo.value.detail or "")


def test_captcha_code_not_logged(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            return httpx.Response(200, text="<html>ok</html>")
        return httpx.Response(
            200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
        )

    client, _ = make_client(handler)
    caplog.set_level(logging.DEBUG)
    login(client, make_definition(), CONFIG, captcha=(CHALLENGE, "X7K2"))
    assert "X7K2" not in caplog.text


def test_error_kind_value():
    assert ErrorKind.CAPTCHA_FAILED == "captcha_failed"
