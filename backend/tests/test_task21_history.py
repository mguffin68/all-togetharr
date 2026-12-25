"""Task 21: Title history events."""

import json
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import inspect

from all_togetharr.catalog.history import HistoryEvent, list_events, record_event
from all_togetharr.catalog.models import Title
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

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


# --- Model tests -----------------------------------------------------------------


def test_record_event_adds_and_flushes(session):
    record_event(session, 1, "added", {"tmdb_id": 603, "name": "Spirited Away"})
    session.flush()

    events = session.query(HistoryEvent).all()
    assert len(events) == 1
    ev = events[0]
    assert ev.title_id == 1
    assert ev.type == "added"
    assert ev.payload == {"tmdb_id": 603, "name": "Spirited Away"}
    assert ev.created_at.tzinfo is not None


def test_record_event_no_payload(session):
    record_event(session, 42, "grabbed")
    session.flush()

    events = session.query(HistoryEvent).all()
    assert len(events) == 1
    assert events[0].payload == {}


def test_record_event_does_not_commit(session):
    record_event(session, 1, "added", {})

    events = session.query(HistoryEvent).all()
    assert len(events) == 1

    session.rollback()
    events = session.query(HistoryEvent).all()
    assert len(events) == 0


# --- list_events tests -------------------------------------------------------------


def test_list_events_returns_events(session):
    for _i in range(5):
        record_event(session, 1, "added")
    session.flush()

    events, total = list_events(session, 1, page=1, page_size=10)
    assert total == 5
    assert len(events) == 5


def test_list_events_newest_first(session):
    record_event(session, 1, "a")
    record_event(session, 1, "b")
    record_event(session, 1, "c")
    session.flush()

    events, _ = list_events(session, 1, page=1, page_size=10)
    assert [e.type for e in events] == ["c", "b", "a"]


def test_list_events_tie_on_created_at_broken_by_id(session):
    record_event(session, 1, "x")
    record_event(session, 1, "y")
    session.flush()

    events, _ = list_events(session, 1, page=1, page_size=10)
    # y should come first (created_at same or newer, higher id)
    # x should come second
    assert events[0].type == "y"
    assert events[1].type == "x"


def test_list_events_paging_total(session):
    for _i in range(13):
        record_event(session, 1, "e")
    session.flush()

    _, total = list_events(session, 1, page=1, page_size=5)
    assert total == 13


def test_list_events_paging_page2(session):
    for _i in range(7):
        record_event(session, 1, "e")
    session.flush()

    events, _ = list_events(session, 1, page=2, page_size=3)
    assert len(events) == 3


def test_list_events_page_past_end_is_empty(session):
    for _i in range(3):
        record_event(session, 1, "e")
    session.flush()

    events, _ = list_events(session, 1, page=10, page_size=5)
    assert len(events) == 0


def test_list_events_nonexistent_title_is_empty(session):
    events, total = list_events(session, 999, page=1, page_size=10)
    assert total == 0
    assert len(events) == 0


# --- API tests ---------------------------------------------------------------------


def test_adding_title_records_one_added_event(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]

    events = session.query(HistoryEvent).filter_by(title_id=title_id).all()
    assert len(events) == 1
    assert events[0].type == "added"
    assert events[0].payload["tmdb_id"] == 603
    assert events[0].payload["name"] == "The Matrix"


def test_history_endpoint_returns_events(session, adder):
    add_movie(adder)

    response = adder.get("/api/v1/titles/1/history")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert set(item.keys()) == {"id", "title_id", "type", "payload", "created_at"}
    assert item["title_id"] == 1
    assert item["type"] == "added"
    assert item["payload"]["tmdb_id"] == 603


def test_history_endpoint_newest_first(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]
    record_event(session, title_id, "grabbed")
    session.commit()

    response = adder.get(f"/api/v1/titles/{title_id}/history")
    assert response.status_code == 200
    items = response.json()["items"]
    assert items[0]["type"] == "grabbed"
    assert items[1]["type"] == "added"


def test_history_endpoint_paging(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]
    for _i in range(8):
        record_event(session, title_id, "e")
    session.commit()

    response = adder.get(f"/api/v1/titles/{title_id}/history?page=1&page_size=3")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 9
    assert body["page"] == 1
    assert body["page_size"] == 3
    assert len(body["items"]) == 3

    response = adder.get(f"/api/v1/titles/{title_id}/history?page=2&page_size=3")
    body = response.json()
    assert len(body["items"]) == 3

    response = adder.get(f"/api/v1/titles/{title_id}/history?page=3&page_size=3")
    body = response.json()
    assert len(body["items"]) == 3

    response = adder.get(f"/api/v1/titles/{title_id}/history?page=4&page_size=3")
    body = response.json()
    assert len(body["items"]) == 0


def test_history_endpoint_404_unknown_title(admin):
    response = admin.get("/api/v1/titles/999/history")
    assert response.status_code == 404
    assert response.json()["detail"] == "Title not found"


def test_history_endpoint_bad_page_is_422(admin):
    response = admin.get("/api/v1/titles/1/history?page=0")
    assert response.status_code == 422


def test_history_endpoint_bad_page_size_is_422(admin):
    response = admin.get("/api/v1/titles/1/history?page_size=0")
    assert response.status_code == 422


def test_history_endpoint_signed_out_refused(client):
    response = client.get("/api/v1/titles/1/history")
    assert response.status_code == 401


def test_history_endpoint_viewer_forbidden(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]
    login_as(adder, Role.VIEWER, "Viewer")
    response = adder.get(f"/api/v1/titles/{title_id}/history")
    assert response.status_code == 403


def test_events_survive_title_deletion(session, adder):
    response = add_movie(adder)
    title_id = response.json()["id"]
    session.commit()

    events_before = session.query(HistoryEvent).filter_by(title_id=title_id).all()
    assert len(events_before) == 1

    session.delete(session.get(Title, title_id))
    session.commit()

    events = session.query(HistoryEvent).filter_by(title_id=title_id).all()
    assert len(events) == 1


# --- Migration tests ----------------------------------------------------------------


def test_migration_0010_downgrades_and_upgrades_cleanly(client, settings, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    command.downgrade(config, "0009_quality")
    tables = set(inspect(engine).get_table_names())
    assert "history_events" not in tables

    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert "history_events" in tables
