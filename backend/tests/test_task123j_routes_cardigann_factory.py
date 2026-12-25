"""Task 123j: cardigann_factory wired into the search and RSS-sync routes."""

from datetime import UTC, datetime

import pytest

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.indexers.factory import CardigannFactory, get_cardigann_factory
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
SEARCH_URL = "/api/v1/titles/{title_id}/releases"
RSS_SYNC_URL = "/api/v1/indexers/rss-sync"


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


@pytest.fixture(autouse=True)
def clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


def seed_movie(session, name="The Matrix", year=1999):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        imdb_id="tt0133093",
        name=name,
        year=year,
    )
    session.add(title)
    session.commit()
    return title


def test_search_route_passes_cardigann_factory_override(admin, session, monkeypatch):
    title = seed_movie(session)
    sentinel = object()
    seen = {}

    def recorder(db, title, **kwargs):
        seen["cardigann_factory"] = kwargs.get("cardigann_factory")
        return {
            "cached": False,
            "title_id": title.id,
            "searched_at": datetime.now(UTC),
            "indexers": [],
            "releases": [],
        }

    monkeypatch.setattr("all_togetharr.decisions.routes.search_title", recorder)
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: sentinel

    response = admin.get(SEARCH_URL.format(title_id=title.id))

    assert response.status_code == 200
    assert seen["cardigann_factory"] is sentinel


def test_search_route_passes_app_cardigann_factory_by_default(admin, session, monkeypatch):
    title = seed_movie(session)
    seen = {}

    def recorder(db, title, **kwargs):
        seen["cardigann_factory"] = kwargs.get("cardigann_factory")
        return {
            "cached": False,
            "title_id": title.id,
            "searched_at": datetime.now(UTC),
            "indexers": [],
            "releases": [],
        }

    monkeypatch.setattr("all_togetharr.decisions.routes.search_title", recorder)

    response = admin.get(SEARCH_URL.format(title_id=title.id))

    assert response.status_code == 200
    real = admin.app.state.cardigann_factory
    assert isinstance(real, CardigannFactory)
    assert seen["cardigann_factory"] is real


def test_rss_sync_route_passes_cardigann_factory_override(admin, monkeypatch):
    sentinel = object()
    seen = {}

    def recorder(db, **kwargs):
        seen["cardigann_factory"] = kwargs.get("cardigann_factory")
        return {"indexers": 0, "failed": 0, "items": 0, "matched": 0, "grabbed": 0}

    monkeypatch.setattr("all_togetharr.decisions.rss.rss_sync", recorder)
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: sentinel

    response = admin.post(RSS_SYNC_URL)

    assert response.status_code == 200
    assert seen["cardigann_factory"] is sentinel
