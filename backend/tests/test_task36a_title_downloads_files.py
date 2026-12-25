"""Task 36a: Per-title downloads and files endpoints."""

from datetime import UTC, datetime

import pytest

from all_togetharr.catalog.models import MediaFile, Title, TitleType
from all_togetharr.downloads.models import Download
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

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


def create_title(db, tmdb_id, name, type=TitleType.MOVIE):
    title = Title(type=type, tmdb_id=tmdb_id, name=name)
    db.add(title)
    db.flush()
    return title


def create_download(db, title, client_tag, release_name, grabbed_at, **extra):
    download = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=client_tag,
        release_name=release_name,
        indexer_id=1,
        indexer_name="Test Indexer",
        size_bytes=1_000_000,
        grabbed_at=grabbed_at,
        **extra,
    )
    db.add(download)
    db.flush()
    return download


def create_file(db, title, path, size, **extra):
    media_file = MediaFile(title_id=title.id, path=path, size=size, **extra)
    db.add(media_file)
    db.flush()
    return media_file


# --- Downloads endpoint --------------------------------------------------------------


def test_downloads_empty_for_title_with_nothing(session, admin):
    title = create_title(session, tmdb_id=1, name="Empty Movie")
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/downloads")
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_downloads_newest_grabbed_at_first(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    old = create_download(session, title, "tag-1", "rel-1", datetime(2026, 1, 1, tzinfo=UTC))
    mid = create_download(session, title, "tag-2", "rel-2", datetime(2026, 2, 1, tzinfo=UTC))
    new = create_download(session, title, "tag-3", "rel-3", datetime(2026, 3, 1, tzinfo=UTC))
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [new.id, mid.id, old.id]


def test_downloads_equal_grabbed_at_ordered_by_id_desc(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    grabbed_at = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    d1 = create_download(session, title, "tag-1", "rel-1", grabbed_at)
    d2 = create_download(session, title, "tag-2", "rel-2", grabbed_at)
    d3 = create_download(session, title, "tag-3", "rel-3", grabbed_at)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [d3.id, d2.id, d1.id]


def test_download_item_key_set(session, admin):
    title = create_title(session, tmdb_id=1, name="Movie")
    grabbed = datetime(2026, 1, 5, 8, tzinfo=UTC)
    imported = datetime(2026, 1, 5, 9, tzinfo=UTC)
    create_download(
        session, title, "tag-1", "rel-1", grabbed,
        quality="1080p", state="completed", progress=1.0,
        error_kind=None, manual_override=True, imported_at=imported,
    )
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/downloads")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert set(item.keys()) == {
        "id", "release_name", "indexer_name", "quality", "size_bytes",
        "state", "progress", "error_kind", "manual_override",
        "grabbed_at", "imported_at", "episode_label", "episode_ids",
    }
    assert item["release_name"] == "rel-1"
    assert item["indexer_name"] == "Test Indexer"
    assert item["quality"] == "1080p"
    assert item["size_bytes"] == 1_000_000
    assert item["state"] == "completed"
    assert item["progress"] == 1.0
    assert item["error_kind"] is None
    assert item["manual_override"] is True


# --- Files endpoint --------------------------------------------------------------------


def test_files_empty_for_title_with_nothing(session, admin):
    title = create_title(session, tmdb_id=2, name="Empty Movie")
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_file_item_key_set_and_order(session, admin):
    title = create_title(session, tmdb_id=3, name="Movie")
    f1 = create_file(session, title, "/media/a.mkv", 100, quality="720p")
    f2 = create_file(session, title, "/media/b.mkv", 200)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [f1.id, f2.id]
    expected_keys = {"id", "path", "size", "quality",
                     "video_codec", "resolution", "hdr", "audio", "subtitle_languages",
                     "download_id"}
    assert set(items[0].keys()) == expected_keys
    assert items[0]["path"] == "/media/a.mkv"
    assert items[0]["size"] == 100
    assert items[0]["quality"] == "720p"
    assert items[1]["quality"] is None
    assert items[0]["download_id"] is None
    assert items[1]["download_id"] is None


# --- Isolation, 404 and auth ------------------------------------------------------------


def test_other_title_rows_excluded(session, admin):
    title_a = create_title(session, tmdb_id=1, name="Movie A")
    title_b = create_title(session, tmdb_id=2, name="Movie B")
    grabbed_a = datetime(2026, 1, 10, tzinfo=UTC)
    grabbed_b = datetime(2026, 1, 11, tzinfo=UTC)
    da = create_download(session, title_a, "tag-a", "rel-a", grabbed_a)
    create_download(session, title_b, "tag-b", "rel-b", grabbed_b)
    create_file(session, title_a, "/media/a.mkv", 1)
    fb = create_file(session, title_b, "/media/b.mkv", 2)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title_a.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [da.id]

    response = admin.get(f"/api/v1/titles/{title_b.id}/files")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [fb.id]


def test_unknown_title_404_both_endpoints(admin):
    response = admin.get("/api/v1/titles/999999/downloads")
    assert response.status_code == 404
    assert response.json()["detail"] == "Title not found"

    response = admin.get("/api/v1/titles/999999/files")
    assert response.status_code == 404
    assert response.json()["detail"] == "Title not found"


def test_viewer_allowed(session, viewer):
    title = create_title(session, tmdb_id=1, name="Movie")
    create_download(session, title, "tag-1", "rel-1", datetime(2026, 1, 1, tzinfo=UTC))
    create_file(session, title, "/media/a.mkv", 100)
    session.commit()

    response = viewer.get(f"/api/v1/titles/{title.id}/downloads")
    assert response.status_code == 403
    response = viewer.get(f"/api/v1/titles/{title.id}/files")
    assert response.status_code == 200


def test_signed_out_refused(session, client):
    response = client.get("/api/v1/titles/1/downloads")
    assert response.status_code == 401

    response = client.get("/api/v1/titles/1/files")
    assert response.status_code == 401
