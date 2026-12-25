"""Task 126b: test-before-save and saved Cardigann test routes."""

import base64
from functools import partial

import httpx
import pytest

from all_togetharr.indexers.cardigann.probe import ProbeResult, probe
from all_togetharr.indexers.factory import definition_loader
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import (
    get_cardigann_factory,
    get_cardigann_prober,
    get_torznab_factory,
)
from all_togetharr.indexers.service import record_failure
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
URL = "/api/v1/indexers"
SITE = "https://tracker.test/"

YAML = """\
id: testdef
name: TestDef
type: private
links: ["https://tracker.test/"]
requestDelay: 2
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

YAML_CAPTCHA = YAML.replace(
    "  inputs:\n",
    '  captcha:\n    type: image\n    selector: img[alt="CAPTCHA"]\n'
    '    input: imagestring\n  inputs:\n',
)
YAML_NO_LOGIN = YAML.split("login:\n")[0] + "search:\n" + YAML.split("search:\n", 1)[1]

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
<tr><td><a href="/torrent/1/">Title One</a></td></tr>
<tr><td><a href="/torrent/2/">Title Two</a></td></tr>
<tr><td><a href="/torrent/3/">Title Three</a></td></tr>
<tr><td><a href="/torrent/4/">Title Four</a></td></tr>
</table>
</body></html>
"""


def make_handler(browse_status=200, post_body="<html>ok</html>", captcha=False):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, text=post_body, headers={"content-type": "text/html"})
        if request.url.path == "/account/login.php":
            return httpx.Response(200, text=LANDING, headers={"content-type": "text/html"})
        if request.url.path == "/account/captcha.php" and captcha:
            return httpx.Response(200, content=FAKE_IMAGE, headers={"content-type": "image/png"})
        if request.url.path == "/index.php":
            return httpx.Response(
                200, text='<a href="logout.php">out</a>', headers={"content-type": "text/html"}
            )
        if request.url.path == "/browse.php":
            return httpx.Response(browse_status, text=ROWS, headers={"content-type": "text/html"})
        return httpx.Response(404)

    return handler


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def definition_file(client, settings):
    path = settings.config_dir / "definitions" / "custom" / "testdef.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(YAML)
    return path


def cardigann_body(**overrides):
    body = {
        "kind": "cardigann",
        "name": "TD",
        "definition_file": "testdef",
        "url": "https://tracker.test",
        "settings": {"username": "bob", "password": "hunter2"},
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    }
    body.update(overrides)
    return body


def draft_body(**overrides):
    body = {
        "kind": "cardigann",
        "definition_file": "testdef",
        "url": "https://tracker.test",
        "settings": {"username": "bob", "password": "hunter2"},
    }
    body.update(overrides)
    return body


def install_prober(admin, handler):
    admin.app.dependency_overrides[get_cardigann_prober] = lambda: partial(
        probe, transport=httpx.MockTransport(handler)
    )


class FakeFactory:
    def __init__(self, loader):
        self.transport = None
        self.flaresolverr_transport = None
        self.loader = loader
        self.sessions = {}


def test_draft_cardigann_success(admin, definition_file, session):
    install_prober(admin, make_handler())

    response = admin.post(f"{URL}/test", json=draft_body())

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["kind"] == "cardigann"
    assert body["privacy"] == "private"
    assert body["login_ok"] is True
    assert body["result_count"] == 4
    assert body["sample"] == ["Title One", "Title Two", "Title Three"]
    assert body["modes"] == ["search"]
    assert "session" not in body
    assert "hunter2" not in response.text
    assert session.query(Indexer).count() == 0


def test_draft_bad_password(admin, definition_file):
    install_prober(admin, make_handler(post_body='<div class="error">bad password hunter2</div>'))

    response = admin.post(f"{URL}/test", json=draft_body())

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"
    assert body["login_ok"] is False
    assert "hunter2" not in response.text


def test_draft_validation(admin, definition_file):
    install_prober(admin, make_handler())

    unknown = admin.post(f"{URL}/test", json=draft_body(definition_file="missing"))
    assert unknown.status_code == 200
    assert unknown.json()["ok"] is False
    assert unknown.json()["kind"] == "cardigann"
    assert unknown.json()["error_kind"] == "definition"

    bad_url = admin.post(f"{URL}/test", json=draft_body(url="https://other.test"))
    assert bad_url.status_code == 422
    assert "url:" in bad_url.json()["detail"]

    bad_setting = admin.post(
        f"{URL}/test", json=draft_body(settings={"username": "bob", "nope": "x"})
    )
    assert bad_setting.status_code == 422
    assert "settings.nope" in bad_setting.json()["detail"]


def test_draft_rate_limited(admin, definition_file):
    install_prober(admin, make_handler(browse_status=429))
    definition_file.write_text(YAML_NO_LOGIN)

    response = admin.post(f"{URL}/test", json=draft_body())

    assert response.status_code == 200
    assert response.json()["error_kind"] == "rate_limited"


def test_draft_captcha_two_steps(admin, definition_file, caplog):
    install_prober(admin, make_handler(captcha=True))
    definition_file.write_text(YAML_CAPTCHA)

    first = admin.post(f"{URL}/test", json=draft_body())
    assert first.status_code == 200
    assert first.json()["error_kind"] == "captcha_required"
    captcha = first.json()["captcha"]
    assert captcha["token"]
    assert captcha["image_base64"] == base64.b64encode(FAKE_IMAGE).decode("ascii")
    assert captcha["content_type"] == "image/png"

    second = admin.post(
        f"{URL}/test",
        json=draft_body(
            captcha_token=captcha["token"], captcha_code="secret-captcha-code"
        ),
    )
    assert second.status_code == 200
    assert second.json()["ok"] is True
    assert second.json()["result_count"] == 4
    assert all("secret-captcha-code" not in r.getMessage() for r in caplog.records)


