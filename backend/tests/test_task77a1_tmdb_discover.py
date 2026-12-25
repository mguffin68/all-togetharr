"""Task 77a1: TMDB discover calls and TTL cache."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.tmdb import (
    DiscoverPage,
    Genre,
    TmdbClient,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.metadata.ttl_cache import TtlCache

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
API_KEY = "test-api-key-do-not-leak"


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeDiscoverTmdb:
    """Replays fixtures for discover endpoints and records requests."""

    ROUTES = {
        "/3/trending/all/week": "trending_all_week.json",
        "/3/movie/popular": "movie_popular.json",
        "/3/tv/popular": "tv_popular.json",
        "/3/movie/upcoming": "movie_upcoming.json",
        "/3/tv/on_the_air": "tv_on_the_air.json",
        "/3/genre/movie/list": "genre_movie_list.json",
        "/3/genre/tv/list": "genre_tv_list.json",
        "/3/discover/movie": "discover_movie_genre_28.json",
        "/3/discover/tv": "discover_tv_genre_18.json",
    }

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        params = dict(request.url.params)
        name = self.ROUTES.get(path)
        if name is None:
            # Check discover with query params
            if path.startswith("/3/discover/"):
                genre_id = params.get("with_genres")
                sort_by = params.get("sort_by")
                if genre_id and sort_by:
                    if "movie" in path:
                        return httpx.Response(200, json=fixture("discover_movie_genre_28.json"))
                    return httpx.Response(200, json=fixture("discover_tv_genre_18.json"))
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))


def client_for(handler, **kwargs):
    return TmdbClient(API_KEY, transport=httpx.MockTransport(handler), **kwargs)


@pytest.fixture
def fake():
    return FakeDiscoverTmdb()


@pytest.fixture
def client(fake):
    with client_for(fake) as tmdb:
        yield tmdb


# ── Test 1: trending() ──────────────────────────────────────────────

def test_trending_returns_items(client):
    trending_data = fixture("trending_all_week.json")
    result = client.trending()
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(trending_data["results"])
    # Both MOVIE and SERIES types present
    types = {item.type for item in result.items}
    assert TitleType.MOVIE in types
    assert TitleType.SERIES in types
    # Each item's tmdb_id/name matches the fixture
    for item in result.items:
        if item.type is TitleType.MOVIE:
            fixture_item = next(
                r for r in trending_data["results"]
                if r["id"] == item.tmdb_id and r.get("media_type") == "movie"
            )
            assert item.name == fixture_item["title"]
        else:
            fixture_item = next(
                r for r in trending_data["results"]
                if r["id"] == item.tmdb_id and r.get("media_type") == "tv"
            )
            assert item.name == fixture_item["name"]


# ── Test 2: trending() skips person items ───────────────────────────

def test_trending_skips_person(fake):
    trending_data = fixture("trending_all_week.json")
    # Append a person item
    person_item = {
        "adult": False,
        "id": 999999,
        "media_type": "person",
        "name": "Fake Person",
        "overview": "",
        "poster_path": None,
    }
    trending_data["results"].append(person_item)
    trending_data["total_results"] = len(trending_data["results"])

    class PersonAwareFake(FakeDiscoverTmdb):
        def __call__(self, request):
            self.requests.append(request)
            return httpx.Response(200, json=trending_data)

    person_fake = PersonAwareFake()
    with client_for(person_fake) as tmdb:
        result = tmdb.trending()
    # Person item should be skipped
    person_ids = {item.tmdb_id for item in result.items}
    assert 999999 not in person_ids
    # Original items should still be present
    assert len(result.items) == len(trending_data["results"]) - 1


# ── Test 3: popular() ───────────────────────────────────────────────

def test_popular_movie(client):
    movie_pop = fixture("movie_popular.json")
    result = client.popular(TitleType.MOVIE)
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(movie_pop["results"])
    assert result.page == movie_pop["page"]
    assert result.total_pages == movie_pop["total_pages"]
    # First item should be Iron Man
    assert result.items[0].name == "Iron Man"
    assert result.items[0].type is TitleType.MOVIE


def test_popular_tv(client):
    tv_pop = fixture("tv_popular.json")
    result = client.popular(TitleType.SERIES)
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(tv_pop["results"])
    assert result.page == tv_pop["page"]
    assert result.total_pages == tv_pop["total_pages"]
    # First item should be New Girl
    assert result.items[0].name == "New Girl"
    assert result.items[0].type is TitleType.SERIES


# ── Test 4: upcoming_movies() and on_the_air() ──────────────────────

def test_upcoming_movies(client):
    movie_up = fixture("movie_upcoming.json")
    result = client.upcoming_movies()
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(movie_up["results"])
    assert result.page == movie_up["page"]
    assert result.total_pages == movie_up["total_pages"]
    assert result.items[0].type is TitleType.MOVIE


def test_on_the_air(client):
    tv_on = fixture("tv_on_the_air.json")
    result = client.on_the_air()
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(tv_on["results"])
    assert result.page == tv_on["page"]
    assert result.total_pages == tv_on["total_pages"]
    assert result.items[0].type is TitleType.SERIES


# ── Test 5: genres() ────────────────────────────────────────────────

def test_genres_movie(client):
    genre_m = fixture("genre_movie_list.json")
    result = client.genres(TitleType.MOVIE)
    assert isinstance(result, list)
    assert len(result) == 19
    assert all(isinstance(g, Genre) for g in result)
    assert result[0].id == genre_m["genres"][0]["id"]
    assert result[0].name == genre_m["genres"][0]["name"]


def test_genres_tv(client):
    genre_t = fixture("genre_tv_list.json")
    result = client.genres(TitleType.SERIES)
    assert isinstance(result, list)
    assert len(result) == 16
    assert all(isinstance(g, Genre) for g in result)
    assert result[0].id == genre_t["genres"][0]["id"]
    assert result[0].name == genre_t["genres"][0]["name"]


# ── Test 6: discover_by_genre() ─────────────────────────────────────

def test_discover_by_genre(client):
    disc_m = fixture("discover_movie_genre_28.json")
    result = client.discover_by_genre(TitleType.MOVIE, 28, page=2)
    assert isinstance(result, DiscoverPage)
    assert len(result.items) == len(disc_m["results"])
    assert result.page == disc_m["page"]
    assert result.total_pages == disc_m["total_pages"]
    assert result.items[0].type is TitleType.MOVIE


def test_discover_by_genre_query_params(fake):
    """Assert on the recorded request's query params for discover_by_genre."""
    with client_for(fake) as tmdb:
        tmdb.discover_by_genre(TitleType.MOVIE, 28, page=2)

    # Find the discover request
    discover_req = None
    for req in fake.requests:
        if req.url.path == "/3/discover/movie":
            discover_req = req
            break

    assert discover_req is not None
    params = dict(discover_req.url.params)
    assert params.get("with_genres") == "28"
    assert params.get("sort_by") == "popularity.desc"
    assert params.get("page") == "2"


