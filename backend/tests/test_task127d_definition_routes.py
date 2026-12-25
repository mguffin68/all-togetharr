"""Task 127d: indexer definition routes."""

import io
import zipfile
from types import SimpleNamespace

import httpx
import pytest

from all_togetharr.indexers import definition_routes
from all_togetharr.indexers.definition_routes import (
    CATALOGUE_TTL_SECONDS,
    get_definition_store,
    invalidate_catalogue_cache,
    router,
)
from all_togetharr.indexers.definitions import DefinitionStore, blob_sha
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
BASE = "https://indexers.prowlarr.com"
CATALOGUE_PATH = "/master/11"
PACKAGE_PATH = "/master/11/package.zip"


def minimal_yaml(id: str, name: str) -> str:
    return f"""\
id: {id}
name: {name}
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {{id: 1, cat: Movies}}
  modes:
    search: [q]
settings:
  - {{name: username, type: text, label: U}}
  - {{name: sort, type: select, label: S, default: added, options: {{added: Added, size: Size}}}}
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
"""


def build_zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def entry(id: str, name: str, yml_bytes: bytes, sha: str | None = None) -> dict:
    return {
        "id": id,
        "file": id,
        "name": name,
        "description": f"{name} description",
        "type": "public",
        "language": "en-US",
        "protocol": "torrent",
        "links": ["https://tracker.test/"],
        "settings": [],
        "sha": sha if sha is not None else blob_sha(yml_bytes),
    }


class FakeSite:
    def __init__(self, catalogue, package_bytes):
        self.catalogue = catalogue
        self.package_bytes = package_bytes

    def handler(self, request):
        path = request.url.path
        if path == CATALOGUE_PATH:
            return httpx.Response(200, json=self.catalogue)
        if path == PACKAGE_PATH:
            return httpx.Response(200, content=self.package_bytes)
        return httpx.Response(404, text="nope")


def build_site(names):
    yml_map = {}
    catalogue = []
    for id, name in names:
        yml = minimal_yaml(id, name).encode()
        yml_map[f"{id}.yml"] = yml
        catalogue.append(entry(id, name, yml))
    return FakeSite(catalogue, build_zip(yml_map)), yml_map


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def store_setup(settings):
    site, yml_map = build_site([("alpha", "Alpha"), ("beta", "Beta"), ("gamma", "Gamma")])
    store = DefinitionStore(
        settings.config_dir,
        base_url=BASE,
        branch="master",
        version="11",
        transport=httpx.MockTransport(site.handler),
    )
    result = store.refresh()
    assert result.ok
    yield SimpleNamespace(store=store, site=site, yml_map=yml_map)
    invalidate_catalogue_cache()


@pytest.fixture
def admin_with_store(admin, store_setup):
    admin.app.dependency_overrides[get_definition_store] = lambda: store_setup.store
    admin.app.include_router(router)
    yield SimpleNamespace(
        client=admin,
        store=store_setup.store,
        site=store_setup.site,
        yml_map=store_setup.yml_map,
    )
    admin.app.dependency_overrides.clear()
    invalidate_catalogue_cache()


def test_list_sorted_and_filtered(admin_with_store):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert body["page"] == 1
    assert body["page_size"] == 50
    assert [i["name"] for i in body["items"]] == ["Alpha", "Beta", "Gamma"]
    assert [i["custom"] for i in body["items"]] == [False, False, False]

    response = admin.get("/api/v1/indexer-definitions", params={"q": "alpha"})
    assert [i["name"] for i in response.json()["items"]] == ["Alpha"]
    response = admin.get("/api/v1/indexer-definitions", params={"q": "ALPHA"})
    assert response.json()["total"] == 1
    response = admin.get("/api/v1/indexer-definitions", params={"q": "beta description"})
    assert [i["name"] for i in response.json()["items"]] == ["Beta"]

    response = admin.get("/api/v1/indexer-definitions", params={"type": "public"})
    assert response.json()["total"] == 3
    response = admin.get("/api/v1/indexer-definitions", params={"type": "private"})
    assert response.json()["total"] == 0

    response = admin.get(
        "/api/v1/indexer-definitions", params={"page": 2, "page_size": 2}
    )
    body = response.json()
    assert body["total"] == 3
    assert [i["name"] for i in body["items"]] == ["Gamma"]

    response = admin.get("/api/v1/indexer-definitions", params={"page_size": 500})
    assert response.status_code == 422


def test_get_definition(admin_with_store):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions/alpha")
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "alpha"
    assert body["name"] == "Alpha"
    assert body["custom"] is False
    assert body["settings"] == [
        {"name": "username", "type": "text", "label": "U", "default": None, "options": None},
        {
            "name": "sort",
            "type": "select",
            "label": "S",
            "default": "added",
            "options": {"added": "Added", "size": "Size"},
        },
    ]
    assert body["caps"]["modes"] == ["search"]
    assert body["caps"]["categories"] == [
        {"id": "1", "cat": "Movies", "desc": None, "newznab": 2000}
    ]

    response = admin.get("/api/v1/indexer-definitions/nope")
    assert response.status_code == 404
    response = admin.get("/api/v1/indexer-definitions/..%2Fx")
    assert response.status_code == 404
    response = admin.get("/api/v1/indexer-definitions/bad%20name!")
    assert response.status_code == 404


