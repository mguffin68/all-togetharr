"""Task 174b: DELETE /api/v1/titles/{title_id}/files/{file_id} — one file.

Covers:
- Admin-only access (401 anonymous, 403 manager/requester/viewer)
- 404 flat bodies for unknown title, unknown file, and a file that
  belongs to another title (that file and row stay)
- Movie AVAILABLE with one file: 200 {"deleted": realpath, "title_status":
  "approved"}; file gone, row gone, title back to APPROVED, one "deleted"
  history event with path/size/quality, one jellyfin_refresh job
- Two files: the first delete leaves the title AVAILABLE, the second
  moves it to APPROVED
- File missing on disk: success, deleted is null, row removed
- File outside every root: 409, nothing touched
- Disk error (OSError from os.remove): 500 with a readable detail, the
  row is kept
- Series: deleting the file clears the episode's file_id link
"""

from __future__ import annotations

import os

import pytest

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job

# ---------------------------------------------------------------------------
# Helpers (modelled on test_task95a_delete_title.py)
# ---------------------------------------------------------------------------

PASSWORD = "correct horse battery"


def _login_as(test_client, role, name):
    with test_client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = test_client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as(client, Role.ADMIN, name="Admin174b")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


@pytest.fixture(autouse=True)
def _clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _stop_job_runner(client):
    """Stop the app's background job runner so jobs stay as the test left them."""
    client.app.state.job_runner.stop()


def _fresh_session(client):
    return client.app.state.session_factory()


def _add_root(db, path) -> RootFolder:
    """Register a root folder (creates the directory if missing)."""
    os.makedirs(str(path), exist_ok=True)
    root = RootFolder(path=str(path))
    db.add(root)
    db.flush()
    return root


def _write_file(path, data: bytes = b"x" * 1024):
    """Write a real file to disk (parents created) and return its path str."""
    p = os.path.abspath(str(path))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(data)
    return p


def _create_title(
    db,
    *,
    title_id: int = 1,
    title_name: str = "Test Movie",
    title_type: TitleType = TitleType.MOVIE,
    title_status: TitleStatus = TitleStatus.AVAILABLE,
    root: RootFolder | None = None,
):
    title = Title(
        id=title_id,
        name=title_name,
        year=2024,
        type=title_type,
        status=title_status,
        tmdb_id=10000 + title_id,
        root_folder_id=root.id if root else None,
    )
    db.add(title)
    db.flush()
    return title


def _attach_file(
    db,
    title: Title,
    path: str,
    *,
    size: int = 2048,
    quality: str | None = "1080p",
) -> MediaFile:
    """Attach a MediaFile row for an ABSOLUTE path (file may not exist)."""
    abspath = os.path.abspath(str(path))
    mf = MediaFile(title_id=title.id, path=abspath, size=size, quality=quality)
    db.add(mf)
    db.flush()
    return mf


def _delete(client, title_id: int, file_id: int):
    return client.delete(f"/api/v1/titles/{title_id}/files/{file_id}")


# ===========================================================================
# The happy path
# ===========================================================================


def test_admin_deletes_a_movie_file(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, size=2048, quality="1080p")
    session.add(
        MediaServerModel(
            kind="jellyfin",
            base_url="http://jelly.example",
            api_key_encrypted="x",
            enabled=True,
        )
    )
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 200
    assert response.json() == {
        "deleted": os.path.realpath(path),
        "title_status": "approved",
    }

    # The file is gone from disk.
    assert not os.path.exists(path)

    with _fresh_session(client) as db:
        # The row is gone.
        assert db.get(MediaFile, file_id) is None
        # The title went back to APPROVED.
        assert db.get(Title, title_id).status is TitleStatus.APPROVED
        # One "deleted" history event with path/size/quality.
        events = (
            db.query(HistoryEvent)
            .filter(HistoryEvent.title_id == title_id)
            .all()
        )
        assert len(events) == 1
        assert events[0].type == "deleted"
        assert events[0].payload == {
            "path": path,
            "size": 2048,
            "quality": "1080p",
        }
        # One jellyfin_refresh job carrying the path.
        jobs = db.query(Job).filter(Job.name == "jellyfin_refresh").all()
        assert len(jobs) == 1
        assert jobs[0].payload == {"path": path}


def test_no_jellyfin_refresh_job_when_the_media_server_is_disabled(
    admin, client, session, tmp_path
):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, size=2048, quality="1080p")
    session.add(
        MediaServerModel(
            kind="jellyfin",
            base_url="http://jelly.example",
            api_key_encrypted="x",
            enabled=False,
        )
    )
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 200
    assert response.json() == {
        "deleted": os.path.realpath(path),
        "title_status": "approved",
    }

    assert not os.path.exists(path)

    with _fresh_session(client) as db:
        # No jellyfin_refresh job: the disabled server must be skipped.
        jobs = db.query(Job).filter(Job.name == "jellyfin_refresh").all()
        assert jobs == []
        assert db.get(MediaFile, file_id) is None
        assert db.get(Title, title_id).status is TitleStatus.APPROVED


