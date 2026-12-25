"""Task 93j: saving or resetting Display Language clears the Discover cache."""

import re

import httpx
import pytest

import all_togetharr.catalog.routes as catalog_routes
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
SETTINGS_URL = "/api/v1/settings"
LANGUAGE = "tmdb.language"


def login_as(client, role=Role.ADMIN, name="Mike"):
    with client.app.state.session_factory() as session:
        create_user(session, name, role, password=PASSWORD)
        session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


class RecordingTmdb:
    """Answers the Discover endpoints and records every TMDB request."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/3/genre/movie/list":
            return httpx.Response(200, json={"genres": [{"id": 28, "name": "Action"}]})
        if path == "/3/movie/603":
            return httpx.Response(200, json={
                "id": 603,
                "title": "The Matrix",
                "release_date": "1999-06-30",
                "overview": "",
                "poster_path": None,
            })
        return httpx.Response(200, json={
            "page": 1,
            "total_pages": 1,
            "results": [{
                "id": 1000,
                "title": "A movie",
                "overview": "",
                "poster_path": None,
                "release_date": "2020-01-01",
                "popularity": 1.0,
            }],
        })

    def languages(self):
        return [request.url.params.get("language") for request in self.requests]


@pytest.fixture(autouse=True)
def clear_discover_cache():
    DISCOVER_CACHE.clear()
    yield
    DISCOVER_CACHE.clear()


@pytest.fixture
def tmdb(monkeypatch):
    recorder = RecordingTmdb()

    def fake_client_from_settings(store, transport=None, base_url=None, cache=None):
        return TmdbClient(
            "key",
            store.get("tmdb.language") or "en-US",
            transport=httpx.MockTransport(recorder),
            region=store.get("tmdb.discover_region") or None,
            languages=tuple(store.get("tmdb.discover_languages") or ()),
        )

    monkeypatch.setattr(catalog_routes, "client_from_settings", fake_client_from_settings)
    return recorder


@pytest.fixture
def api(client):
    login_as(client)
    return client


def fetch_discover(api):
    """Fetch a row, the genre list and a preview, so each one is cached."""
    for url in (
        "/api/v1/discover/popular-movies",
        "/api/v1/discover/genres/movie",
        "/api/v1/discover/title/movie/603",
    ):
        assert api.get(url).status_code == 200


def save_language(api, value):
    return api.put(f"{SETTINGS_URL}/{LANGUAGE}", json={"value": value})


# --- Cache invalidation ---

def test_new_language_refetches_row_genres_and_preview(api, tmdb):
    fetch_discover(api)
    assert tmdb.languages() == ["en-US", "en-US", "en-US"]

    response = save_language(api, "fr-FR")

    assert response.status_code == 200
    fetch_discover(api)
    assert tmdb.languages() == ["en-US"] * 3 + ["fr-FR"] * 3


def test_deleting_the_language_refetches_with_the_default(api, tmdb):
    assert save_language(api, "fr-FR").status_code == 200
    fetch_discover(api)
    assert tmdb.languages() == ["fr-FR", "fr-FR", "fr-FR"]

    response = api.delete(f"{SETTINGS_URL}/{LANGUAGE}")

    assert response.status_code == 204
    fetch_discover(api)
    assert tmdb.languages() == ["fr-FR"] * 3 + ["en-US"] * 3


def test_rejected_language_keeps_the_value_and_the_cache(api, tmdb):
    fetch_discover(api)

    response = save_language(api, "english")

    assert response.status_code == 422
    assert api.get(f"{SETTINGS_URL}/{LANGUAGE}").json()["value"] == "en-US"
    fetch_discover(api)
    assert len(tmdb.requests) == 3


def test_saving_another_setting_keeps_the_discover_cache(api, tmdb):
    fetch_discover(api)

    response = api.put(
        f"{SETTINGS_URL}/indexers.rss_interval_minutes", json={"value": 30},
    )

    assert response.status_code == 200
    fetch_discover(api)
    assert len(tmdb.requests) == 3


# --- Validation ---

@pytest.mark.parametrize("value", ["en", "en-US", "fr", "pt-BR", "zh-CN"])
def test_valid_language_codes_are_saved(api, value):
    response = save_language(api, value)

    assert response.status_code == 200
    assert response.json()["value"] == value


@pytest.mark.parametrize(
    "value",
    ["EN", "en-us", "e", "english", "fr-FR-extra", "fr_", "", "fr-USA", "1n", "en_US"],
)
def test_invalid_language_codes_are_rejected(api, value):
    response = save_language(api, value)

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, str)
    if value:
        assert not _mentions(detail, value)


def _mentions(detail, value):
    """True when value appears in detail as a whole token, not inside a word."""
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", detail) is not None