def test_add_custom_replaces_catalogue_entry(admin_with_store):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 3

    response = admin.post(
        "/api/v1/indexer-definitions/custom",
        json={"yaml": minimal_yaml("alpha", "AlphaCustom")},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["file"] == "alpha"
    assert body["id"] == "alpha"
    assert body["name"] == "AlphaCustom"
    assert body["custom"] is True

    response = admin.get("/api/v1/indexer-definitions")
    body = response.json()
    alphas = [i for i in body["items"] if i["id"] == "alpha"]
    assert len(alphas) == 1
    assert alphas[0]["custom"] is True
    assert alphas[0]["name"] == "AlphaCustom"
    assert body["total"] == 3

    response = admin.get("/api/v1/indexer-definitions/alpha")
    body = response.json()
    assert body["custom"] is True
    assert body["name"] == "AlphaCustom"


def test_add_custom_invalid_yaml(admin_with_store):
    admin = admin_with_store.client
    yaml = 'id: badid\nlinks: ["https://tracker.test/"]\ncaps: {}\nsearch: {}\n'
    response = admin.post("/api/v1/indexer-definitions/custom", json={"yaml": yaml})
    assert response.status_code == 422
    assert "name" in response.json()["detail"]


def test_delete_custom_restores_catalogue_entry(admin_with_store):
    admin = admin_with_store.client
    response = admin.post(
        "/api/v1/indexer-definitions/custom",
        json={"yaml": minimal_yaml("alpha", "AlphaCustom")},
    )
    assert response.status_code == 201

    response = admin.delete("/api/v1/indexer-definitions/custom/alpha")
    assert response.status_code == 204

    response = admin.get("/api/v1/indexer-definitions")
    body = response.json()
    alphas = [i for i in body["items"] if i["id"] == "alpha"]
    assert len(alphas) == 1
    assert alphas[0]["custom"] is False
    assert alphas[0]["name"] == "Alpha"

    response = admin.delete("/api/v1/indexer-definitions/custom/alpha")
    assert response.status_code == 404
    response = admin.delete("/api/v1/indexer-definitions/custom/bad%20name")
    assert response.status_code == 422


def test_refresh(admin_with_store):
    admin = admin_with_store.client
    response = admin.post("/api/v1/indexer-definitions/refresh")
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["unchanged"] == 3


def test_list_cached(admin_with_store):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 3

    # Add a 4th entry through store.refresh() directly, not the route.
    site = admin_with_store.site
    yml_d = minimal_yaml("delta", "Delta").encode()
    admin_with_store.yml_map["delta.yml"] = yml_d
    site.catalogue = site.catalogue + [entry("delta", "Delta", yml_d)]
    site.package_bytes = build_zip(admin_with_store.yml_map)
    result = admin_with_store.store.refresh()
    assert result.ok
    assert result.updated == 1

    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 3

    invalidate_catalogue_cache()
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 4

    # POST /refresh invalidates the cache by itself.
    yml_e = minimal_yaml("epsilon", "Epsilon").encode()
    admin_with_store.yml_map["epsilon.yml"] = yml_e
    site.catalogue = site.catalogue + [entry("epsilon", "Epsilon", yml_e)]
    site.package_bytes = build_zip(admin_with_store.yml_map)
    result = admin_with_store.store.refresh()
    assert result.ok
    assert result.updated == 1

    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 4

    response = admin.post("/api/v1/indexer-definitions/refresh")
    assert response.status_code == 200
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 5


def test_manager_and_requester_forbidden(client):
    client.app.include_router(router)

    login_as(client, Role.MANAGER, name="Manager")
    response = client.get("/api/v1/indexer-definitions")
    assert response.status_code == 403
    response = client.post("/api/v1/indexer-definitions/refresh")
    assert response.status_code == 403

    login_as(client, Role.REQUESTER, name="Requester")
    response = client.get("/api/v1/indexer-definitions")
    assert response.status_code == 403
    response = client.post("/api/v1/indexer-definitions/refresh")
    assert response.status_code == 403


def wire_store(admin, settings, site, yml_map):
    store = DefinitionStore(
        settings.config_dir,
        base_url=BASE,
        branch="master",
        version="11",
        transport=httpx.MockTransport(site.handler),
    )
    result = store.refresh()
    assert result.ok
    admin.app.dependency_overrides[get_definition_store] = lambda: store
    admin.app.include_router(router)
    return SimpleNamespace(client=admin, store=store, site=site, yml_map=yml_map)


@pytest.fixture
def admin_hostile(admin, settings):
    yml_map = {}
    catalogue = []
    for id, name in [("alpha", "Alpha"), ("num", "Number"), ("plain", "Plain")]:
        yml = minimal_yaml(id, name).encode()
        yml_map[f"{id}.yml"] = yml
        catalogue.append(entry(id, name, yml))
    catalogue[1]["name"] = 123  # hostile: non-string name
    del catalogue[2]["name"]  # hostile: missing name
    catalogue[2]["id"] = ["plain"]  # hostile: unhashable id
    site = FakeSite(catalogue, build_zip(yml_map))
    yield wire_store(admin, settings, site, yml_map)
    admin.app.dependency_overrides.clear()
    invalidate_catalogue_cache()


def test_non_string_or_missing_catalogue_fields(admin_hostile):
    admin = admin_hostile.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert [i["name"] for i in body["items"]] == ["", "123", "Alpha"]


@pytest.fixture
def admin_unsorted(admin, settings):
    site, yml_map = build_site([("a", "Zeta"), ("b", "Alpha"), ("c", "Mid")])
    yield wire_store(admin, settings, site, yml_map)
    admin.app.dependency_overrides.clear()
    invalidate_catalogue_cache()


def test_list_is_sorted_by_name(admin_unsorted):
    response = admin_unsorted.client.get("/api/v1/indexer-definitions")
    assert response.status_code == 200
    assert [i["name"] for i in response.json()["items"]] == ["Alpha", "Mid", "Zeta"]


@pytest.fixture
def admin_id_file(admin, settings):
    yml = minimal_yaml("x-api", "X").encode()
    catalogue = [entry("x-api", "X", yml)]
    catalogue[0]["file"] = "x"
    yml_map = {"x.yml": yml}
    site = FakeSite(catalogue, build_zip(yml_map))
    yield wire_store(admin, settings, site, yml_map)
    admin.app.dependency_overrides.clear()
    invalidate_catalogue_cache()


def test_custom_flag_checks_definition_id(admin_id_file):
    client = admin_id_file.client
    response = client.get("/api/v1/indexer-definitions/x")
    assert response.status_code == 200
    assert response.json()["custom"] is False

    response = client.post(
        "/api/v1/indexer-definitions/custom",
        json={"yaml": minimal_yaml("x-api", "XCustom")},
    )
    assert response.status_code == 201

    response = client.get("/api/v1/indexer-definitions/x")
    assert response.status_code == 200
    body = response.json()
    assert body["custom"] is True
    assert body["name"] == "XCustom"


def test_delete_custom_invalidates_cached_list(admin_with_store):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 3

    response = admin.post(
        "/api/v1/indexer-definitions/custom",
        json={"yaml": minimal_yaml("alpha", "AlphaCustom")},
    )
    assert response.status_code == 201

    response = admin.get("/api/v1/indexer-definitions")
    alphas = [i for i in response.json()["items"] if i["id"] == "alpha"]
    assert alphas[0]["custom"] is True

    response = admin.delete("/api/v1/indexer-definitions/custom/alpha")
    assert response.status_code == 204

    response = admin.get("/api/v1/indexer-definitions")
    alphas = [i for i in response.json()["items"] if i["id"] == "alpha"]
    assert alphas[0]["custom"] is False
    assert alphas[0]["name"] == "Alpha"


def test_catalogue_cache_expires_after_ttl(admin_with_store, monkeypatch):
    admin = admin_with_store.client
    response = admin.get("/api/v1/indexer-definitions")
    assert response.json()["total"] == 3

    # Add a 4th entry through store.refresh() directly, not the route.
    site = admin_with_store.site
    yml_d = minimal_yaml("delta", "Delta").encode()
    admin_with_store.yml_map["delta.yml"] = yml_d
    site.catalogue = site.catalogue + [entry("delta", "Delta", yml_d)]
    site.package_bytes = build_zip(admin_with_store.yml_map)
    result = admin_with_store.store.refresh()
    assert result.ok

    # Advance the route module's clock past the TTL: no invalidate call.
    cached_at = definition_routes._catalogue_cache["monotonic"]
    assert cached_at is not None
    monkeypatch.setattr(
        definition_routes,
        "time",
        SimpleNamespace(monotonic=lambda: cached_at + CATALOGUE_TTL_SECONDS + 1),
    )
    response = admin.get("/api/v1/indexer-definitions")
    assert response.status_code == 200
    assert response.json()["total"] == 4


def test_corrupt_cached_definition_returns_422(admin_with_store):
    admin = admin_with_store.client
    broken = admin_with_store.store.cache_dir / "broken.yml"
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("id: broken\nlinks: [", encoding="utf-8")
    response = admin.get("/api/v1/indexer-definitions/broken")
    assert response.status_code == 422
    assert "broken.yml" in response.json()["detail"]
