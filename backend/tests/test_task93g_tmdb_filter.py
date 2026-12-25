"""Task 93g: filtered Discover calls, language merging and paging in the TMDB client."""

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.tmdb import (
    TmdbClient,
    TmdbError,
    TmdbErrorKind,
    client_from_settings,
)
from all_togetharr.metadata.ttl_cache import TtlCache
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import SettingsStore

API_KEY = "test-api-key-do-not-leak"
FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
MONETIZATION = "flatrate|free|ads|rent|buy"
FILTER_PARAMS = {
    "region", "watch_region", "with_watch_monetization_types", "with_original_language",
}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


def movie_item(tmdb_id, popularity, title=None):
    return {
        "id": tmdb_id,
        "title": title or f"Movie {tmdb_id}",
        "overview": "",
        "poster_path": None,
        "release_date": "2020-01-01",
        "popularity": popularity,
    }


def series_item(tmdb_id, popularity, name=None):
    return {
        "id": tmdb_id,
        "name": name or f"Series {tmdb_id}",
        "overview": "",
        "poster_path": None,
        "first_air_date": "2020-01-01",
        "popularity": popularity,
    }


def page_body(results, page=1, total_pages=1):
    return {"page": page, "total_pages": total_pages, "results": results}


class RecordingTmdb:
    """Serves the body returned by `respond(path, params)` and records requests.

    A None body is answered with TMDB's 404 error shape; an int is answered
    with that HTTP status code and a generic error body.
    """

    def __init__(self, respond):
        self.requests = []
        self._respond = respond

    def __call__(self, request):
        self.requests.append(request)
        body = self._respond(request.url.path, dict(request.url.params))
        if body is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        if isinstance(body, int):
            return httpx.Response(body, json={"status_message": "error"})
        return httpx.Response(200, json=body)

    def params(self, index=0):
        return dict(self.requests[index].url.params)

    def paths(self):
        return [request.url.path for request in self.requests]


def discover_responder(path, params):
    if path.endswith("/movie"):
        return page_body([movie_item(1, 1.0)])
    return page_body([series_item(2, 1.0)])


def fixture_responder(path, params):
    routes = {
        "/3/trending/all/week": "trending_all_week.json",
        "/3/movie/popular": "movie_popular.json",
        "/3/tv/popular": "tv_popular.json",
        "/3/movie/upcoming": "movie_upcoming.json",
        "/3/tv/on_the_air": "tv_on_the_air.json",
    }
    if path in routes:
        return fixture(routes[path])
    if path.startswith("/3/discover/"):
        return discover_responder(path, params)
    return None


def client_for(fake, **kwargs):
    return TmdbClient(API_KEY, transport=httpx.MockTransport(fake), **kwargs)


# ── No filter: exactly today's requests ─────────────────────────────


@pytest.mark.parametrize(
    ("call", "path"),
    [
        (lambda tmdb: tmdb.trending(), "/3/trending/all/week"),
        (lambda tmdb: tmdb.popular(TitleType.MOVIE), "/3/movie/popular"),
        (lambda tmdb: tmdb.popular(TitleType.SERIES), "/3/tv/popular"),
        (lambda tmdb: tmdb.upcoming_movies(), "/3/movie/upcoming"),
        (lambda tmdb: tmdb.on_the_air(), "/3/tv/on_the_air"),
    ],
)
def test_unfiltered_rows_keep_todays_endpoint_and_params(call, path):
    fake = RecordingTmdb(fixture_responder)
    with client_for(fake) as tmdb:
        call(tmdb)

    assert fake.paths() == [path]
    assert fake.params() == {"api_key": API_KEY, "language": "en-US", "page": "1"}


def test_unfiltered_genre_keeps_todays_params():
    fake = RecordingTmdb(fixture_responder)
    with client_for(fake) as tmdb:
        tmdb.discover_by_genre(TitleType.MOVIE, 28, page=2)

    assert fake.paths() == ["/3/discover/movie"]
    assert fake.params() == {
        "api_key": API_KEY,
        "language": "en-US",
        "with_genres": "28",
        "sort_by": "popularity.desc",
        "page": "2",
    }


# ── Region ──────────────────────────────────────────────────────────


