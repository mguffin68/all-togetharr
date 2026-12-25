"""Task 156a — series details carry a normalised series status."""

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.tmdb import series_status
from tests.test_task12_tmdb import (  # noqa: F401
    API_KEY,
    FIXTURES,
    ROUTES,
    FakeTmdb,
    client_for,
    fixture,
)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Returning Series", "continuing"),
        ("In Production", "continuing"),
        ("Planned", "upcoming"),
        ("Pilot", "upcoming"),
        ("Ended", "ended"),
        ("Canceled", "ended"),
        ("Cancelled", "ended"),
        ("  ended  ", "ended"),
        ("RETURNING SERIES", "continuing"),
        ("Rumored", None),
        ("", None),
        (None, None),
        (3, None),
        ("Released", None),
    ],
)
def test_series_status_map(raw: object, expected: str | None) -> None:
    assert series_status(raw) == expected


def test_series_details_carry_status() -> None:
    details = client_for(FakeTmdb()).details(1396, TitleType.SERIES)
    assert details.series_status == "ended"


def test_returning_series_is_continuing() -> None:
    fake = FakeTmdb()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/tv/1396":
            body = fixture("tv_1396.json")
            body["status"] = "Returning Series"
            return httpx.Response(200, json=body)
        return fake(request)

    details = client_for(handler).details(1396, TitleType.SERIES)
    assert details.series_status == "continuing"


def test_missing_status_is_none() -> None:
    fake = FakeTmdb()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/tv/1396":
            body = fixture("tv_1396.json")
            body.pop("status", None)
            return httpx.Response(200, json=body)
        return fake(request)

    details = client_for(handler).details(1396, TitleType.SERIES)
    assert details.series_status is None


def test_movie_details_have_no_series_status() -> None:
    fake = FakeTmdb()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/3/movie/603":
            body = fixture("movie_603.json")
            body["status"] = "Ended"
            return httpx.Response(200, json=body)
        return fake(request)

    details = client_for(handler).details(603, TitleType.MOVIE)
    assert details.series_status is None
