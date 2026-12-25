"""Task 37a: Downloads list endpoint for the queue page."""

from datetime import UTC, datetime, timedelta

import pytest

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.downloads.models import Download
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"

URL = "/api/v1/downloads"

ALL_STATES = ["queued", "downloading", "completed", "paused", "stalled", "error", "failed"]
ACTIVE_STATES = ["queued", "downloading", "paused", "stalled", "error"]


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


def create_title(db, tmdb_id, name, year=None, type=TitleType.MOVIE):
    title = Title(type=type, tmdb_id=tmdb_id, name=name, year=year)
    db.add(title)
    db.flush()
    return title


def create_download(db, title, client_tag, release_name, grabbed_at, **extra):
    extra.setdefault("size_bytes", 1_000_000)
    download = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=client_tag,
        release_name=release_name,
        indexer_id=1,
        indexer_name="Test Indexer",
        grabbed_at=grabbed_at,
        **extra,
    )
    db.add(download)
    db.flush()
    return download


def create_one_of_each_state(db, title):
    base = datetime(2026, 1, 1, tzinfo=UTC)
    return {
        s: create_download(
            db, title, f"tag-{s}", f"rel-{s}", base + timedelta(days=i), state=s,
        )
        for i, s in enumerate(ALL_STATES)
    }


def test_default_returns_only_active_states(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    create_one_of_each_state(session, title)
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    items = response.json()["items"]
    returned_states = {item["state"] for item in items}
    assert returned_states == set(ACTIVE_STATES)
    assert "completed" not in returned_states
    assert "failed" not in returned_states


def test_active_ordering_oldest_grabbed_at_first_tie_by_id_asc(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    tie_a = create_download(
        session, title, "tag-a", "rel-a", datetime(2026, 2, 1, tzinfo=UTC),
        state="downloading",
    )
    tie_b = create_download(
        session, title, "tag-b", "rel-b", datetime(2026, 2, 1, tzinfo=UTC),
        state="paused",
    )
    oldest = create_download(
        session, title, "tag-c", "rel-c", datetime(2026, 1, 1, tzinfo=UTC),
        state="queued",
    )
    newest = create_download(
        session, title, "tag-d", "rel-d", datetime(2026, 3, 1, tzinfo=UTC),
        state="error",
    )
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [oldest.id, tie_a.id, tie_b.id, newest.id]


def test_state_all_returns_all_seven_newest_first(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    rows = create_one_of_each_state(session, title)
    session.commit()

    response = admin.get(URL, params={"state": "all"})
    assert response.status_code == 200
    items = response.json()["items"]
    assert {item["state"] for item in items} == set(ALL_STATES)
    expected = sorted(rows.values(), key=lambda d: (d.grabbed_at, d.id), reverse=True)
    assert [item["id"] for item in items] == [d.id for d in expected]


def test_item_title_name_and_year_from_title(session, admin):
    titled = create_title(session, tmdb_id=7, name="The Movie", year=1999)
    create_download(
        session, titled, "tag-1", "rel-1", datetime(2026, 1, 1, tzinfo=UTC),
        state="downloading",
    )
    no_year = create_title(session, tmdb_id=8, name="No Year Film")
    create_download(
        session, no_year, "tag-2", "rel-2", datetime(2026, 1, 2, tzinfo=UTC),
        state="completed",
    )
    session.commit()

    response = admin.get(URL, params={"state": "all"})
    assert response.status_code == 200
    by_title = {item["title_id"]: item for item in response.json()["items"]}
    assert by_title[titled.id]["title_name"] == "The Movie"
    assert by_title[titled.id]["title_year"] == 1999
    assert by_title[no_year.id]["title_name"] == "No Year Film"
    assert by_title[no_year.id]["title_year"] is None


def test_item_exact_key_set(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie", year=2001)
    grabbed = datetime(2026, 1, 5, 8, tzinfo=UTC)
    row = create_download(
        session, title, "tag-1", "rel-1", grabbed,
        state="stalled", progress=0.42, quality="1080p",
        error_kind="client_timeout", size_bytes=12_345,
    )
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert set(item.keys()) == {
        "id", "title_id", "title_name", "title_year", "release_name",
        "indexer_name", "quality", "size_bytes", "state", "progress",
        "error_kind", "grabbed_at", "speed_bps", "eta_seconds",
        "episode_label",
        "ratio", "seeding_seconds", "inactive_seconds", "uploaded_bytes",
        "upload_bps", "num_peers", "paused", "client_kind", "rule",
    }
    assert item["id"] == row.id
    assert item["title_id"] == title.id
    assert item["title_name"] == "Movie"
    assert item["title_year"] == 2001
    assert item["release_name"] == "rel-1"
    assert item["indexer_name"] == "Test Indexer"
    assert item["quality"] == "1080p"
    assert item["size_bytes"] == 12_345
    assert item["state"] == "stalled"
    assert item["progress"] == 0.42
    assert item["error_kind"] == "client_timeout"
    assert item["grabbed_at"] is not None


def test_state_bogus_422(session, admin):
    response = admin.get(URL, params={"state": "bogus"})
    assert response.status_code == 422


def test_viewer_forbidden(session, viewer):
    response = viewer.get(URL)
    assert response.status_code == 403


def test_signed_out_refused(session, client):
    response = client.get(URL)
    assert response.status_code == 401


def test_empty_listing(session, admin):
    response = admin.get(URL)
    assert response.status_code == 200
    assert response.json() == {"items": [], "client_kind": None}

    response = admin.get(URL, params={"state": "all"})
    assert response.status_code == 200
    assert response.json() == {"items": [], "client_kind": None}


def test_item_speed_and_eta_values(session, admin):
    """Test that downloading download includes speed_bps and eta_seconds values."""
    title = create_title(session, tmdb_id=1, name="Movie", year=2001)
    grabbed = datetime(2026, 1, 5, 8, tzinfo=UTC)
    create_download(
        session, title, "tag-1", "rel-1", grabbed,
        state="downloading", progress=0.42, quality="1080p",
        error_kind="client_timeout", size_bytes=12_345,
        speed_bps=2621440,
        eta_seconds=90,
    )
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["speed_bps"] == 2621440
    assert item["eta_seconds"] == 90


def test_item_speed_and_eta_null(session, admin):
    """Test that queued download includes speed_bps and eta_seconds as null."""
    title = create_title(session, tmdb_id=1, name="Movie", year=2001)
    grabbed = datetime(2026, 1, 5, 8, tzinfo=UTC)
    create_download(
        session, title, "tag-2", "rel-2", grabbed,
        state="queued", progress=0.0, quality="1080p",
        error_kind=None, size_bytes=12_345,
    )
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["speed_bps"] is None
    assert item["eta_seconds"] is None
