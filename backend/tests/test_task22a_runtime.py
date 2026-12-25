"""Task 22a: Store movie runtime."""

import json
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import inspect

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient, _parse_runtime
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
MOVIE_FIXTURE = json.loads((FIXTURES / "movie_603.json").read_text())
MOVIE_RUNTIME = MOVIE_FIXTURE["runtime"]
PASSWORD = "correct horse battery"


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def tmdb_reply(request):
    if request.url.path == "/3/movie/603":
        return httpx.Response(200, json=MOVIE_FIXTURE)
    return httpx.Response(404, json=json.loads((FIXTURES / "error_404.json").read_text()))


@pytest.fixture
def adder(admin):
    with TmdbClient("key", transport=httpx.MockTransport(tmdb_reply)) as tmdb:
        admin.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        yield admin
        admin.app.dependency_overrides.clear()


def add_movie(api, **extra):
    return api.post("/api/v1/titles", json={"tmdb_id": 603, "type": "movie", **extra})


# --- _parse_runtime tests --------------------------------------------------------


def test_parse_runtime_returns_int_for_valid_value():
    assert _parse_runtime(136) == 136


def test_parse_runtime_returns_none_for_zero():
    assert _parse_runtime(0) is None


def test_parse_runtime_returns_none_for_negative():
    assert _parse_runtime(-1) is None


def test_parse_runtime_returns_none_for_none():
    assert _parse_runtime(None) is None


def test_parse_runtime_returns_none_for_string():
    assert _parse_runtime("120") is None


def test_parse_runtime_returns_none_for_bool():
    assert _parse_runtime(True) is None
    assert _parse_runtime(False) is None


def test_parse_runtime_returns_none_for_float():
    assert _parse_runtime(120.5) is None


# --- TitleDetails parsing from fixture --------------------------------------------


def test_parse_movie_603_runtime_from_fixture():
    """The fixture movie_603.json has runtime: 136."""
    with TmdbClient("key", transport=httpx.MockTransport(tmdb_reply)) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)
    assert details.runtime_minutes == 136


def test_parse_tv_details_runtime_is_none():
    """TV details should always have runtime_minutes=None."""
    tv_fixture = json.loads((FIXTURES / "tv_1396.json").read_text())

    def tv_reply(request):
        if "/3/tv/1396" in request.url.path and "/season/" not in request.url.path:
            return httpx.Response(200, json=tv_fixture)
        if "/season/" in request.url.path:
            season_num = request.url.path.split("/")[-1]
            return httpx.Response(200, json=json.loads(
                (FIXTURES / f"tv_1396_season_{season_num}.json").read_text()
            ))
        return httpx.Response(404, json=json.loads((FIXTURES / "error_404.json").read_text()))

    with TmdbClient("key", transport=httpx.MockTransport(tv_reply)) as tmdb:
        details = tmdb.details(1396, TitleType.SERIES)
    assert details.runtime_minutes is None


# --- API: adding a movie stores and returns runtime_minutes ------------------------


def test_add_movie_stores_runtime_minutes(session, adder):
    response = add_movie(adder)
    assert response.status_code == 201
    assert response.json()["runtime_minutes"] == 136

    title = session.get(Title, response.json()["id"])
    assert title.runtime_minutes == 136


def test_add_movie_runtime_in_list_response(session, adder):
    add_movie(adder)
    response = adder.get("/api/v1/titles")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["runtime_minutes"] == 136


def test_add_movie_runtime_in_detail_response(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]

    detail = adder.get(f"/api/v1/titles/{title_id}")
    assert detail.status_code == 200
    assert detail.json()["runtime_minutes"] == 136


# --- Migration tests -------------------------------------------------------------


def test_migration_0011_downgrades_and_upgrades_cleanly(client, settings, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    # Upgrade to head (includes 0011)
    command.upgrade(config, "head")
    columns = {item["name"] for item in inspect(engine).get_columns("titles")}
    assert "runtime_minutes" in columns

    # Downgrade to 0010
    command.downgrade(config, "0010_history")
    columns = {item["name"] for item in inspect(engine).get_columns("titles")}
    assert "runtime_minutes" not in columns

    # Upgrade back to head
    command.upgrade(config, "head")
    columns = {item["name"] for item in inspect(engine).get_columns("titles")}
    assert "runtime_minutes" in columns