# ── Test 7: Missing title field is skipped ──────────────────────────

def test_missing_title_skipped(fake):
    trending_data = fixture("trending_all_week.json")
    # Remove title from first item
    trending_data["results"][0].pop("title", None)

    class MissingTitleFake(FakeDiscoverTmdb):
        def __call__(self, request):
            self.requests.append(request)
            return httpx.Response(200, json=trending_data)

    missing_fake = MissingTitleFake()
    with client_for(missing_fake) as tmdb:
        result = tmdb.trending()

    # The first item (which had its title removed) should be skipped
    # The rest should still parse
    assert len(result.items) == len(trending_data["results"]) - 1


# ── Test 8: results not a list → BAD_RESPONSE ───────────────────────

def test_results_not_list():
    class BadListFake:
        def __call__(self, request):
            return httpx.Response(200, json={"page": 1, "total_pages": 1})

    with client_for(BadListFake()) as tmdb:
        with pytest.raises(TmdbError) as exc_info:
            tmdb.popular(TitleType.MOVIE)
        assert exc_info.value.kind == TmdbErrorKind.BAD_RESPONSE


# ── Test 9: 429 raises RATE_LIMITED ─────────────────────────────────

def test_429_raises_rate_limited():
    class RateLimitedFake:
        def __call__(self, request):
            return httpx.Response(429, json=fixture("error_429.json"))

    with client_for(RateLimitedFake()) as tmdb:
        with pytest.raises(TmdbError) as exc_info:
            tmdb.popular(TitleType.MOVIE)
        assert exc_info.value.kind == TmdbErrorKind.RATE_LIMITED


# ── Test 10: TtlCache ───────────────────────────────────────────────

def test_ttl_cache_set_get():
    def clock():
        return 0.0

    cache = TtlCache(ttl_seconds=60.0, clock=clock)
    cache.set("key1", "value1")
    assert cache.get("key1") == "value1"
    assert cache.get("key2") is None


def test_ttl_cache_expiry():
    current = 0.0

    def clock():
        return current

    cache = TtlCache(ttl_seconds=10.0, clock=clock)
    cache.set("key1", "value1")
    assert cache.get("key1") == "value1"
    # Advance past TTL
    current = 11.0
    assert cache.get("key1") is None


def test_ttl_cache_clear():
    cache = TtlCache(ttl_seconds=60.0)
    cache.set("key1", "value1")
    cache.set("key2", "value2")
    cache.clear()
    assert cache.get("key1") is None
    assert cache.get("key2") is None


# ── Test 11: API key never in error message ─────────────────────────

def test_api_key_not_in_error(fake):
    class BadResponseFake:
        def __call__(self, request):
            return httpx.Response(500)

    with client_for(BadResponseFake()) as tmdb:
        with pytest.raises(TmdbError) as exc_info:
            tmdb.popular(TitleType.MOVIE)
        error_msg = str(exc_info.value)
        assert API_KEY not in error_msg