def test_region_only_routes_every_row_through_discover():
    fake = RecordingTmdb(discover_responder)
    with client_for(fake, region="US") as tmdb:
        tmdb.trending()
        tmdb.popular(TitleType.MOVIE)
        tmdb.popular(TitleType.SERIES)
        tmdb.upcoming_movies()
        tmdb.on_the_air()
        tmdb.discover_by_genre(TitleType.MOVIE, 28)

    assert set(fake.paths()) == {"/3/discover/movie", "/3/discover/tv"}
    movie_params = [
        dict(r.url.params) for r in fake.requests if r.url.path == "/3/discover/movie"
    ]
    tv_params = [
        dict(r.url.params) for r in fake.requests if r.url.path == "/3/discover/tv"
    ]
    assert len(movie_params) == 4  # trending, popular, upcoming, genre
    assert len(tv_params) == 3  # trending, popular, on the air
    for params in movie_params:
        assert params["region"] == "US"
        assert params["include_adult"] == "false"
        assert "watch_region" not in params
        assert "with_watch_monetization_types" not in params
    for params in tv_params:
        assert params["watch_region"] == "US"
        assert params["with_watch_monetization_types"] == MONETIZATION
        assert params["include_adult"] == "false"
        assert "region" not in params


def test_upcoming_filtered_carries_the_release_window():
    fake = RecordingTmdb(discover_responder)
    before = datetime.now(UTC).date()
    with client_for(fake, region="US") as tmdb:
        tmdb.upcoming_movies(page=2)
    after = datetime.now(UTC).date()

    assert fake.paths() == ["/3/discover/movie"]
    params = fake.params()
    assert params["with_release_type"] == "2|3"
    assert params["include_video"] == "false"
    assert params["region"] == "US"
    assert params["page"] == "2"
    assert params["sort_by"] == "popularity.desc"
    start = date.fromisoformat(params["release_date.gte"])
    end = date.fromisoformat(params["release_date.lte"])
    assert start in (before, after)
    assert end == start + timedelta(days=30)


def test_on_the_air_filtered_carries_the_next_week_window():
    fake = RecordingTmdb(discover_responder)
    before = datetime.now(UTC).date()
    with client_for(fake, region="US") as tmdb:
        tmdb.on_the_air(page=2)
    after = datetime.now(UTC).date()

    assert fake.paths() == ["/3/discover/tv"]
    params = fake.params()
    assert params["watch_region"] == "US"
    assert params["page"] == "2"
    start = date.fromisoformat(params["air_date.gte"])
    end = date.fromisoformat(params["air_date.lte"])
    assert start in (before, after)
    assert end == start + timedelta(days=7)


# ── Languages ──────────────────────────────────────────────────────


def test_one_language_filters_every_row():
    fake = RecordingTmdb(discover_responder)
    with client_for(fake, languages=["fr"]) as tmdb:
        tmdb.trending()
        tmdb.popular(TitleType.MOVIE)
        tmdb.popular(TitleType.SERIES)
        tmdb.upcoming_movies()
        tmdb.on_the_air()
        tmdb.discover_by_genre(TitleType.MOVIE, 28)

    assert len(fake.requests) == 7
    for request in fake.requests:
        params = dict(request.url.params)
        assert params["with_original_language"] == "fr"
        assert "region" not in params
        assert "watch_region" not in params


def test_each_language_is_its_own_request():
    fake = RecordingTmdb(discover_responder)
    with client_for(fake, languages=["fr", "en"]) as tmdb:
        tmdb.popular(TitleType.MOVIE, page=2)

    assert fake.paths() == ["/3/discover/movie", "/3/discover/movie"]
    assert [fake.params(i)["with_original_language"] for i in (0, 1)] == ["fr", "en"]
    assert all(fake.params(i)["page"] == "2" for i in (0, 1))


def test_trending_with_both_filters_requests_each_stream_and_language():
    fake = RecordingTmdb(discover_responder)
    with client_for(fake, region="US", languages=["fr", "en"]) as tmdb:
        tmdb.trending()

    assert len(fake.requests) == 4  # 2 streams × 2 languages
    movie = [dict(r.url.params) for r in fake.requests if r.url.path == "/3/discover/movie"]
    tv = [dict(r.url.params) for r in fake.requests if r.url.path == "/3/discover/tv"]
    assert [p["with_original_language"] for p in movie] == ["fr", "en"]
    assert [p["with_original_language"] for p in tv] == ["fr", "en"]
    assert all(p["region"] == "US" for p in movie)
    assert all(p["watch_region"] == "US" for p in tv)


# ── Merging ────────────────────────────────────────────────────────


