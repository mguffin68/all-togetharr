"""Task 93d: origin_country in the title and preview API responses."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakePreviewTmdb:
    """Serves a movie with a country and a series without one."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == "/3/movie/603":
            body = _fixture("movie_603.json")
            body["origin_country"] = ["US", "GB"]
            return httpx.Response(200, json=body)
        if request.url.path == "/3/tv/1396":
            body = _fixture("tv_1396.json")
            body.pop("origin_country", None)
            return httpx.Response(200, json=body)
        return httpx.Response(404, json=_fixture("error_404.json"))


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


def _store(session, **kwargs):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        name="The Matrix",
        status=TitleStatus.AVAILABLE,
        **kwargs,
    )
    session.add(title)
    session.commit()
    return title


def test_title_detail_includes_origin_country(api, session):
    login_as(api)
    title = _store(session, origin_country="US")

    response = api.get(f"/api/v1/titles/{title.id}")

    assert response.status_code == 200
    assert response.json()["origin_country"] == "US"


def test_title_list_includes_origin_country(api, session):
    login_as(api)
    _store(session, origin_country="GB")

    response = api.get("/api/v1/titles")

    assert response.status_code == 200
    assert response.json()["items"][0]["origin_country"] == "GB"


def test_unknown_origin_country_is_null(api, session):
    login_as(api)
    title = _store(session)

    assert api.get(f"/api/v1/titles/{title.id}").json()["origin_country"] is None
    assert api.get("/api/v1/titles").json()["items"][0]["origin_country"] is None


def test_preview_includes_origin_country_fresh_and_cached(api, fake):
    login_as(api)

    first = api.get("/api/v1/discover/title/movie/603")
    second = api.get("/api/v1/discover/title/movie/603")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["origin_country"] == "US"
    assert second.json()["origin_country"] == "US"  # served from the cache
    assert len(fake.requests) == 1


def test_preview_unknown_origin_country_is_null(api):
    login_as(api)

    response = api.get("/api/v1/discover/title/series/1396")

    assert response.status_code == 200
    assert response.json()["origin_country"] is None