def test_status_stays_available_while_files_remain(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    path_a = _write_file(root_path / "Test Movie" / "a.mkv")
    path_b = _write_file(root_path / "Test Movie" / "b.mkv")
    mf_a = _attach_file(session, title, path_a)
    mf_b = _attach_file(session, title, path_b)
    session.commit()
    title_id = title.id

    first = _delete(admin, title_id, mf_a.id)
    assert first.status_code == 200
    assert first.json()["title_status"] == "available"

    with _fresh_session(client) as db:
        assert db.get(Title, title_id).status is TitleStatus.AVAILABLE

    second = _delete(admin, title_id, mf_b.id)
    assert second.status_code == 200
    assert second.json()["title_status"] == "approved"

    with _fresh_session(client) as db:
        assert db.get(Title, title_id).status is TitleStatus.APPROVED


def test_missing_file_still_removes_the_row(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    # A path inside the root that was never written to disk.
    ghost = str(root_path / "Test Movie" / "ghost.mkv")
    mf = _attach_file(session, title, ghost)
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 200
    assert response.json() == {"deleted": None, "title_status": "approved"}

    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is None
        assert db.get(Title, title_id).status is TitleStatus.APPROVED


# ===========================================================================
# 404s
# ===========================================================================


def test_404_unknown_title(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    mf = _attach_file(session, title, root_path / "Test Movie" / "movie.mkv")
    session.commit()

    response = _delete(admin, 9999, mf.id)
    assert response.status_code == 404
    assert response.json() == {"detail": "Title not found"}


def test_404_unknown_file(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    session.commit()

    response = _delete(admin, title.id, 9999)
    assert response.status_code == 404
    assert response.json() == {"detail": "File not found"}


def test_404_file_of_another_title_keeps_everything(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title_a = _create_title(session, title_id=1, title_name="Movie A", root=root)
    title_b = _create_title(session, title_id=2, title_name="Movie B", root=root)
    path = _write_file(root_path / "Movie A" / "a.mkv")
    mf = _attach_file(session, title_a, path)
    session.commit()
    file_id = mf.id

    response = _delete(admin, title_b.id, file_id)

    assert response.status_code == 404
    assert response.json() == {"detail": "File not found"}

    # The file and its row are untouched.
    assert os.path.exists(path)
    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is not None
        assert db.get(MediaFile, file_id).title_id == title_a.id


# ===========================================================================
# Safety: outside every root, and disk errors
# ===========================================================================


def test_file_outside_every_root_is_409(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    outside = _write_file(tmp_path / "outside" / "movie.mkv")
    mf = _attach_file(session, title, outside)
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 409
    assert "outside every configured root folder" in response.json()["detail"]

    # Nothing was touched: file on disk, row in the DB, title unchanged.
    assert os.path.exists(outside)
    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is not None
        assert db.get(Title, title_id).status is TitleStatus.AVAILABLE


def test_disk_error_is_500_and_keeps_the_row(
    admin, client, session, tmp_path, monkeypatch
):
    import all_togetharr.catalog.title_removal as title_removal

    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path)
    session.commit()
    title_id = title.id
    file_id = mf.id

    def _boom(*args, **kwargs):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(title_removal.os, "remove", _boom)

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 500
    assert "Permission denied" in response.json()["detail"]

    # The row is kept and the file is still on disk.
    assert os.path.exists(path)
    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is not None
        assert db.get(Title, title_id).status is TitleStatus.AVAILABLE


# ===========================================================================
# Roles
# ===========================================================================


def test_roles(client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    mf = _attach_file(session, title, root_path / "Test Movie" / "movie.mkv")
    session.commit()
    title_id = title.id
    file_id = mf.id

    # Anonymous: 401.
    assert _delete(client, title_id, file_id).status_code == 401

    _login_as(client, Role.MANAGER, name="Manager174b")
    assert _delete(client, title_id, file_id).status_code == 403

    _login_as(client, Role.REQUESTER, name="Requester174b")
    assert _delete(client, title_id, file_id).status_code == 403

    _login_as(client, Role.VIEWER, name="Viewer174b")
    assert _delete(client, title_id, file_id).status_code == 403

    # Nothing was deleted by any of those attempts.
    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is not None


# ===========================================================================
# Series: the episode link is cleared
# ===========================================================================


def test_series_deletion_clears_the_episode_link(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session,
        title_name="Test Series",
        title_type=TitleType.SERIES,
        title_status=TitleStatus.AVAILABLE,
        root=root,
    )
    season = Season(title_id=title.id, season_number=1)
    session.add(season)
    path = _write_file(root_path / "Test Series" / "S01" / "e01.mkv")
    mf = _attach_file(session, title, path)
    episode = Episode(
        title_id=title.id,
        season_number=1,
        episode_number=1,
        name="Pilot",
        file_id=mf.id,
    )
    session.add(episode)
    session.commit()
    title_id = title.id
    file_id = mf.id
    episode_id = episode.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 200
    # Series statuses are left alone.
    assert response.json()["title_status"] == "available"

    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is None
        assert db.get(Episode, episode_id).file_id is None
        assert db.get(Title, title_id).status is TitleStatus.AVAILABLE


def test_no_jellyfin_refresh_job_without_a_media_server(
    admin, client, session, tmp_path
):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(
        session, title_status=TitleStatus.AVAILABLE, root=root
    )
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, size=2048, quality="1080p")
    # No MediaServerModel row at all: the media server is disabled.
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete(admin, title_id, file_id)

    assert response.status_code == 200
    assert response.json() == {
        "deleted": os.path.realpath(path),
        "title_status": "approved",
    }

    with _fresh_session(client) as db:
        assert db.get(MediaFile, file_id) is None
        assert db.get(Title, title_id).status is TitleStatus.APPROVED
        assert (
            db.query(Job).filter(Job.name == "jellyfin_refresh").count() == 0
        )