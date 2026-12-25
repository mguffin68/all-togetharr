"""Tests for backend/src/all_togetharr/indexers/factory.py (task 123c)."""

import json

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient
from all_togetharr.indexers.factory import CardigannFactory, definition_loader
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import TorznabError, TorznabErrorKind
from all_togetharr.platform.db import Base
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import SettingsStore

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

DEFINITION_YAML_NO_FS = """\
id: testdef2
name: TestDef2
links: ["https://tracker.test/"]
requestDelay: 2
caps:
  categorymappings: [{id: 1, cat: Movies}]
  modes: {search: [q]}
settings:
  - {name: username, type: text}
  - {name: password, type: password}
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

DEFINITION_YAML_NO_LOGIN = """\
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


def test_rss_and_one_login(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with factory(row) as idx:
        items = idx.rss([2000])

    assert [i.title for i in items] == ["One", "Two"]
    assert sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php") == 1


def test_session_reuse_skips_login(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with factory(row) as idx:
        idx.rss([2000])
    with factory(row) as idx:
        idx.rss([2000])

    assert sum(1 for c in calls if c.method == "POST" and c.url.path == "/login.php") == 1
    assert factory.sessions[row.id].cookies["sid"] == "1"


def test_session_saved_only_after_login(env):
    write_definition(env["tmp_path"], text=DEFINITION_YAML_NO_LOGIN)
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with factory(row) as idx:
        idx.rss([2000])

    assert row.id not in factory.sessions


def test_pacer_shared_and_interval(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with factory(row) as idx:
        assert idx.pacer.min_interval == 2.0
        pacer = idx.pacer

    with factory(row) as idx2:
        assert idx2.pacer is pacer


def test_missing_definition_is_definition_error(env):
    write_definition(env["tmp_path"])
    row = make_row(env, definition_file="nope")
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.DEFINITION


def test_path_traversal_definition_is_definition_error(env):
    write_definition(env["tmp_path"])
    row = make_row(env, definition_file="../x")
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.DEFINITION


def test_undecryptable_settings_is_unauthorized(env):
    write_definition(env["tmp_path"])
    row = make_row(env, settings_encrypted="garbage")
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.UNAUTHORIZED


def test_missing_url_is_definition_error(env):
    write_definition(env["tmp_path"])
    row = make_row(env, url=None)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.DEFINITION
    assert excinfo.value.detail == "indexer has no url"


def test_bad_proxy_is_bad_response(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    store = SettingsStore(env["session"], env["box"])
    store.set("indexers.proxy_url", "ftp://p.test")

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "proxy: unsupported scheme"


def test_proxy_without_scheme_does_not_leak_secret(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    store = SettingsStore(env["session"], env["box"])
    store.set("indexers.proxy_url", "user:secretpw@proxy.test:8080")

    with pytest.raises(TorznabError) as excinfo:
        factory(row)
    assert excinfo.value.kind == TorznabErrorKind.BAD_RESPONSE
    assert excinfo.value.detail == "proxy: unsupported scheme"
    assert "secretpw" not in excinfo.value.detail


def test_flaresolverr_built_when_definition_wants_it(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    store = SettingsStore(env["session"], env["box"])
    store.set("indexers.flaresolverr_url", "http://fs.test")

    with factory(row) as idx:
        assert isinstance(idx.flaresolverr, FlareSolverrClient)


def test_flaresolverr_skipped_when_definition_has_no_fs_setting(env):
    write_definition(env["tmp_path"], name="testdef2", text=DEFINITION_YAML_NO_FS)
    row = make_row(env, name="TD2", definition_file="testdef2")
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    store = SettingsStore(env["session"], env["box"])
    store.set("indexers.flaresolverr_url", "http://fs.test")

    with factory(row) as idx:
        assert idx.flaresolverr is None


def test_client_and_flaresolverr_closed_after_with(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    store = SettingsStore(env["session"], env["box"])
    store.set("indexers.flaresolverr_url", "http://fs.test")

    with factory(row) as idx:
        idx.rss([2000])
        client = idx.client
        fs = idx.flaresolverr

    assert client._client.is_closed
    assert fs._client.is_closed


def test_secrets_added_and_redacted(env):
    write_definition(env["tmp_path"])
    row = make_row(env)
    calls: list[httpx.Request] = []
    factory = make_factory(env, calls)

    with factory(row) as idx:
        assert "hunter2" in idx.secrets
        assert idx.client.redact("pw=hunter2") == "pw=REDACTED"
