"""Task 77a2: Discover API routes tests."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    DiscoverRow,
)
from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.requests.models import MediaRequest

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeDiscoverTmdb:
    """Replays fixtures for discover routes. Tests can mutate `before_reply`."""

    def __init__(self):
        self.requests = []
        self.before_reply = None
        self.error_status = None
        self.error_body = None

    def __call__(self, request):
        self.requests.append(request)
        if self.before_reply is not None:
            self.before_reply(request)
        if self.error_status is not None:
            status = self.error_status
            body = self.error_body
            self.error_status = None
            self.error_body = None
            return httpx.Response(status, json=body)
        name = self._route(request.url.path)
        if name is None:
            return httpx.Response(404, json=_fixture("error_404.json"))
        return httpx.Response(200, json=_fixture(name))

    @staticmethod
    def _route(path: str) -> str | None:
        routes = {
            "/3/trending/all/week": "trending_all_week.json",
            "/3/movie/popular": "movie_popular.json",
            "/3/tv/popular": "tv_popular.json",
            "/3/movie/upcoming": "movie_upcoming.json",
            "/3/tv/on_the_air": "tv_on_the_air.json",
            "/3/genre/movie/list": "genre_movie_list.json",
            "/3/genre/tv/list": "genre_tv_list.json",
        }
        if path in routes:
            return routes[path]
        # /3/discover/movie?with_genres=28&page=2
        if path.startswith("/3/discover/movie"):
            return "discover_movie_genre_28.json"
        if path.startswith("/3/discover/tv"):
            return "discover_tv_genre_18.json"
        return None


@pytest.fixture(autouse=True)
def clear_discover_cache():
    DISCOVER_CACHE.clear()
    yield
    DISCOVER_CACHE.clear()


@pytest.fixture
def fake():
    return FakeDiscoverTmdb()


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


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def login_as(client, role=Role.VIEWER, name="Viewer"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


# --- Test 1: Each row returns 200 with correct page info ---

def test_each_row_returns_200(api, session):
    login_as(api)

    row_fixture = {
        DiscoverRow.trending: "trending_all_week.json",
        DiscoverRow.popular_movies: "movie_popular.json",
        DiscoverRow.popular_series: "tv_popular.json",
        DiscoverRow.upcoming_movies: "movie_upcoming.json",
        DiscoverRow.on_the_air: "tv_on_the_air.json",
    }

    for row, fname in row_fixture.items():
        data = _fixture(fname)
        url = f"/api/v1/discover/{row}"
        response = api.get(url)
        assert response.status_code == 200, f"{row}: {response.text}"
        body = response.json()
        assert body["page"] == data["page"]
        assert body["total_pages"] == data["total_pages"]
        assert body["items"][0]["tmdb_id"] == data["results"][0]["id"]
        first = data["results"][0]
        assert body["items"][0]["name"] == (first.get("title") or first.get("name"))


# --- Test 2: Logged out gives 401 ---

def test_logged_out_returns_401(api):
    response = api.get("/api/v1/discover/trending")
    assert response.status_code == 401


# --- Test 3: in_library flag ---

def test_in_library_flag(api, session):
    login_as(api)

    # Add a Title for the first movie_popular item
    mp = _fixture("movie_popular.json")
    first_tmdb_id = mp["results"][0]["id"]
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=first_tmdb_id,
        name=mp["results"][0]["title"],
        status=TitleStatus.DOWNLOADING,
    )
    session.add(title)
    session.commit()

    # Also add a SERIES title with the same tmdb_id (should NOT affect movie)
    series_title = Title(
        type=TitleType.SERIES,
        tmdb_id=first_tmdb_id,
        name="Same ID Series",
        status=TitleStatus.DOWNLOADING,
    )
    session.add(series_title)
    session.commit()

    response = api.get("/api/v1/discover/popular-movies")
    assert response.status_code == 200
    body = response.json()

    # First item should show in_library
    assert body["items"][0]["in_library"] is not None
    assert body["items"][0]["in_library"]["stage"] == "downloading"

    # Second item should NOT be in library
    assert body["items"][1]["in_library"] is None


# --- Test 4: requested flag ---

def test_requested_flag(api, session):
    login_as(api)

    mp = _fixture("movie_popular.json")
    first_tmdb_id = mp["results"][0]["id"]
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=first_tmdb_id,
        name=mp["results"][0]["title"],
        status=TitleStatus.DOWNLOADING,
    )
    session.add(title)
    session.commit()

    # Add a MediaRequest by another user
    other_user = create_user(session, "Other", Role.REQUESTER, password=PASSWORD)
    request = MediaRequest(user_id=other_user.id, title_id=title.id)
    session.add(request)
    session.commit()

    response = api.get("/api/v1/discover/popular-movies")
    assert response.status_code == 200
    body = response.json()

    assert body["items"][0]["requested"] is True
    assert body["items"][1]["requested"] is False


# --- Test 5: Cache behavior ---

def test_cache_behavior(api, fake):
    login_as(api)

    # First call should hit TMDB
    response = api.get("/api/v1/discover/trending")
    assert response.status_code == 200
    assert len(fake.requests) == 1

    # Second call should use cache (no new TMDB request)
    response = api.get("/api/v1/discover/trending")
    assert response.status_code == 200
    assert len(fake.requests) == 1

    # page=2 should make a new request
    response = api.get("/api/v1/discover/trending", params={"page": 2})
    assert response.status_code == 200
    assert len(fake.requests) == 2

    # Clear cache and call again
    DISCOVER_CACHE.clear()
    response = api.get("/api/v1/discover/trending")
    assert response.status_code == 200
    assert len(fake.requests) == 3


# --- Test 6: Flags are not cached ---

def test_flags_not_cached(api, fake, session):
    login_as(api)

    mp = _fixture("movie_popular.json")
    first_tmdb_id = mp["results"][0]["id"]

    # First call - no title in library
    response = api.get("/api/v1/discover/popular-movies")
    assert response.status_code == 200
    assert response.json()["items"][0]["in_library"] is None
    assert len(fake.requests) == 1

    # Add a Title after the first call
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=first_tmdb_id,
        name=mp["results"][0]["title"],
        status=TitleStatus.DOWNLOADING,
    )
    session.add(title)
    session.commit()

    # Second call - cache hit, no new TMDB request, but flags computed fresh
    response = api.get("/api/v1/discover/popular-movies")
    assert response.status_code == 200
    assert len(fake.requests) == 1  # still 1, cache hit
    body = response.json()
    assert body["items"][0]["in_library"] is not None
    assert body["items"][0]["in_library"]["stage"] == "downloading"


# --- Test 7: Genres ---

def test_genres(api):
    login_as(api)

    response = api.get("/api/v1/discover/genres/movie")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 19  # genre_movie_list.json has 19 genres

    response = api.get("/api/v1/discover/genres/series")
    assert response.status_code == 200
    body = response.json()
    assert len(body) == 16  # genre_tv_list.json has 16 genres


# --- Test 8: Discover by genre ---

def test_discover_by_genre(api, fake):
    login_as(api)

    response = api.get("/api/v1/discover/genre/movie/28", params={"page": 2})
    assert response.status_code == 200

    # Check that the request went to TMDB with correct params
    discover_req = [r for r in fake.requests if "/3/discover/movie" in r.url.path][0]
    params = dict(discover_req.url.params)
    assert params["with_genres"] == "28"
    assert params["page"] == "2"

    body = response.json()
    data = _fixture("discover_movie_genre_28.json")
    assert body["page"] == data["page"]


# --- Test 9: Validation errors ---

def test_validation_errors(api):
    login_as(api)

    # Unknown row
    response = api.get("/api/v1/discover/nope")
    assert response.status_code == 422

    # page=0
    response = api.get("/api/v1/discover/trending", params={"page": 0})
    assert response.status_code == 422

    # page=501
    response = api.get("/api/v1/discover/trending", params={"page": 501})
    assert response.status_code == 422

    # genre_id=0
    response = api.get("/api/v1/discover/genre/movie/0")
    assert response.status_code == 422


# --- Test 10: TMDB 401 error ---

def test_tmdb_401(api, fake, session):
    login_as(api)

    # Serve a 401 error for trending
    fake.error_status = 401
    fake.error_body = _fixture("error_401.json")

    response = api.get("/api/v1/discover/trending")
    assert response.status_code == 502  # tmdb_error_handler maps UNAUTHORIZED to 502

    # Nothing was cached on error
    assert len(DISCOVER_CACHE._store) == 0

    # Second call should hit TMDB again
    fake.error_status = 401
    fake.error_body = _fixture("error_401.json")
    response2 = api.get("/api/v1/discover/trending")
    assert response2.status_code == 502