def test_merge_sorts_by_popularity_across_languages():
    def respond(path, params):
        if params.get("with_original_language") == "en":
            return page_body([movie_item(1, 10.0), movie_item(2, 30.0)])
        return page_body([movie_item(3, 20.0), movie_item(4, 5.0)])

    fake = RecordingTmdb(respond)
    with client_for(fake, languages=["en", "fr"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE)

    assert [item.tmdb_id for item in result.items] == [2, 3, 1, 4]
    assert result.page == 1


def test_total_pages_is_the_longest_stream():
    def respond(path, params):
        total = 1 if params.get("with_original_language") == "en" else 3
        return page_body([movie_item(1, 1.0)], total_pages=total)

    fake = RecordingTmdb(respond)
    with client_for(fake, languages=["en", "fr"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE)

    assert result.total_pages == 3


def test_duplicates_across_languages_keep_the_most_popular():
    def respond(path, params):
        popularity = 5.0 if params.get("with_original_language") == "en" else 9.0
        return page_body([movie_item(7, popularity)])

    fake = RecordingTmdb(respond)
    with client_for(fake, languages=["en", "fr"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE)

    assert [(item.tmdb_id, item.popularity) for item in result.items] == [(7, 9.0)]


def test_trending_keeps_movie_and_series_with_the_same_id():
    def respond(path, params):
        if path.endswith("/movie"):
            return page_body([movie_item(100, 5.0)])
        return page_body([series_item(100, 4.0)])

    fake = RecordingTmdb(respond)
    with client_for(fake, region="US") as tmdb:
        result = tmdb.trending()

    assert [(item.type, item.tmdb_id) for item in result.items] == [
        (TitleType.MOVIE, 100),
        (TitleType.SERIES, 100),
    ]


def test_equal_popularity_sorts_by_tmdb_id_then_type():
    def respond(path, params):
        if path.endswith("/movie"):
            return page_body([movie_item(5, 2.0), movie_item(3, 2.0)])
        return page_body([series_item(1, 2.0)])

    fake = RecordingTmdb(respond)
    with client_for(fake, region="US") as tmdb:
        result = tmdb.trending()

    assert [(item.tmdb_id, item.type) for item in result.items] == [
        (1, TitleType.SERIES),
        (3, TitleType.MOVIE),
        (5, TitleType.MOVIE),
    ]


@pytest.mark.parametrize("bad_popularity", [None, "8.5", True])
def test_missing_or_malformed_popularity_is_zero_and_sorts_last(bad_popularity):
    def respond(path, params):
        item = movie_item(9, 0.0)
        item["popularity"] = bad_popularity
        return page_body([item, movie_item(4, 1.0)])

    fake = RecordingTmdb(respond)
    with client_for(fake, languages=["en"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE, page=1)

    assert [item.tmdb_id for item in result.items] == [4, 9]
    assert result.items[1].popularity == 0.0


# ── Paging ────────────────────────────────────────────────────────


def test_pages_do_not_skip_or_repeat_titles():
    def respond(path, params):
        page = int(params["page"])
        if params.get("with_original_language") == "en":
            return page_body(
                [movie_item(page * 10 + 1, 10.0), movie_item(page * 10 + 2, 9.0)],
                page=page,
                total_pages=3,
            )
        if page <= 2:
            return page_body([movie_item(page * 10 + 3, 8.0)], page=page, total_pages=2)
        return page_body([], page=page, total_pages=2)

    fake = RecordingTmdb(respond)
    seen = []
    with client_for(fake, languages=["en", "fr"]) as tmdb:
        for page in (1, 2, 3):
            seen.extend(item.tmdb_id for item in tmdb.popular(TitleType.MOVIE, page).items)

    assert len(seen) == len(set(seen))
    assert set(seen) == {11, 12, 13, 21, 22, 23, 31, 32}


def test_a_404_past_one_streams_last_page_keeps_the_other_languages():
    def respond(path, params):
        if params.get("with_original_language") == "fr":
            return None  # 404 past its last page
        return page_body([movie_item(22, 1.0)], page=2, total_pages=3)

    fake = RecordingTmdb(respond)
    with client_for(fake, languages=["fr", "en"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE, page=2)

    assert [item.tmdb_id for item in result.items] == [22]
    assert result.page == 2
    assert result.total_pages == 3


def test_all_streams_past_their_last_page_return_an_empty_page():
    fake = RecordingTmdb(lambda path, params: None)
    with client_for(fake, region="US") as tmdb:
        result = tmdb.popular(TitleType.MOVIE, page=2)

    assert result.items == []
    assert result.page == 2
    assert result.total_pages == 2


def test_a_404_on_the_first_page_is_still_an_error():
    fake = RecordingTmdb(lambda path, params: None)
    with client_for(fake, region="US") as tmdb:
        with pytest.raises(TmdbError) as exc_info:
            tmdb.popular(TitleType.MOVIE)

    assert exc_info.value.kind is TmdbErrorKind.NOT_FOUND


def test_total_pages_is_clamped_to_the_500_page_cap():
    fake = RecordingTmdb(
        lambda path, params: page_body([movie_item(1, 1.0)], total_pages=700),
    )
    with client_for(fake, languages=["en"]) as tmdb:
        result = tmdb.popular(TitleType.MOVIE)

    assert result.total_pages == 500


def test_a_rate_limited_stream_fails_the_row_but_the_retry_only_repeats_it():
    attempts = []

    def respond(path, params):
        language = params.get("with_original_language")
        attempts.append(language)
        if language == "fr" and attempts.count("fr") == 1:
            return 429
        return page_body([movie_item(1 if language == "en" else 2, 1.0)])

    fake = RecordingTmdb(respond)
    cache = TtlCache(3600)
    with client_for(fake, languages=["en", "fr"], cache=cache) as tmdb:
        with pytest.raises(TmdbError) as exc_info:
            tmdb.popular(TitleType.MOVIE)
        assert exc_info.value.kind is TmdbErrorKind.RATE_LIMITED

        # All-or-nothing: the row raised, and only the successful
        # sub-request was cached -- never a partial row.
        assert len(cache._store) == 1
        (cached_page,) = [value for _, value in cache._store.values()]
        assert [item.tmdb_id for item in cached_page.items] == [1]
        # The API key is never part of a cache key.
        assert all(API_KEY not in repr(key) for key in cache._store)

        # The retry reuses "en" and repeats only the failed "fr" request.
        result = tmdb.popular(TitleType.MOVIE)

    assert [item.tmdb_id for item in result.items] == [1, 2]
    assert attempts == ["en", "fr", "fr"]


# ── Filters stay out of non-Discover calls ────────────────────────


def test_filters_do_not_leak_into_search_details_preview_images_or_genres():
    def respond(path, params):
        if path == "/3/search/movie":
            return fixture("search_movie.json")
        if path == "/3/movie/603":
            return fixture("movie_603.json")
        if path == "/3/movie/603/images":
            return {"posters": [], "backdrops": []}
        if path == "/3/genre/movie/list":
            return fixture("genre_movie_list.json")
        if path == "/3/list/42":
            return {"items": [{"media_type": "movie", "id": 603}], "total_pages": 1}
        return None

    fake = RecordingTmdb(respond)
    with client_for(fake, region="US", languages=["fr"]) as tmdb:
        tmdb.search("matrix", TitleType.MOVIE)
        tmdb.details(603, TitleType.MOVIE)
        tmdb.preview(603, TitleType.MOVIE)
        tmdb.images(603, TitleType.MOVIE)
        tmdb.genres(TitleType.MOVIE)
        tmdb.list_items(42)

    assert len(fake.requests) == 6
    for request in fake.requests:
        assert not FILTER_PARAMS & set(request.url.params)


# ── client_from_settings ─────────────────────────────────────────


@pytest.fixture
def store(settings, tmp_path):
    engine = create_db_engine(settings)
    run_migrations(engine)
    with sessionmaker(bind=engine)() as session:
        yield SettingsStore(session, SecretBox(load_or_create_key(tmp_path / "keys")))
    engine.dispose()


def test_client_from_settings_passes_the_filters(store):
    store.set("tmdb.api_key", API_KEY)
    store.set("tmdb.discover_region", "US")
    store.set("tmdb.discover_languages", ["fr", "en"])

    tmdb = client_from_settings(store)
    try:
        assert tmdb.discover_region == "US"
        assert tmdb.discover_languages == ("fr", "en")
    finally:
        tmdb.close()


def test_client_from_settings_defaults_to_no_filters(store):
    store.set("tmdb.api_key", API_KEY)

    tmdb = client_from_settings(store)
    try:
        assert tmdb.discover_region is None
        assert tmdb.discover_languages == ()
    finally:
        tmdb.close()


def test_client_from_settings_normalises_empty_values(store):
    store.set("tmdb.api_key", API_KEY)
    store.set("tmdb.discover_region", "")
    store.set("tmdb.discover_languages", [])

    tmdb = client_from_settings(store)
    try:
        assert tmdb.discover_region is None
        assert tmdb.discover_languages == ()
    finally:
        tmdb.close()


def test_client_from_settings_ignores_stored_languages_that_are_not_a_list():
    class Store:
        def get(self, key):
            return {
                "tmdb.api_key": API_KEY,
                "tmdb.discover_languages": "fr",
            }.get(key)

    tmdb = client_from_settings(Store())
    try:
        assert tmdb.discover_languages == ()
    finally:
        tmdb.close()
