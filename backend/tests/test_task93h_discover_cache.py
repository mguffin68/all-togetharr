"""Task 93h: Discover cache keys include the region and language filters."""

import threading

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    DiscoverRow,
    discover_row,
)
from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import SettingsStore

PASSWORD = "correct horse battery"


def login_as(client, role=Role.VIEWER, name="Viewer"):
    with client.app.state.session_factory() as session:
        create_user(session, name, role, password=PASSWORD)
        session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def movie_item(label):
    return {
        "id": 1000,
        "title": f"{label} movie",
        "overview": "",
        "poster_path": None,
        "release_date": "2020-01-01",
        "popularity": 1.0,
    }


def series_item(label):
    return {
        "id": 1000,
        "name": f"{label} series",
        "overview": "",
        "poster_path": None,
        "first_air_date": "2020-01-01",
        "popularity": 1.0,
    }


def page_body(item):
    return {"page": 1, "total_pages": 1, "results": [item]}


class LabelledTmdb:
    """Answers Discover calls with items named after this fake's label."""

    def __init__(self, label):
        self.label = label
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path.startswith("/3/discover/movie") or path == "/3/movie/popular":
            return httpx.Response(200, json=page_body(movie_item(self.label)))
        if path.startswith("/3/discover/tv") or path == "/3/tv/popular":
            return httpx.Response(200, json=page_body(series_item(self.label)))
        if path == "/3/movie/603":
            return httpx.Response(200, json={
                "id": 603,
                "title": "The Matrix",
                "release_date": "1999-06-30",
                "overview": "",
                "poster_path": None,
            })
        if path == "/3/genre/movie/list":
            return httpx.Response(200, json={"genres": [{"id": 28, "name": "Action"}]})
        return httpx.Response(404, json={"status_message": "not found"})


def tmdb_with(label, **filters):
    fake = LabelledTmdb(label)
    client = TmdbClient("key", transport=httpx.MockTransport(fake), **filters)
    return client, fake


def use_tmdb(api, tmdb):
    api.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    api.app.dependency_overrides[discover_get_tmdb_client] = lambda: tmdb


@pytest.fixture(autouse=True)
def clear_discover_cache():
    DISCOVER_CACHE.clear()
    yield
    DISCOVER_CACHE.clear()


@pytest.fixture
def api(client):
    login_as(client)
    yield client
    client.app.dependency_overrides.clear()


# --- Row keys ---

def test_row_cache_separates_languages(api):
    a, fake_a = tmdb_with("A", region="US", languages=("fr",))
    b, fake_b = tmdb_with("B", region="US", languages=("en",))

    use_tmdb(api, a)
    first = api.get("/api/v1/discover/popular-movies").json()
    use_tmdb(api, b)
    second = api.get("/api/v1/discover/popular-movies").json()
    use_tmdb(api, a)
    again = api.get("/api/v1/discover/popular-movies").json()

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 1
    assert first["items"][0]["name"] == "A movie"
    assert second["items"][0]["name"] == "B movie"
    assert again["items"][0]["name"] == "A movie"


def test_row_cache_separates_region(api):
    a, fake_a = tmdb_with("A", region="US")
    b, fake_b = tmdb_with("B", region="GB")

    use_tmdb(api, a)
    api.get("/api/v1/discover/popular-movies")
    use_tmdb(api, b)
    api.get("/api/v1/discover/popular-movies")

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 1


def test_row_cache_is_shared_for_the_same_filters(api):
    a, fake_a = tmdb_with("A", region="US", languages=("fr",))
    b, fake_b = tmdb_with("B", region="US", languages=("fr",))

    use_tmdb(api, a)
    first = api.get("/api/v1/discover/popular-movies").json()
    use_tmdb(api, b)
    second = api.get("/api/v1/discover/popular-movies").json()

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 0
    assert second["items"][0]["name"] == first["items"][0]["name"] == "A movie"


def test_unfiltered_row_keeps_todays_key(api):
    a, fake_a = tmdb_with("A")
    b, fake_b = tmdb_with("B")

    use_tmdb(api, a)
    api.get("/api/v1/discover/popular-movies")
    use_tmdb(api, b)
    api.get("/api/v1/discover/popular-movies")

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 0


