"""Task 132a: custom definition listing, raw YAML view, and URL add."""

import gzip

import httpx
import pytest

from all_togetharr.indexers.custom_definitions import MAX_CUSTOM_BYTES, custom_dir
from all_togetharr.indexers.definition_routes import (
    _fetch_capped,
    get_definition_fetcher,
    router,
)
from all_togetharr.platform.auth.models import Role
from tests.test_task127d_definition_routes import (  # noqa: F401
    admin,
    admin_with_store,
    login_as,
    minimal_yaml,
    store_setup,
)

CUSTOM_BASE = "/api/v1/indexer-definitions/custom"


def test_list_custom_empty(admin_with_store):  # noqa: F811
    response = admin_with_store.client.get(CUSTOM_BASE)
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_list_custom_shadows(admin_with_store):  # noqa: F811
    client = admin_with_store.client
    zeta_yaml = minimal_yaml("zeta", "Zeta")
    response = client.post(
        CUSTOM_BASE, json={"yaml": minimal_yaml("alpha", "AlphaCustom")}
    )
    assert response.status_code == 201
    response = client.post(CUSTOM_BASE, json={"yaml": zeta_yaml})
    assert response.status_code == 201

    response = client.get(CUSTOM_BASE)
    assert response.status_code == 200
    assert response.json() == {
        "items": [
            {
                "file": "alpha",
                "id": "alpha",
                "name": "AlphaCustom",
                "error": None,
                "shadows": True,
            },
            {
                "file": "zeta",
                "id": "zeta",
                "name": "Zeta",
                "error": None,
                "shadows": False,
            },
        ]
    }


def test_list_custom_broken_file(admin_with_store, settings):  # noqa: F811
    client = admin_with_store.client
    response = client.post(
        CUSTOM_BASE, json={"yaml": minimal_yaml("alpha", "AlphaCustom")}
    )
    assert response.status_code == 201
    response = client.post(CUSTOM_BASE, json={"yaml": minimal_yaml("zeta", "Zeta")})
    assert response.status_code == 201
    (custom_dir(settings.config_dir) / "broken.yml").write_text(": : :", encoding="utf-8")

    response = client.get(CUSTOM_BASE)
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["file"] for item in items] == ["alpha", "broken", "zeta"]
    broken = items[1]
    assert isinstance(broken["error"], str) and broken["error"]
    assert broken["id"] is None
    assert broken["name"] is None
    assert broken["shadows"] is False


def test_get_custom_yaml(admin_with_store):  # noqa: F811
    client = admin_with_store.client
    zeta_yaml = minimal_yaml("zeta", "Zeta")
    response = client.post(CUSTOM_BASE, json={"yaml": zeta_yaml})
    assert response.status_code == 201

    response = client.get(f"{CUSTOM_BASE}/zeta")
    assert response.status_code == 200
    assert response.json() == {"file": "zeta", "yaml": zeta_yaml}

    response = client.get(f"{CUSTOM_BASE}/nope")
    assert response.status_code == 404
    assert response.json()["detail"] == "custom definition not found"

    response = client.get(f"{CUSTOM_BASE}/bad%20name")
    assert response.status_code == 422
    assert response.json()["detail"] == "invalid file name"


def test_route_order_preserved(admin_with_store):  # noqa: F811
    client = admin_with_store.client
    response = client.get("/api/v1/indexer-definitions/alpha")
    assert response.status_code == 200
    assert response.json()["id"] == "alpha"
    assert response.json()["custom"] is False


def test_add_custom_from_url(admin_with_store):  # noqa: F811
    client = admin_with_store.client
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return httpx.Response(200, text=minimal_yaml("eta", "Eta"))

    client.app.dependency_overrides[get_definition_fetcher] = lambda: fake_fetch
    try:
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/eta.yml"})
        assert response.status_code == 201
        body = response.json()
        assert body["id"] == "eta"
        assert body["name"] == "Eta"
        assert calls == ["https://x.test/eta.yml"]
    finally:
        client.app.dependency_overrides.pop(get_definition_fetcher, None)


def test_url_stripped_before_fetch(admin_with_store):  # noqa: F811
    client = admin_with_store.client
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return httpx.Response(200, text=minimal_yaml("eta", "Eta"))

    client.app.dependency_overrides[get_definition_fetcher] = lambda: fake_fetch
    try:
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/eta.yml\n"})
        assert response.status_code == 201
        assert calls == ["https://x.test/eta.yml"]
    finally:
        client.app.dependency_overrides.pop(get_definition_fetcher, None)


