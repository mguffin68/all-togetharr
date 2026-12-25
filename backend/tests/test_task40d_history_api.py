"""Task 40d: All-titles history endpoint."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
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


@pytest.fixture
def viewer(client):
    login_as(client, Role.VIEWER, "Viewer")
    return client


def tmdb_reply(request):
    if request.url.path == "/3/movie/603":
        return httpx.Response(200, json=json.loads((FIXTURES / "movie_603.json").read_text()))
    return httpx.Response(404, json=json.loads((FIXTURES / "error_404.json").read_text()))


@pytest.fixture
def adder(admin):
    with TmdbClient("key", transport=httpx.MockTransport(tmdb_reply)) as tmdb:
        admin.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        yield admin
        admin.app.dependency_overrides.clear()


def add_movie(api, **extra):
    return api.post("/api/v1/titles", json={"tmdb_id": 603, "type": "movie", **extra})


def make_title(session, tmdb_id: int, name: str) -> Title:
    title = Title(
        type=TitleType.MOVIE, tmdb_id=tmdb_id, name=name, status=TitleStatus.APPROVED
    )
    session.add(title)
    session.flush()
    return title


def make_event(session, title_id: int, type: str, created_at: datetime) -> HistoryEvent:
    event = HistoryEvent(title_id=title_id, type=type, payload={}, created_at=created_at)
    session.add(event)
    session.flush()
    return event


def test_history_all_newest_first_across_two_titles(session, admin):
    alpha = make_title(session, 100, "Alpha")
    beta = make_title(session, 110, "Beta")
    make_event(session, alpha.id, "added", datetime(2026, 1, 1, tzinfo=UTC))
    make_event(session, beta.id, "grabbed", datetime(2026, 1, 2, tzinfo=UTC))
    make_event(session, alpha.id, "imported", datetime(2026, 1, 3, tzinfo=UTC))
    session.commit()

    response = admin.get("/api/v1/history")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert [(i["title_name"], i["type"]) for i in body["items"]] == [
        ("Alpha", "imported"),
        ("Beta", "grabbed"),
        ("Alpha", "added"),
    ]


def test_history_all_paging(session, admin):
    title = make_title(session, 200, "Paged")
    for _i in range(7):
        make_event(session, title.id, "added", datetime(2026, 1, 1, tzinfo=UTC))
    session.commit()

    response = admin.get("/api/v1/history?page=1&page_size=3")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 7
    assert body["page"] == 1
    assert body["page_size"] == 3
    assert len(body["items"]) == 3

    body = admin.get("/api/v1/history?page=2&page_size=3").json()
    assert len(body["items"]) == 3

    body = admin.get("/api/v1/history?page=3&page_size=3").json()
    assert len(body["items"]) == 1

    body = admin.get("/api/v1/history?page=4&page_size=3").json()
    assert body["total"] == 7
    assert len(body["items"]) == 0


def test_history_all_type_filter(session, admin):
    title = make_title(session, 300, "Filtered")
    make_event(session, title.id, "added", datetime(2026, 1, 1, tzinfo=UTC))
    make_event(session, title.id, "grabbed", datetime(2026, 1, 2, tzinfo=UTC))
    make_event(session, title.id, "added", datetime(2026, 1, 3, tzinfo=UTC))
    session.commit()

    response = admin.get("/api/v1/history?type=grabbed")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["type"] == "grabbed"


def test_history_all_bad_type_is_422(admin):
    response = admin.get("/api/v1/history?type=bogus")
    assert response.status_code == 422


def test_history_all_title_name_null_after_title_deleted(session, admin, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]

    response = admin.get("/api/v1/history")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["title_name"] == "The Matrix"

    session.delete(session.get(Title, title_id))
    session.commit()

    response = admin.get("/api/v1/history")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["title_name"] is None
    assert items[0]["title_id"] == title_id


def test_history_all_unauthenticated_refused(client):
    response = client.get("/api/v1/history")
    assert response.status_code == 401


def test_history_all_viewer_forbidden(session, viewer):
    title = make_title(session, 400, "Visible")
    make_event(session, title.id, "added", datetime(2026, 1, 1, tzinfo=UTC))
    session.commit()

    response = viewer.get("/api/v1/history")
    assert response.status_code == 403
