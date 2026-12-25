"""Task 93a: parse origin_country in the TMDB client (details and preview)."""

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.tmdb import TmdbClient
from tests.test_task12_tmdb import FakeTmdb

MOVIE_PATH = "/3/movie/603"
SERIES_PATH = "/3/tv/1396"

_MISSING = object()


def _country_rewriter(path: str, country: object):
    """Handler that sets (or removes, when country is _MISSING) origin_country."""

    def handler(request):
        response = FakeTmdb()(request)
        if request.url.path == path and response.status_code == 200:
            body = response.json()
            if country is _MISSING:
                body.pop("origin_country", None)
            else:
                body["origin_country"] = country
            return httpx.Response(200, json=body)
        return response

    return handler


def _client(path: str, country: object) -> TmdbClient:
    return TmdbClient(
        "key", transport=httpx.MockTransport(_country_rewriter(path, country))
    )


def test_movie_details_use_the_first_country():
    with _client(MOVIE_PATH, ["US", "GB"]) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)

    assert details.origin_country == "US"


def test_series_details_parse_a_country():
    with _client(SERIES_PATH, ["GB"]) as tmdb:
        details = tmdb.details(1396, TitleType.SERIES)

    assert details.origin_country == "GB"


def test_country_is_upper_cased():
    with _client(MOVIE_PATH, ["us"]) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)

    assert details.origin_country == "US"


@pytest.mark.parametrize("raw", [[], _MISSING, "US", [3], [""], None, {}])
def test_malformed_details_country_is_none(raw):
    with _client(MOVIE_PATH, raw) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)

    assert details.origin_country is None


def test_movie_preview_parses_a_country():
    with _client(MOVIE_PATH, ["US"]) as tmdb:
        preview = tmdb.preview(603, TitleType.MOVIE)

    assert preview.origin_country == "US"


def test_series_preview_parses_a_country():
    with _client(SERIES_PATH, ["GB", "US"]) as tmdb:
        preview = tmdb.preview(1396, TitleType.SERIES)

    assert preview.origin_country == "GB"


@pytest.mark.parametrize("raw", [[], _MISSING, "US", [3], [""], None])
def test_malformed_preview_country_is_none(raw):
    with _client(SERIES_PATH, raw) as tmdb:
        preview = tmdb.preview(1396, TitleType.SERIES)

    assert preview.origin_country is None
