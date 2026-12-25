"""Tests for the Cardigann query-variable helpers (Phase 5, Task 115a)."""

import pytest

from all_togetharr.indexers.cardigann.search import build_query, select_mode

CAPS_TV = {"modes": {"search": {}, "tv-search": {"tvdbid": True, "imdbid": True}}}
CAPS_TV_HYPHEN = {"modes": {"search": {}, "tv-search": {"tvdb-id": True}}}
CAPS_TV_IMDB_ONLY = {"modes": {"search": {}, "tv-search": {"imdbid": True}}}
CAPS_TV_NO_IDS = {"modes": {"search": {}, "tv-search": {}}}
CAPS_MOVIE = {"modes": {"search": {}, "movie-search": {"imdbid": True, "tmdbid": True}}}
CAPS_MOVIE_TMDB_ONLY = {"modes": {"search": {}, "movie-search": {"tmdbid": True}}}
CAPS_SEARCH_ONLY = {"modes": {"search": {}}}


def test_build_query_tv_search() -> None:
    query = build_query(
        "tv-search",
        keywords="the matrix",
        categories=[5000, 5040],
        season=1,
        episode=2,
        tvdb_id=1234,
    )
    assert query == {
        "Type": "tvsearch",
        "Q": "the matrix",
        "Categories": "5000,5040",
        "Limit": "",
        "Offset": "",
        "Extended": "",
        "APIKey": "",
        "Genre": "",
        "Movie": "",
        "Year": "",
        "IMDBID": "",
        "IMDBIDShort": "",
        "TMDBID": "",
        "Series": "",
        "Ep": "2",
        "Season": "1",
        "TVDBID": "1234",
        "TVRageID": "",
        "TVMazeID": "",
        "TraktID": "",
        "DoubanID": "",
        "Episode": "S01E02",
        "Album": "",
        "Artist": "",
        "Label": "",
        "Track": "",
        "Author": "",
        "Title": "",
        "Publisher": "",
    }


def test_build_query_movie_search() -> None:
    query = build_query("movie-search", imdb_id="tt0133093", year=1999)
    assert query["Type"] == "moviesearch"
    assert query["IMDBID"] == "tt0133093"
    assert query["IMDBIDShort"] == "0133093"
    assert query["Year"] == "1999"


def test_build_query_movie_search_bare_imdb_number() -> None:
    query = build_query("movie-search", imdb_id="0133093")
    assert query["IMDBID"] == "tt0133093"
    assert query["IMDBIDShort"] == "0133093"


def test_build_query_plain_search_is_all_empty_but_type() -> None:
    query = build_query("search")
    assert query["Type"] == "search"
    assert all(value == "" for key, value in query.items() if key != "Type")


def test_build_query_every_value_is_a_string() -> None:
    query = build_query(
        "tv-search",
        keywords="show",
        categories=[5000],
        limit=100,
        offset=0,
        season=10,
        episode=3,
        tvdb_id=7,
        year=2020,
    )
    assert all(isinstance(value, str) for value in query.values())


def test_build_query_two_digit_season_and_episode_padding() -> None:
    query = build_query("tv-search", keywords="show", season=10, episode=11)
    assert query["Episode"] == "S10E11"
    assert query["Season"] == "10"
    assert query["Ep"] == "11"


def test_build_query_numeric_string_episode_is_a_number() -> None:
    query = build_query("tv-search", keywords="show", season=1, episode="2")
    assert query["Ep"] == "2"
    assert query["Episode"] == "S01E02"


def test_build_query_date_string_episode_without_season() -> None:
    query = build_query("tv-search", keywords="show", episode="2026-12-02")
    assert query["Episode"] == "2026-12-02"
    assert query["Ep"] == ""
    assert query["Season"] == ""


def test_build_query_categories_string_and_list_agree() -> None:
    from_string = build_query("tv-search", categories="5000,5040")
    from_list = build_query("tv-search", categories=[5000, 5040])
    assert from_string["Categories"] == from_list["Categories"] == "5000,5040"


def test_build_query_season_only_has_empty_episode() -> None:
    query = build_query("tv-search", keywords="show", season=1)
    assert query["Season"] == "1"
    assert query["Ep"] == ""
    assert query["Episode"] == ""


def test_select_series_with_tvdb() -> None:
    mode, params = select_mode(
        CAPS_TV,
        kind="series",
        tvdb_id=1234,
        keywords="show name",
        season=1,
        episode=2,
    )
    assert mode == "tv-search"
    query = build_query(mode, **params)
    assert query["TVDBID"] == "1234"
    assert query["Q"] == "show name"
    assert query["Episode"] == "S01E02"


def test_select_series_hyphenated_cap_param() -> None:
    mode, params = select_mode(
        CAPS_TV_HYPHEN,
        kind="series",
        tvdb_id=1234,
        keywords="show name",
    )
    assert mode == "tv-search"
    assert build_query(mode, **params)["TVDBID"] == "1234"


