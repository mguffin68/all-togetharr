"""Task 127e: wiring the definition store into the app, jobs and routes."""

import logging

import httpx
import pytest

from all_togetharr.indexers.definition_routes import invalidate_catalogue_cache
from all_togetharr.indexers.definitions import DefinitionStore
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.settings_store import SettingsStore
from tests.test_task127a_definition_store import build_zip, entry, minimal_yaml

PASSWORD = "correct horse battery"
HEALTH_URL = "/api/v1/health/checks"
DEFINITIONS_URL = "/api/v1/indexer-definitions"
BASE = "https://definitions.test"


class BranchSite:
    """Fake definition site that serves any branch/version path."""

    def __init__(self, catalogue, package_bytes):
        self.catalogue = catalogue
        self.package_bytes = package_bytes
        self.requests: list[str] = []

    def handler(self, request):
        path = request.url.path
        self.requests.append(path)
        if path.endswith("/package.zip"):
            return httpx.Response(200, content=self.package_bytes)
        if path and path[-1].isdigit():
            return httpx.Response(200, json=self.catalogue)
        return httpx.Response(404, text="nope")


@pytest.fixture
def wired(client):
    client.app.state.job_runner.stop()
    invalidate_catalogue_cache()
    clear_cache()
    yield client
    invalidate_catalogue_cache()
    clear_cache()


def run_update(client):
    with client.app.state.session_factory() as session:
        client.app.state.job_runner._handlers["definition_update"](session, {})
        session.commit()


def login_as(client, role, name="Tester"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def set_setting(client, key, value):
    with client.app.state.session_factory() as session:
        SettingsStore(session, client.app.state.secret_box).set(key, value)
        session.commit()


def install_fake_store(client):
    yml = minimal_yaml("alpha", "Alpha").encode()
    site = BranchSite([entry("alpha", "alpha", yml)], build_zip({"alpha.yml": yml}))
    store = DefinitionStore(
        client.app.state.settings.config_dir,
        base_url=BASE,
        transport=httpx.MockTransport(site.handler),
    )
    client.app.state.definition_store = store
    return store, site


def test_disabled_store_never_requests_or_writes(wired, monkeypatch):
    client = wired
    store = client.app.state.definition_store

    assert store is not None
    assert store._base_url == ""
    assert "definition_update" in client.app.state.job_runner._schedules

    def forbidden_send(self, *args, **kwargs):
        pytest.fail("definition update made an HTTP request")

    monkeypatch.setattr(httpx.Client, "send", forbidden_send)
    run_update(client)

    assert list(store.cache_dir.glob("*.yml")) == []
    assert not store.manifest_path.exists()


def test_factory_loader_uses_definition_store(wired):
    client = wired
    assert client.app.state.cardigann_factory.loader == client.app.state.definition_store.load

    custom_dir = client.app.state.settings.config_dir / "definitions" / "custom"
    custom_dir.mkdir(parents=True, exist_ok=True)
    (custom_dir / "x.yml").write_text(minimal_yaml("x-api", "XApi"))

    definition = client.app.state.cardigann_factory.loader("x")

    assert definition.name == "XApi"


def test_handler_refreshes_then_skips_within_interval(wired):
    client = wired
    set_setting(client, "indexers.definitions_branch", "dev")
    store, site = install_fake_store(client)

    run_update(client)

    assert site.requests[0].startswith("/dev/")
    assert store.catalogue_path.is_file()
    assert (store.cache_dir / "alpha.yml").is_file()
    assert store._branch == "dev"
    assert store._version == "11"
    assert store._proxy is None
    first_requests = list(site.requests)

    run_update(client)

    assert site.requests == first_requests


def test_definition_routes_serve_store_catalogue(wired):
    client = wired
    store, _ = install_fake_store(client)
    run_update(client)
    login_as(client, Role.ADMIN)

    response = client.get(DEFINITIONS_URL)

    assert response.status_code == 200
    assert "alpha" in [item["id"] for item in response.json()["items"]]
    assert client.app.state.definition_store is store


def test_health_route_staleness_follows_settings(wired):
    client = wired
    login_as(client, Role.MANAGER)

    client.app.state.settings.definitions_base_url = BASE
    clear_cache()
    on = client.get(HEALTH_URL + "?refresh=true")
    assert on.status_code == 200
    assert "definition_updates" in [i["source"] for i in on.json()["items"]]

    client.app.state.settings.definitions_base_url = ""
    clear_cache()
    off = client.get(HEALTH_URL + "?refresh=true")
    assert off.status_code == 200
    assert "definition_updates" not in [i["source"] for i in off.json()["items"]]


def test_indexer_create_resolves_definitions_through_the_store(wired):
    client = wired
    set_setting(client, "indexers.definitions_version", "12")
    store, _ = install_fake_store(client)
    run_update(client)

    definitions = client.app.state.settings.config_dir / "definitions"
    assert store._version == "12"
    assert (definitions / "12" / "alpha.yml").is_file()
    # The pre-store loader only looks in definitions/custom/ and definitions/11/,
    # so a definition fetched into the configured version folder is invisible to it.
    assert not (definitions / "11" / "alpha.yml").exists()

    login_as(client, Role.ADMIN)
    response = client.post("/api/v1/indexers", json={
        "name": "Alpha via store",
        "kind": "cardigann",
        "definition_file": "alpha",
        "url": "https://tracker.test/",
        "categories": [2000],
        "priority": 10,
        "enabled": True,
    })

    assert response.status_code == 201, response.text
    assert response.json()["definition_file"] == "alpha"


def test_update_log_does_not_include_proxy(wired, caplog):
    client = wired
    proxy = "http://user:pw@proxy:1"
    set_setting(client, "indexers.proxy_url", proxy)

    with caplog.at_level(logging.INFO, logger="all_togetharr.main"):
        run_update(client)

    lines = [
        record.getMessage()
        for record in caplog.records
        if "Definition update:" in record.getMessage()
    ]
    assert len(lines) == 1
    assert "ok=False" in lines[0]
    assert "error=definition updates are off" in lines[0]
    assert proxy not in lines[0]
    assert "user:pw@proxy:1" not in lines[0]
