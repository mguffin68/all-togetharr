"""Task 77b1: Title preview endpoint for discover."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import SeasonSummary, TitlePreview, TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.requests.models import MediaRequest

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakePreviewTmdb:
    """Serves preview fixtures for /3/movie/{id} and /3/tv/{id}."""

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
            "/3/movie/603": "movie_603.json",
            "/3/tv/1396": "tv_1396.json",
        }
        if path in routes:
            return routes[path]
        return None


@pytest.fixture(autouse=True)
def clear_discover_cache():
    DISCOVER_CACHE.clear()
    yield
    DISCOVER_CACHE.clear()


@pytest.fixture
def fake():
    return FakePreviewTmdb()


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


# --- Test 1: Movie preview ---

def test_movie_preview(api):
    login_as(api)

    response = api.get("/api/v1/discover/title/movie/603")
    assert response.status_code == 200
    body = response.json()

    movie = _fixture("movie_603.json")
    assert body["tmdb_id"] == 603
    assert body["type"] == "movie"
    assert body["name"] == movie["title"]
    assert body["year"] == 1999
    assert body["overview"] == movie["overview"]
    assert body["poster_path"] == movie["poster_path"]
    assert body["seasons"] == []
    assert body["in_library"] is None
    assert body["requested"] is False


# --- Test 2: Series preview with seasons ---

def test_series_preview(api, tmdb):
    login_as(api)

    response = api.get("/api/v1/discover/title/series/1396")
    assert response.status_code == 200
    body = response.json()

    tv = _fixture("tv_1396.json")
    assert body["tmdb_id"] == 1396
    assert body["type"] == "series"
    assert body["name"] == tv["name"]
    assert body["year"] == 2008
    assert body["overview"] == tv["overview"]
    assert body["poster_path"] == tv["poster_path"]

    # Seasons match fixture, sorted by season_number
    seasons = body["seasons"]
    assert len(seasons) == len(tv["seasons"])
    for i, s in enumerate(sorted(tv["seasons"], key=lambda x: x["season_number"])):
        assert seasons[i]["season_number"] == s["season_number"]
        assert seasons[i]["episode_count"] == s["episode_count"]
        assert seasons[i]["name"] == s["name"]

    # Exactly ONE request to TMDB (no per-season calls)
    fake = tmdb._client._transport.handler
    assert len(fake.requests) == 1


# --- Test 3: in_library and requested flags ---

def test_preview_flags(api, session):
    login_as(api)

    # Add a Title for series 1396
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Breaking Bad",
        status=TitleStatus.AVAILABLE,
    )
    session.add(title)
    session.commit()

    # Add a MediaRequest for it
    other_user = create_user(session, "Other", Role.REQUESTER, password=PASSWORD)
    request = MediaRequest(user_id=other_user.id, title_id=title.id)
    session.add(request)
    session.commit()

    response = api.get("/api/v1/discover/title/series/1396")
    assert response.status_code == 200
    body = response.json()

    assert body["in_library"] is not None
    assert body["in_library"]["title_id"] == title.id
    assert body["in_library"]["stage"] == "available"
    assert body["requested"] is True


# --- Test 4: Cache behavior ---

def test_preview_cache(api, fake, session):
    login_as(api)

    # First call hits TMDB
    response = api.get("/api/v1/discover/title/movie/603")
    assert response.status_code == 200
    assert len(fake.requests) == 1

    # Second call uses cache
    response = api.get("/api/v1/discover/title/movie/603")
    assert response.status_code == 200
    assert len(fake.requests) == 1  # still 1

    # Add a Title after the first call
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        name="The Matrix",
        status=TitleStatus.AVAILABLE,
    )
    session.add(title)
    session.commit()

    # Third call: cache hit for preview, but flags computed fresh
    response = api.get("/api/v1/discover/title/movie/603")
    assert response.status_code == 200
    assert len(fake.requests) == 1  # still 1
    body = response.json()
    assert body["in_library"] is not None
    assert body["in_library"]["title_id"] == title.id


# --- Test 5: Unknown id returns 404 ---

def test_preview_not_found(api):
    login_as(api)

    response = api.get("/api/v1/discover/title/movie/424242")
    assert response.status_code == 404  # NOT_FOUND maps to 404

    # Not cached on error
    cache_entries = list(DISCOVER_CACHE._store.keys())
    assert ("title", "movie", 424242, "en-US") not in cache_entries


# --- Test 6: Validation errors ---

def test_preview_validation_tmdb_id(api):
    login_as(api)
    response = api.get("/api/v1/discover/title/movie/0")
    assert response.status_code == 422


def test_preview_logged_out(client):
    response = client.get("/api/v1/discover/title/movie/603")
    assert response.status_code == 401


# --- Test 7: Client unit test ---

def test_client_preview_movie():
    fake = FakePreviewTmdb()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        preview = tmdb_client.preview(603, TitleType.MOVIE)

    assert isinstance(preview, TitlePreview)
    assert preview.tmdb_id == 603
    assert preview.type == TitleType.MOVIE
    assert preview.name == "The Matrix"
    assert preview.year == 1999
    assert preview.seasons == []


def test_client_preview_series():
    fake = FakePreviewTmdb()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        preview = tmdb_client.preview(1396, TitleType.SERIES)

    assert isinstance(preview, TitlePreview)
    assert preview.tmdb_id == 1396
    assert preview.type == TitleType.SERIES
    assert preview.name == "Breaking Bad"

    # Seasons should match fixture
    tv = _fixture("tv_1396.json")
    sorted_seasons = sorted(tv["seasons"], key=lambda x: x["season_number"])
    assert len(preview.seasons) == len(sorted_seasons)
    for i, s in enumerate(preview.seasons):
        assert isinstance(s, SeasonSummary)
        assert s.season_number == sorted_seasons[i]["season_number"]
        assert s.episode_count == sorted_seasons[i]["episode_count"]
        assert s.name == sorted_seasons[i]["name"]


def test_client_preview_missing_episode_count():
    """A season entry without episode_count gives 0."""
    tv = _fixture("tv_1396.json")
    # Remove episode_count from first season
    tv["seasons"][0].pop("episode_count")

    class FakeNoEpCount:
        def __init__(self):
            self.requests = []

        def __call__(self, request):
            self.requests.append(request)
            return httpx.Response(200, json=tv)

    fake = FakeNoEpCount()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        preview = tmdb_client.preview(1396, TitleType.SERIES)

    # The season without episode_count should have 0
    season0 = [s for s in preview.seasons if s.season_number == 0][0]
    assert season0.episode_count == 0


def test_client_preview_not_found():
    """A 404 from TMDB raises TmdbError.NOT_FOUND."""
    from all_togetharr.metadata.tmdb import TmdbError, TmdbErrorKind

    class Fake404:
        def __call__(self, request):
            return httpx.Response(404, json=_fixture("error_404.json"))

    fake = Fake404()
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        with pytest.raises(TmdbError) as exc_info:
            tmdb_client.preview(99999, TitleType.MOVIE)
        assert exc_info.value.kind == TmdbErrorKind.NOT_FOUND