def test_select_series_falls_back_to_imdb() -> None:
    mode, params = select_mode(
        CAPS_TV_IMDB_ONLY,
        kind="series",
        tvdb_id=1234,
        imdb_id="tt0133093",
        keywords="show name",
        season=1,
        episode=2,
    )
    assert mode == "tv-search"
    query = build_query(mode, **params)
    assert query["IMDBID"] == "tt0133093"
    assert query["TVDBID"] == ""


def test_select_series_ids_not_advertised_still_tv_search_keywords() -> None:
    mode, params = select_mode(
        CAPS_TV_NO_IDS,
        kind="series",
        tvdb_id=1234,
        imdb_id="tt0133093",
        keywords="show name",
        season=1,
        episode=2,
    )
    assert mode == "tv-search"
    assert params == {"keywords": "show name", "season": 1, "episode": 2}
    query = build_query(mode, **params)
    assert query["TVDBID"] == ""
    assert query["IMDBID"] == ""


def test_select_series_keywords_when_tvdb_not_advertised() -> None:
    mode, params = select_mode(
        CAPS_TV_IMDB_ONLY,
        kind="series",
        tvdb_id=1234,
        keywords="show name",
        season=1,
        episode=2,
    )
    assert mode == "tv-search"
    assert params == {"keywords": "show name", "season": 1, "episode": 2}
    query = build_query(mode, **params)
    assert query["TVDBID"] == ""
    assert query["Q"] == "show name"


def test_select_series_prefers_tvdb_over_imdb() -> None:
    mode, params = select_mode(
        CAPS_TV,
        kind="series",
        tvdb_id=1234,
        imdb_id="tt0133093",
        keywords="show name",
    )
    assert mode == "tv-search"
    query = build_query(mode, **params)
    assert query["TVDBID"] == "1234"
    assert query["IMDBID"] == ""


def test_select_series_keywords_only_uses_tv_search() -> None:
    mode, params = select_mode(
        CAPS_TV,
        kind="series",
        keywords="show name",
        season=1,
        episode=2,
    )
    assert mode == "tv-search"
    assert params["keywords"] == "show name"
    assert build_query(mode, **params)["Episode"] == "S01E02"


def test_select_series_daily_with_tv_search() -> None:
    mode, params = select_mode(
        CAPS_TV,
        kind="series",
        tvdb_id=1234,
        keywords="daily show",
        air_date="2026-12-02",
    )
    assert mode == "tv-search"
    query = build_query(mode, **params)
    assert query["Episode"] == "2026/12/02"
    assert query["Season"] == ""


def test_select_series_daily_without_tv_search() -> None:
    mode, params = select_mode(
        CAPS_SEARCH_ONLY,
        kind="series",
        keywords="daily show",
        air_date="2026-12-02",
    )
    assert (mode, params) == ("search", {"keywords": "daily show 2026-12-02"})


def test_select_movie_prefers_imdb_over_tmdb() -> None:
    mode, params = select_mode(
        CAPS_MOVIE,
        kind="movie",
        imdb_id="tt0133093",
        tmdb_id=603,
        keywords="the matrix",
        year=1999,
    )
    assert mode == "movie-search"
    query = build_query(mode, **params)
    assert query["IMDBID"] == "tt0133093"
    assert query["TMDBID"] == ""


def test_select_movie_prefers_tmdb_over_keywords() -> None:
    mode, params = select_mode(
        CAPS_MOVIE_TMDB_ONLY,
        kind="movie",
        tmdb_id=603,
        keywords="the matrix",
        year=1999,
    )
    assert mode == "movie-search"
    assert build_query(mode, **params)["TMDBID"] == "603"


def test_select_movie_keywords_when_no_ids_usable() -> None:
    mode, params = select_mode(CAPS_MOVIE, kind="movie", keywords="the matrix")
    assert (mode, params) == ("movie-search", {"keywords": "the matrix"})


def test_select_movie_without_movie_search_appends_year() -> None:
    mode, params = select_mode(
        CAPS_SEARCH_ONLY,
        kind="movie",
        keywords="the matrix",
        year=1999,
    )
    assert (mode, params) == ("search", {"keywords": "the matrix 1999"})


def test_select_movie_without_movie_search_or_year_keeps_name() -> None:
    mode, params = select_mode(CAPS_SEARCH_ONLY, kind="movie", keywords="the matrix")
    assert (mode, params) == ("search", {"keywords": "the matrix"})


def test_select_basic_search() -> None:
    mode, params = select_mode(CAPS_SEARCH_ONLY, kind="search", keywords="linux iso")
    assert (mode, params) == ("search", {"keywords": "linux iso"})


def test_select_empty_keywords_and_no_ids_is_rss() -> None:
    assert select_mode(CAPS_TV, kind="series") == ("search", {})
    assert select_mode(CAPS_MOVIE, kind="movie") == ("search", {})
    assert select_mode(CAPS_SEARCH_ONLY, kind="search") == ("search", {})


def test_invalid_kind_raises() -> None:
    with pytest.raises(ValueError):
        select_mode(CAPS_SEARCH_ONLY, kind="music")
    with pytest.raises(ValueError):
        build_query("music-search")
