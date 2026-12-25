"""Tests for expired-session handling in CardigannFactory (task 123l)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from all_togetharr.indexers.cardigann.client import SessionBlob
from all_togetharr.indexers.factory import CardigannFactory, definition_loader
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.db import Base
from all_togetharr.platform.secrets import SecretBox

DEFINITION_YAML = """\
id: testdef
name: TestDef
links: ["https://tracker.test/"]
requestDelay: 2
caps:
  categorymappings: [{id: 1, cat: Movies}]
  modes: {search: [q]}
settings:
  - {name: username, type: text}
  - {name: password, type: password}
  - {name: info_flaresolverr, type: info_flaresolverr}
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
  paths: [{path: browse.php}]
  rows: {selector: "tr.row"}
  fields:
    title: {selector: a}
    download: {selector: a, attribute: href}
"""

VALUES = {"username": "bob", "password": "hunter2"}

LOGGED_IN_PAGE = (
    '<html><body><a class="logout">x</a>'
    '<tr class="row"><td><a href="/dl/1">One</a></td></tr>'
    '<tr class="row"><td><a href="/dl/2">Two</a></td></tr>'
    '</body></html>'
)
ANONYMOUS_PAGE = '<html><body></body></html>'


def write_definition(tmp_path, name="testdef", text=DEFINITION_YAML):
    path = tmp_path / "definitions" / "custom" / f"{name}.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def make_handler(calls):
    def handler(request):
        calls.append(request)
        if request.method == "POST" and request.url.path == "/login.php":
            return httpx.Response(200, text="ok", headers={"set-cookie": "sid=1"})
        if request.url.path in ("/index.php", "/browse.php"):
            cookie = request.headers.get("cookie", "")
            body = LOGGED_IN_PAGE if "sid=1" in cookie else ANONYMOUS_PAGE
            return httpx.Response(200, text=body, headers={"content-type": "text/html"})
        return httpx.Response(404, text="nope")

    return handler


@pytest.fixture
def env(tmp_path):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    session = Session(engine)
    box = SecretBox(Fernet.generate_key())
    return {"session": session, "box": box, "tmp_path": tmp_path}


def make_row(env, **overrides):
    session = env["session"]
    box = env["box"]
    row = Indexer(
        name=overrides.pop("name", "TD"),
        kind="cardigann",
        definition_file=overrides.pop("definition_file", "testdef"),
        url=overrides.pop("url", "https://tracker.test/"),
        settings_encrypted=overrides.pop(
            "settings_encrypted",
            box.encrypt(json.dumps({"values": VALUES, "secret": ["password"]})),
        ),
        request_delay_seconds=overrides.pop("request_delay_seconds", 0),
        categories=[2000],
        **overrides,
    )
    session.add(row)
    session.commit()
    return row


def make_factory(env, calls, **kwargs):
    loader = definition_loader(env["tmp_path"])
    transport = httpx.MockTransport(make_handler(calls))
    kwargs.setdefault("transport", transport)
    return CardigannFactory(secret_box=env["box"], loader=loader, **kwargs)


def test_expired_session_is_dropped(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    factory.sessions[row.id] = SessionBlob(
        cookies={"sid": "1"},
        expires_at=datetime(2020, 1, 1, tzinfo=UTC),
        user_agent="ua",
    )

    with factory(row) as idx:
        idx.rss([2000])

    assert sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php") == 1
    assert factory.sessions[row.id].expires_at > datetime.now(UTC)


def test_valid_session_is_reused(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    factory.sessions[row.id] = SessionBlob(
        cookies={"sid": "1"},
        expires_at=datetime.now(UTC) + timedelta(days=1),
        user_agent="ua",
    )

    with factory(row) as idx:
        idx.rss([2000])

    assert sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php") == 0


def test_session_with_no_expiry_is_reused(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    factory.sessions[row.id] = SessionBlob(
        cookies={"sid": "1"},
        expires_at=None,
        user_agent="ua",
    )

    with factory(row) as idx:
        idx.rss([2000])

    assert sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php") == 0