def test_draft_prober_exception_is_sanitized(admin, definition_file, caplog):
    def exploding():
        def prober(*args, **kwargs):
            raise AttributeError("secret hunter2")
        return prober

    admin.app.dependency_overrides[get_cardigann_prober] = exploding

    response = admin.post(f"{URL}/test", json=draft_body())

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "bad_response"
    assert "hunter2" not in response.text
    assert "hunter2" not in caplog.text
    assert "AttributeError" in caplog.text


def test_saved_uses_factory_loader(admin, definition_file, settings):
    install_prober(admin, make_handler())

    def broken_loader(name):
        raise LookupError(name)

    factory = FakeFactory(broken_loader)
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: factory

    created = admin.post(URL, json=cardigann_body())
    assert created.status_code == 201
    indexer_id = created.json()["id"]

    response = admin.post(f"{URL}/{indexer_id}/test")
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "definition"


def test_draft_passes_proxy_and_flaresolverr(admin, definition_file, monkeypatch):
    seen = {}

    def prober(definition, values, **kwargs):
        seen.update(kwargs)
        return ProbeResult(
            ok=True,
            login_ok=True,
            categories=[2000],
            modes=["search"],
            result_count=1,
            sample=["Title"],
        )

    class FakeStore:
        def __init__(self, db, box):
            pass

        def get(self, key):
            return {
                "indexers.proxy_url": "http://proxy.test:3128",
                "indexers.flaresolverr_url": "http://flare.test:8191",
            }[key]

    monkeypatch.setattr("all_togetharr.indexers.routes.SettingsStore", FakeStore)
    admin.app.dependency_overrides[get_cardigann_prober] = lambda: prober

    response = admin.post(f"{URL}/test", json=draft_body())
    assert response.status_code == 200, response.text
    assert seen["proxy"] == "http://proxy.test:3128"
    assert seen["flaresolverr_url"] == "http://flare.test:8191"


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER])
def test_draft_test_route_is_admin_only(client, role):
    login_as(client, role, name=f"user-{role.value}")

    response = client.post(f"{URL}/test", json=draft_body())

    assert response.status_code == 403, response.text


def test_draft_torznab_shape(admin, session):
    class Client:
        def __init__(self, base_url, api_key):
            assert base_url == "https://example.com/api"
            assert api_key == "k"

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def caps(self):
            return Caps(
                movie_search_params=frozenset(["tmdbid", "imdbid"]),
                tv_search_params=frozenset(["q"]),
                categories=[2000],
            )

    admin.app.dependency_overrides[get_torznab_factory] = lambda: Client

    response = admin.post(
        f"{URL}/test",
        json={"kind": "torznab", "base_url": "https://example.com/api", "api_key": "k"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["movie_search_params"] == ["imdbid", "tmdbid"]
    assert body["tv_search_params"] == ["q"]
    assert body["categories"] == [2000]
    assert session.query(Indexer).count() == 0


def test_draft_torznab_error(admin):
    class Client:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    admin.app.dependency_overrides[get_torznab_factory] = lambda: Client

    response = admin.post(
        f"{URL}/test",
        json={"kind": "torznab", "base_url": "https://example.com/api", "api_key": "k"},
    )
    assert response.status_code == 200
    assert response.json()["error_kind"] == "unauthorized"
    assert response.json()["ok"] is False


def test_saved_cardigann_test(admin, definition_file, settings, session):
    install_prober(admin, make_handler())
    factory = FakeFactory(definition_loader(settings.config_dir))
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: factory

    created = admin.post(URL, json=cardigann_body())
    assert created.status_code == 201
    indexer_id = created.json()["id"]

    with admin.app.state.session_factory() as db:
        record_failure(db, db.get(Indexer, indexer_id), "rate_limited")
        db.commit()

    response = admin.post(f"{URL}/{indexer_id}/test")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["kind"] == "cardigann"
    assert response.json()["result_count"] == 4

    session.commit()
    stored = session.get(Indexer, indexer_id)
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None
    assert indexer_id in factory.sessions


def test_saved_cardigann_failure_and_captcha(admin, definition_file, settings, session):
    install_prober(admin, make_handler(post_body='<div class="error">bad password</div>'))
    factory = FakeFactory(definition_loader(settings.config_dir))
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: factory

    created = admin.post(URL, json=cardigann_body())
    indexer_id = created.json()["id"]

    failing = admin.post(f"{URL}/{indexer_id}/test")
    assert failing.status_code == 200
    assert failing.json()["error_kind"] == "unauthorized"
    session.commit()
    assert session.get(Indexer, indexer_id).consecutive_failures == 1
    assert session.get(Indexer, indexer_id).last_error_kind == "unauthorized"

    install_prober(admin, make_handler(captcha=True))
    definition_file.write_text(YAML_CAPTCHA)
    captcha_result = admin.post(f"{URL}/{indexer_id}/test")
    assert captcha_result.status_code == 200
    assert captcha_result.json()["error_kind"] == "captcha_required"
    session.commit()
    assert session.get(Indexer, indexer_id).consecutive_failures == 1


def test_saved_torznab_test_without_body(admin, session):
    created = admin.post(URL, json={
        "name": "TZ",
        "base_url": "https://example.com/api",
        "api_key": "k",
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    })
    indexer_id = created.json()["id"]

    class Client:
        def __init__(self, *args):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def caps(self):
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])

    admin.app.dependency_overrides[get_torznab_factory] = lambda: Client

    response = admin.post(f"{URL}/{indexer_id}/test")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["movie_search_params"] == ["q"]
