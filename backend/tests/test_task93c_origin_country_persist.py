"""Task 93c: store origin_country on add, and update it on series refresh."""

import httpx

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.catalog.series_refresh import refresh_series
from all_togetharr.catalog.service import add_title
from all_togetharr.metadata.tmdb import TmdbClient
from tests.test_task12_tmdb import FakeTmdb as AddFakeTmdb
from tests.test_task12_tmdb import client_for
from tests.test_task58a2_series_refresh import FakeTmdb as RefreshFakeTmdb
from tests.test_task58a2_series_refresh import fixture, store_title


def _country_rewriter(country, path, base=None):
    """Handler that sets (or removes, when country is None) origin_country."""
    base = base or AddFakeTmdb()

    def handler(request):
        response = base(request)
        if request.url.path == path and response.status_code == 200:
            body = response.json()
            if country is None:
                body.pop("origin_country", None)
            else:
                body["origin_country"] = country
            return httpx.Response(200, json=body)
        return response

    return handler


def test_add_movie_stores_country(session):
    title = add_title(
        session,
        client_for(_country_rewriter(["US"], "/3/movie/603")),
        603,
        TitleType.MOVIE,
    )
    session.commit()
    assert title.origin_country == "US"
    session.expire_all()
    assert session.get(Title, title.id).origin_country == "US"


def test_add_series_stores_country(session):
    title = add_title(
        session,
        client_for(_country_rewriter(["GB"], "/3/tv/1396")),
        1396,
        TitleType.SERIES,
    )
    session.commit()
    assert title.origin_country == "GB"


def test_add_movie_without_country_stores_null(session):
    title = add_title(
        session,
        client_for(_country_rewriter(None, "/3/movie/603")),
        603,
        TitleType.MOVIE,
    )
    session.commit()
    assert title.origin_country is None


def _refresh_handler(country):
    fake = RefreshFakeTmdb()

    def handler(request):
        if request.url.path == "/3/tv/1396":
            body = fixture("tv_1396.json")
            if country is None:
                body.pop("origin_country", None)
            else:
                body["origin_country"] = country
            return httpx.Response(200, json=body)
        return fake(request)

    return handler


def _refresh(session, country):
    with TmdbClient(
        "key", transport=httpx.MockTransport(_refresh_handler(country))
    ) as client:
        refresh_series(session, client)
    session.commit()


def test_refresh_sets_country(session):
    title = store_title(session)

    _refresh(session, ["US"])

    assert session.get(Title, title.id).origin_country == "US"


def test_refresh_updates_changed_country(session):
    title = store_title(session)
    title.origin_country = "GB"
    session.commit()

    _refresh(session, ["US"])

    assert session.get(Title, title.id).origin_country == "US"


def test_refresh_without_country_keeps_stored_one(session):
    title = store_title(session)
    title.origin_country = "US"
    session.commit()

    _refresh(session, None)

    assert session.get(Title, title.id).origin_country == "US"