def test_url_unparseable_real_fetcher(admin_with_store):  # noqa: F811
    """A URL httpx cannot parse is a 422, not a 500; nothing is dialed."""
    client = admin_with_store.client
    response = client.post(CUSTOM_BASE, json={"url": "https://x.test:bad/x"})
    assert response.status_code == 422
    assert response.json()["detail"] == "url: couldn't fetch (InvalidURL)"


def test_fetch_capped_bounds_memory():
    """The default fetcher reads at most MAX_CUSTOM_BYTES + 1 bytes."""
    body = b"a" * 3_000_000
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, content=body)
    )
    response = _fetch_capped("https://x.test/big.yml", transport=transport)
    assert response.status_code == 200
    assert len(response.content) == MAX_CUSTOM_BYTES + 1


def test_url_gzip_upstream(admin_with_store):  # noqa: F811
    """A gzip-compressing origin works: _fetch_capped returns decoded bytes."""
    client = admin_with_store.client
    body = minimal_yaml("eta", "Eta").encode()
    raw = gzip.compress(body)

    def handler(request):
        return httpx.Response(
            200,
            headers={"content-encoding": "gzip", "content-type": "application/x-yaml"},
            stream=httpx.ByteStream(raw),
        )

    client.app.dependency_overrides[get_definition_fetcher] = (
        lambda: lambda url: _fetch_capped(url, transport=httpx.MockTransport(handler))
    )
    try:
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/eta.yml"})
        assert response.status_code == 201
        assert response.json()["id"] == "eta"
    finally:
        client.app.dependency_overrides.pop(get_definition_fetcher, None)


def test_url_fetch_failures(admin_with_store):  # noqa: F811
    client = admin_with_store.client

    def not_found(url):
        return httpx.Response(404, text="nope")

    def refusing(url):
        raise httpx.ConnectError("x")

    def huge(url):
        return httpx.Response(200, text="a" * 1_000_001)

    try:
        client.app.dependency_overrides[get_definition_fetcher] = lambda: not_found
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/gone.yml"})
        assert response.status_code == 422
        assert response.json()["detail"] == "url: HTTP 404"

        client.app.dependency_overrides[get_definition_fetcher] = lambda: refusing
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/down.yml"})
        assert response.status_code == 422
        assert response.json()["detail"].startswith("url: couldn't fetch")

        client.app.dependency_overrides[get_definition_fetcher] = lambda: huge
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/big.yml"})
        assert response.status_code == 422
        assert response.json()["detail"] == "url: definition is too large"
    finally:
        client.app.dependency_overrides.pop(get_definition_fetcher, None)


def test_body_validation(admin_with_store):  # noqa: F811
    client = admin_with_store.client

    response = client.post(CUSTOM_BASE, json={"url": "ftp://x"})
    assert response.status_code == 422
    assert response.json()["detail"] == "url: must start with http:// or https://"

    response = client.post(CUSTOM_BASE, json={})
    assert response.status_code == 422
    assert response.json()["detail"] == "give either yaml or url"

    response = client.post(
        CUSTOM_BASE,
        json={"yaml": minimal_yaml("eta", "Eta"), "url": "https://x.test/eta.yml"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "give either yaml or url"

    response = client.post(CUSTOM_BASE, json={"url": "https://xn--.test/x.yml"})
    assert response.status_code == 422
    assert response.json()["detail"] == "url: couldn't fetch (IDNAError)"

    raw = b'{"url": "https://x.test/a.yml?q=\\ud800"}'
    response = client.post(
        CUSTOM_BASE, content=raw, headers={"content-type": "application/json"}
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "url: couldn't fetch (UnicodeEncodeError)"


def test_url_invalid_yaml(admin_with_store):  # noqa: F811
    client = admin_with_store.client

    def broken(url):
        return httpx.Response(200, text=": : :")

    client.app.dependency_overrides[get_definition_fetcher] = lambda: broken
    try:
        response = client.post(CUSTOM_BASE, json={"url": "https://x.test/bad.yml"})
        assert response.status_code == 422
        detail = response.json()["detail"]
        assert detail.startswith("custom definition:")
    finally:
        client.app.dependency_overrides.pop(get_definition_fetcher, None)


def test_manager_forbidden(client):
    client.app.include_router(router)
    login_as(client, Role.MANAGER, name="Manager")
    response = client.get(CUSTOM_BASE)
    assert response.status_code == 403


if __name__ == "__main__":
    pytest.main([__file__])