def test_row_cache_key_shape(api):
    a, _ = tmdb_with("A", region="US", languages=("fr", "en"))
    use_tmdb(api, a)

    api.get("/api/v1/discover/popular-movies", params={"page": 2})

    assert ("row", "popular-movies", 2, "en-US", "US", ("fr", "en")) in DISCOVER_CACHE._store


# --- Genre keys ---

def test_genre_cache_separates_filters(api):
    a, fake_a = tmdb_with("A", region="US", languages=("fr",))
    b, fake_b = tmdb_with("B", region="US", languages=("en",))

    use_tmdb(api, a)
    first = api.get("/api/v1/discover/genre/movie/28").json()
    use_tmdb(api, b)
    second = api.get("/api/v1/discover/genre/movie/28").json()

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 1
    assert first["items"][0]["name"] == "A movie"
    assert second["items"][0]["name"] == "B movie"
    assert ("genre", "movie", 28, 1, "en-US", "US", ("fr",)) in DISCOVER_CACHE._store


# --- Keys that do not depend on the filters ---

def test_preview_cache_ignores_filters(api):
    a, fake_a = tmdb_with("A", region="US")
    b, fake_b = tmdb_with("B", region="GB")

    use_tmdb(api, a)
    first = api.get("/api/v1/discover/title/movie/603").json()
    use_tmdb(api, b)
    second = api.get("/api/v1/discover/title/movie/603").json()

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 0
    assert first["name"] == second["name"] == "The Matrix"


def test_genres_cache_ignores_filters(api):
    a, fake_a = tmdb_with("A", region="US")
    b, fake_b = tmdb_with("B", region="GB")

    use_tmdb(api, a)
    api.get("/api/v1/discover/genres/movie")
    use_tmdb(api, b)
    api.get("/api/v1/discover/genres/movie")

    assert len(fake_a.requests) == 1
    assert len(fake_b.requests) == 0


# --- Display language ---


class SlowTmdb:
    """Answers a Discover call, but holds it until the test releases it."""

    def __init__(self, label):
        self.label = label
        self.requests = []
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, request):
        self.requests.append(request)
        self.started.set()
        self.release.wait(timeout=5)
        if request.url.path == "/3/movie/popular":
            return httpx.Response(200, json=page_body(movie_item(self.label)))
        return httpx.Response(404, json={"status_message": "not found"})


def test_a_request_in_flight_when_the_language_changes_stores_under_its_own_language(api):
    """A cache clear cannot stop an in-flight set, so the key carries the language."""
    DISCOVER_CACHE.clear()
    slow = SlowTmdb("English")
    old = TmdbClient("key", language="en-US", transport=httpx.MockTransport(slow))
    fresh = LabelledTmdb("French")
    new = TmdbClient("key", language="fr-FR", transport=httpx.MockTransport(fresh))

    result = {}

    def fetch():
        with api.app.state.session_factory() as session:
            result["page"] = discover_row(
                tmdb=old, db=session, row=DiscoverRow.popular_movies, page=1,
            )

    thread = threading.Thread(target=fetch)
    thread.start()
    try:
        assert slow.started.wait(timeout=5)
        # Saving Display Language writes it and then clears the Discover cache.
        with api.app.state.session_factory() as session:
            SettingsStore(session, api.app.state.secret_box).set(
                "tmdb.language", "fr-FR",
            )
            session.commit()
        DISCOVER_CACHE.clear()
    finally:
        slow.release.set()
        thread.join(timeout=5)
    assert not thread.is_alive()
    assert result["page"].items[0].name == "English movie"

    # The request that was in flight stored its page under en-US only...
    assert ("row", "popular-movies", 1, "en-US", None, ()) in DISCOVER_CACHE._store
    # ...so the next request in fr-FR asks TMDB again instead of serving it.
    with api.app.state.session_factory() as session:
        page = discover_row(
            tmdb=new, db=session, row=DiscoverRow.popular_movies, page=1,
        )
    assert len(fresh.requests) == 1
    assert page.items[0].name == "French movie"
