"""Tests for backend/src/all_togetharr/indexers/cardigann/captcha.py (task 119b)."""

import httpx
import pytest

from all_togetharr.indexers.cardigann import load_definition_text
from all_togetharr.indexers.cardigann.captcha import request_captcha
from all_togetharr.indexers.cardigann.client import CardigannClient, ErrorKind
from all_togetharr.indexers.cardigann.definition import DefinitionError
from all_togetharr.indexers.cardigann.session import LoginError

SITE = "https://tracker.test/"
CONFIG = {"username": "bob", "password": "hunter2"}
PNG = b"\x89PNG\r\n\x1a\nfake"
LANDING_HTML = (
    '<form id="login"><img alt="CAPTCHA" src="captcha.php?id=9">'
    '<input name="imagestring"></form>'
)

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
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
"""


def make_client(handler):
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return CardigannClient(SITE, transport=httpx.MockTransport(wrapped), secrets=[]), calls


def landing_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/account/login.php":
        return httpx.Response(200, text=LANDING_HTML, headers={"set-cookie": "PHPSESSID=s1"})
    if request.url.path == "/account/captcha.php":
        return httpx.Response(
            200, content=PNG, headers={"content-type": "image/png; charset=binary"}
        )
    raise AssertionError(f"unexpected request {request.url}")


def test_challenge_fields():
    client, calls = make_client(landing_handler)
    definition = load_definition_text(YAML, source="t.yml")

    challenge = request_captcha(client, definition, CONFIG)

    assert challenge is not None
    assert challenge.image == PNG
    assert challenge.content_type == "image/png"
    assert challenge.input_name == "imagestring"
    assert challenge.landing_url == "https://tracker.test/account/login.php"
    assert challenge.landing_html == LANDING_HTML


def test_image_request_url_headers_and_cookies():
    client, calls = make_client(landing_handler)
    definition = load_definition_text(YAML, source="t.yml")

    request_captcha(client, definition, CONFIG)

    assert len(calls) == 2
    image_request = calls[1]
    assert str(image_request.url) == "https://tracker.test/account/captcha.php?id=9"
    assert image_request.headers["referer"] == "https://tracker.test/account/login.php"
    assert "PHPSESSID=s1" in image_request.headers["cookie"]


def test_no_captcha_block_returns_none_without_requests():
    no_captcha = YAML.replace(
        """\
  captcha:
    type: image
    selector: img[alt="CAPTCHA"]
    input: imagestring
""",
        "",
    )
    client, calls = make_client(landing_handler)
    definition = load_definition_text(no_captcha, source="t.yml")

    assert request_captcha(client, definition, CONFIG) is None
    assert calls == []


def test_missing_input_raises_definition_error():
    no_input = YAML.replace("    input: imagestring\n", "")
    client, calls = make_client(landing_handler)
    definition = load_definition_text(no_input, source="t.yml")

    with pytest.raises(DefinitionError):
        request_captcha(client, definition, CONFIG)
    assert calls == []


def test_missing_selector_raises_definition_error():
    no_selector = YAML.replace('    selector: img[alt="CAPTCHA"]\n', "")
    client, calls = make_client(landing_handler)
    definition = load_definition_text(no_selector, source="t.yml")

    with pytest.raises(DefinitionError):
        request_captcha(client, definition, CONFIG)
    assert calls == []


def test_landing_401_raises_unauthorized():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="denied")

    client, calls = make_client(handler)
    definition = load_definition_text(YAML, source="t.yml")

    with pytest.raises(LoginError) as excinfo:
        request_captcha(client, definition, CONFIG)
    assert excinfo.value.kind == ErrorKind.UNAUTHORIZED
    assert excinfo.value.detail == "401 Unauthorized"


def test_landing_uses_rendered_path_and_login_headers():
    templated = YAML.replace(
        "  path: account/login.php\n",
        '  path: "{{ .Config.sub }}/login.php"\n'
        "  headers:\n"
        '    X-Test:\n'
        '      - "{{ .Config.username }}"\n',
    )
    client, calls = make_client(landing_handler)
    definition = load_definition_text(templated, source="t.yml")

    request_captcha(client, definition, {**CONFIG, "sub": "account"})

    assert calls[0].url.path == "/account/login.php"
    assert calls[0].headers["x-test"] == "bob"


def test_image_without_content_type_defaults_to_jpeg():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/account/login.php":
            return httpx.Response(200, text=LANDING_HTML, headers={"set-cookie": "PHPSESSID=s1"})
        return httpx.Response(200, content=PNG)

    client, calls = make_client(handler)
    definition = load_definition_text(YAML, source="t.yml")

    challenge = request_captcha(client, definition, CONFIG)

    assert challenge is not None
    assert challenge.content_type == "image/jpeg"


def test_missing_image_raises_login_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<form id="login"><input name="imagestring"></form>',
            headers={"set-cookie": "PHPSESSID=s1"},
        )

    client, calls = make_client(handler)
    definition = load_definition_text(YAML, source="t.yml")

    with pytest.raises(LoginError) as excinfo:
        request_captcha(client, definition, CONFIG)
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "captcha image not found"


def test_image_404_raises_login_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/account/login.php":
            return httpx.Response(200, text=LANDING_HTML, headers={"set-cookie": "PHPSESSID=s1"})
        return httpx.Response(404, text="nope")

    client, calls = make_client(handler)
    definition = load_definition_text(YAML, source="t.yml")

    with pytest.raises(LoginError) as excinfo:
        request_captcha(client, definition, CONFIG)
    assert excinfo.value.kind == ErrorKind.BAD_RESPONSE
