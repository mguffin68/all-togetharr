"""Task 90: PWA static asset headers, MIME types, and /m/* SPA fallback."""

import pytest
from fastapi.testclient import TestClient

from all_togetharr.main import create_app
from all_togetharr.platform.settings import Settings

INDEX = '<!doctype html><html><body><div id="root"></div></body></html>'
SW_SCRIPT = "self.addEventListener('fetch', () => {});"
MANIFEST = '{"name":"All-Togetharr","start_url":"/m/discover","scope":"/m/"}'
ASSET_JS = "console.log('bundle');"
ASSET_FONT = b"\x00\x01\x00\x00font"
ICON_PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def pwa_static_dir(tmp_path):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "icons").mkdir(parents=True)
    (root / "index.html").write_text(INDEX)
    (root / "sw.js").write_text(SW_SCRIPT)
    (root / "manifest.webmanifest").write_text(MANIFEST)
    (root / "favicon.svg").write_text("<svg/>")
    (root / "assets" / "index-abc123.js").write_text(ASSET_JS)
    (root / "assets" / "barlow-400.woff2").write_bytes(ASSET_FONT)
    (root / "icons" / "icon-192.png").write_bytes(ICON_PNG)
    (root / "icons" / "apple-touch-icon.png").write_bytes(ICON_PNG)
    (tmp_path / "secret.txt").write_text("do not serve")
    return root


@pytest.fixture
def pwa_client(tmp_path, pwa_static_dir):
    settings = Settings(
        config_dir=tmp_path / "config",
        data_dir=tmp_path / "data",
        static_dir=pwa_static_dir,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.mark.parametrize("path", ["/m", "/m/", "/m/discover", "/m/library", "/m/settings"])
def test_phone_routes_fall_back_to_index_no_cache(pwa_client, path):
    response = pwa_client.get(path)
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


def test_direct_index_html_is_no_cache(pwa_client):
    response = pwa_client.get("/index.html")
    assert response.status_code == 200
    assert response.text == INDEX
    assert response.headers["content-type"].startswith("text/html")
    assert response.headers["cache-control"] == "no-cache"


def test_service_worker_is_never_cached(pwa_client):
    response = pwa_client.get("/sw.js")
    assert response.status_code == 200
    assert response.text == SW_SCRIPT
    assert "javascript" in response.headers["content-type"]
    cache_control = response.headers["cache-control"]
    assert "no-cache" in cache_control
    assert "no-store" in cache_control
    assert "must-revalidate" in cache_control


def test_manifest_has_manifest_mime_and_no_cache(pwa_client):
    response = pwa_client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.text == MANIFEST
    assert response.headers["content-type"].startswith("application/manifest+json")
    assert response.headers["cache-control"] == "no-cache"


@pytest.mark.parametrize("path", ["/assets/index-abc123.js", "/assets/barlow-400.woff2"])
def test_hashed_assets_are_immutable(pwa_client, path):
    response = pwa_client.get(path)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize("path", ["/icons/icon-192.png", "/icons/apple-touch-icon.png"])
def test_icons_use_no_cache_revalidation(pwa_client, path):
    response = pwa_client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("image/png")
    assert response.headers["cache-control"] == "no-cache"


def test_other_top_level_file_served_without_override(pwa_client):
    response = pwa_client.get("/favicon.svg")
    assert response.status_code == 200
    assert response.text == "<svg/>"
    assert "cache-control" not in response.headers


@pytest.mark.parametrize(
    "path",
    [
        "/icons/missing.png",
        "/assets/missing.js",
        "/m/missing.js",
        "/other.webmanifest",
    ],
)
def test_missing_pwa_dotted_paths_are_404(pwa_client, path):
    response = pwa_client.get(path)
    assert response.status_code == 404
    assert response.text != INDEX


@pytest.mark.parametrize("path", ["/api", "/api/v1/nope"])
def test_api_paths_remain_json_404(pwa_client, path):
    response = pwa_client.get(path)
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_traversal_from_icons_blocked(pwa_client):
    response = pwa_client.get("/icons/%2e%2e/%2e%2e/secret.txt")
    assert response.status_code == 404
    assert "do not serve" not in response.text
