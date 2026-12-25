"""Task 88: parse and expose vote_average on TMDB title previews."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.models import TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient, _parse_vote_average
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from tests.test_task12_tmdb import FakeTmdb

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
MOVIE_PATH = "/3/movie/603"
SERIES_PATH = "/3/tv/1396"
PASSWORD = "correct horse battery"

_MISSING = object()


def _fixture(name: str):
    return json.loads((FIXTURES / name).read_text())


def _rating_rewriter(path: str, rating: object):
    def handler(request):
        response = FakeTmdb()(request)
        if request.url.path == path and response.status_code == 200:
            body = response.json()
            if rating is _MISSING:
                body.pop("vote_average", None)
            else:
                body["vote_average"] = rating
            return httpx.Response(200, json=body)
        return response

    return handler


def _client(path: str, rating: object) -> TmdbClient:
    return TmdbClient(
        "key", transport=httpx.MockTransport(_rating_rewriter(path, rating))
    )


class FakePreviewRatingTmdb:
    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == MOVIE_PATH:
            body = _fixture("movie_603.json")
            body["vote_average"] = 7.8
            return httpx.Response(200, json=body)
        if request.url.path == SERIES_PATH:
            body = _fixture("tv_1396.json")
            body["vote_average"] = 0
            return httpx.Response(200, json=body)
        return httpx.Response(404, json=_fixture("error_404.json"))


@pytest.fixture(autouse=True)
def clear_discover_cache():
    DISCOVER_CACHE.clear()
    yield
    DISCOVER_CACHE.clear()


@pytest.fixture
def fake():
    return FakePreviewRatingTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    client.app.dependency_overrides[discover_get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


def login_as(client, role=Role.VIEWER, name="Viewer"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (7.8, 7.8),
        (8, 8.0),
        (0, None),
        (0.0, None),
        (-1.5, None),
        (True, None),
        (False, None),
        ("7.8", None),
        (None, None),
        (float("nan"), None),
        (float("inf"), None),
        (float("-inf"), None),
    ],
)
def test_parse_vote_average(raw, expected):
    assert _parse_vote_average(raw) == expected


def test_movie_preview_parses_vote_average():
    with _client(MOVIE_PATH, 7.8) as tmdb:
        preview = tmdb.preview(603, TitleType.MOVIE)

    assert preview.vote_average == 7.8


def test_series_preview_parses_vote_average():
    with _client(SERIES_PATH, 9) as tmdb:
        preview = tmdb.preview(1396, TitleType.SERIES)

    assert preview.vote_average == 9.0


@pytest.mark.parametrize("raw", [0, 0.0, -2, True, "8.1", None, _MISSING])
def test_preview_invalid_or_missing_vote_average_is_none(raw):
    with _client(MOVIE_PATH, raw) as tmdb:
        preview = tmdb.preview(603, TitleType.MOVIE)

    assert preview.vote_average is None


def test_preview_api_includes_vote_average_fresh_and_cached(api, fake):
    login_as(api)

    first = api.get("/api/v1/discover/title/movie/603")
    second = api.get("/api/v1/discover/title/movie/603")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["vote_average"] == 7.8
    assert second.json()["vote_average"] == 7.8
    assert len(fake.requests) == 1


def test_preview_api_zero_vote_average_is_null_fresh_and_cached(api, fake):
    login_as(api)

    first = api.get("/api/v1/discover/title/series/1396")
    second = api.get("/api/v1/discover/title/series/1396")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["vote_average"] is None
    assert second.json()["vote_average"] is None
    assert len(fake.requests) == 1
