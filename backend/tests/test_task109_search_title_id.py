"""Task 109: in-library search results carry the library title id."""

import json
from pathlib import Path

import httpx
import pytest
from sqlalchemy import event

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
SEARCH_URL = "/api/v1/search/metadata"
ROUTES = {
    "/3/search/movie": "search_movie.json",
    "/3/search/tv": "search_tv.json",
}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeTmdb:
    """Replays fixtures. Tests can set `response` to change behaviour."""

    def __init__(self):
        self.requests = []
        self.response = None

    def __call__(self, request):
        self.requests.append(request)
        if self.response is not None:
            return self.response
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))


@pytest.fixture
def fake():
    return FakeTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    """App client with TMDB replaced by the fake."""
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def store_title(session, tmdb_id, title_type, name="Stored"):
    title = Title(type=title_type, tmdb_id=tmdb_id, name=name)
    session.add(title)
    session.commit()
    session.refresh(title)
    return title


def test_in_library_result_carries_its_title_id(api, session):
    login_as(api)
    stored = store_title(session, 603, TitleType.MOVIE, "The Matrix")

    results = api.get(SEARCH_URL, params={"query": "matrix", "type": "movie"}).json()

    assert results[0]["in_library"] is True
    assert results[0]["title_id"] == stored.id


def test_non_library_result_carries_null_title_id(api):
    login_as(api)

    results = api.get(SEARCH_URL, params={"query": "matrix", "type": "movie"}).json()

    assert results[0]["in_library"] is False
    assert results[0]["title_id"] is None
    assert results[1]["in_library"] is False
    assert results[1]["title_id"] is None


def test_two_titles_sharing_a_name_resolve_to_their_own_ids(api, session):
    login_as(api)
    first = store_title(session, 603, TitleType.MOVIE, "The Matrix")
    second = store_title(session, 999001, TitleType.MOVIE, "The Matrix")

    results = api.get(SEARCH_URL, params={"query": "matrix", "type": "movie"}).json()

    by_tmdb_id = {item["tmdb_id"]: item for item in results}
    assert by_tmdb_id[603]["title_id"] == first.id
    assert by_tmdb_id[999001]["title_id"] == second.id
    assert first.id != second.id


def test_search_matching_movie_and_series_fills_both(api, session):
    login_as(api)
    movie = store_title(session, 603, TitleType.MOVIE, "The Matrix")
    series = store_title(session, 1396, TitleType.SERIES, "Breaking Bad")

    results = api.get(SEARCH_URL, params={"query": "x"}).json()

    by_tmdb_id = {item["tmdb_id"]: item for item in results}
    assert by_tmdb_id[603]["type"] == "movie"
    assert by_tmdb_id[603]["title_id"] == movie.id
    assert by_tmdb_id[1396]["type"] == "series"
    assert by_tmdb_id[1396]["title_id"] == series.id


def count_title_queries(api, url, params):
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if "FROM titles" in statement:
            statements.append(statement)

    engine = api.app.state.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert api.get(url, params=params).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len(statements)


def test_search_runs_one_query_per_type(api, session):
    login_as(api)
    store_title(session, 603, TitleType.MOVIE, "The Matrix")
    store_title(session, 1396, TitleType.SERIES, "Breaking Bad")

    # No type filter: one query per type (movie + series), not per result.
    assert count_title_queries(api, SEARCH_URL, {"query": "x"}) == 2

    # Type filter: one query for that type only.
    assert count_title_queries(api, SEARCH_URL, {"query": "x", "type": "movie"}) == 1
