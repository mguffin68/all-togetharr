"""Tests for persisting the Cardigann login session on the indexer row (task 136b)."""

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from all_togetharr.indexers.cardigann.client import SessionBlob
from all_togetharr.indexers.cardigann.indexer import CardigannIndexer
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


def count_logins(calls):
    return sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php")


def test_session_survives_a_new_factory(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory_a = make_factory(env, calls)
    with factory_a(row) as idx:
        idx.rss([2000])
    assert count_logins(calls) == 1
    env["session"].commit()

    calls_b: list[httpx.Request] = []
    factory_b = make_factory(env, calls_b)
    assert factory_b.sessions == {}
    with factory_b(row) as idx:
        idx.rss([2000])

    assert count_logins(calls) + count_logins(calls_b) == 1


def test_column_is_encrypted(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with factory(row) as idx:
        idx.rss([2000])

    blob = factory.sessions[row.id]
    assert row.session_encrypted is not None
    assert '"sid"' not in row.session_encrypted
    assert row.session_encrypted != blob.to_json()
    decrypted = SessionBlob.from_json(env["box"].decrypt(row.session_encrypted))
    assert decrypted.cookies == {"sid": "1"}


def test_expired_stored_session_is_cleared(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    row.session_encrypted = env["box"].encrypt(
        SessionBlob({"sid": "1"}, datetime(2020, 1, 1, tzinfo=UTC), "ua").to_json()
    )
    env["session"].commit()
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    managed = factory(row)
    assert row.session_encrypted is None

    with managed as idx:
        idx.rss([2000])
    assert count_logins(calls) == 1


FIXED = datetime(2026, 6, 1, tzinfo=UTC)


class _FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED


def test_expiry_boundary_is_expired(env, monkeypatch):
    monkeypatch.setattr("all_togetharr.indexers.factory.datetime", _FixedDatetime)
    write_definition(env["tmp_path"])
    row = make_row(env)
    row.session_encrypted = env["box"].encrypt(
        SessionBlob({"sid": "1"}, FIXED, "ua").to_json()
    )
    env["session"].commit()
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    managed = factory(row)
    assert row.session_encrypted is None  # expires_at == now counts as expired
    with managed as idx:
        idx.rss([2000])
    assert row.session_encrypted is not None  # fresh blob written after login
    assert count_logins(calls) == 1
    assert SessionBlob.from_json(env["box"].decrypt(row.session_encrypted)).cookies == {"sid": "1"}

    # A stored session without expiry never expires: reused, no login.
    row2 = make_row(env, name="TD2", url="https://tracker2.test/")
    row2.session_encrypted = env["box"].encrypt(
        SessionBlob({"sid": "1"}, None, "ua").to_json()
    )
    env["session"].commit()
    calls2: list[httpx.Request] = []
    factory2 = make_factory(env, calls2)
    with factory2(row2) as idx:
        idx.rss([2000])
    assert count_logins(calls2) == 0


def test_naive_expires_at_in_column_is_cleared_not_raised(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    row.session_encrypted = env["box"].encrypt(
        SessionBlob({"sid": "1"}, datetime(2030, 1, 1), "ua").to_json()
    )
    env["session"].commit()
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    managed = factory(row)
    assert row.session_encrypted is None

    with managed as idx:
        idx.rss([2000])
    assert count_logins(calls) == 1


def test_undecryptable_column_is_cleared_not_raised(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    row.session_encrypted = "garbage"
    env["session"].commit()
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with factory(row) as idx:
        idx.rss([2000])

    assert count_logins(calls) == 1
    assert row.session_encrypted is not None
    decrypted = SessionBlob.from_json(env["box"].decrypt(row.session_encrypted))
    assert decrypted.cookies == {"sid": "1"}


def test_bad_json_column_is_cleared(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    row.session_encrypted = env["box"].encrypt("not json")
    env["session"].commit()
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with factory(row) as idx:
        idx.rss([2000])

    assert count_logins(calls) == 1
    assert row.session_encrypted is not None
    decrypted = SessionBlob.from_json(env["box"].decrypt(row.session_encrypted))
    assert decrypted.cookies == {"sid": "1"}


def test_memory_wins_over_column(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    factory.sessions[row.id] = SessionBlob(
        cookies={"sid": "1"},
        expires_at=datetime.now(UTC) + timedelta(days=1),
        user_agent="ua",
    )
    row.session_encrypted = env["box"].encrypt(
        SessionBlob({"sid": "2"}, datetime(2020, 1, 1, tzinfo=UTC), "ua").to_json()
    )
    env["session"].commit()
    with factory(row) as idx:
        idx.rss([2000])
    assert count_logins(calls) == 0


def test_unchanged_session_is_not_rewritten(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with factory(row) as idx:
        idx.rss([2000])
    env["session"].commit()
    before = row.session_encrypted

    with factory(row) as idx:
        idx.rss([2000])

    assert count_logins(calls) == 1
    assert row.session_encrypted == before


def test_no_commit_in_factory(env, monkeypatch):
    write_definition(env["tmp_path"])
    row = make_row(env)
    commits = []
    monkeypatch.setattr(env["session"], "commit", lambda: commits.append(1))
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with factory(row) as idx:
        idx.rss([2000])
    assert commits == []


def test_close_runs_when_encrypt_fails(env, monkeypatch):
    write_definition(env["tmp_path"])
    row = make_row(env)
    closed = []
    real_close = CardigannIndexer.close
    monkeypatch.setattr(
        CardigannIndexer, "close",
        lambda self: (closed.append(self), real_close(self))[1],
    )

    def failing_encrypt(text):
        raise RuntimeError("encrypt failed")

    monkeypatch.setattr(env["box"], "encrypt", failing_encrypt)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)
    with pytest.raises(RuntimeError):
        with factory(row) as idx:
            idx.rss([2000])
    assert len(closed) == 1