"""Task 123h: DELETE /api/v1/titles/{title_id}/files/{file_id} queues a
"deleted" notification in the same transaction as the deletion.

Covers:
- a successful single-file delete queues one "deleted" send_notification
  job (message title carries the event label, body carries the title name,
  "Quality: <quality>" when recorded, and "File: <path>") and the history
  behaviour is unchanged
- a file with no recorded quality never prints "None": the Quality line is
  omitted entirely, but the File line still rides on the detail
- two different files of one title that share a quality are NOT collapsed by
  exact-duplicate suppression: the file path in the detail keeps the
  payloads distinct
- a channel not subscribed to "deleted" gets no job
- a missing file on disk (deleted is null) still queues the notification
- the 409 (outside root) and 500 (disk error) paths queue nothing
- the whole-title delete does NOT queue a "deleted" notification

Fixtures and helpers follow tests/test_task174b_delete_file.py.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import select

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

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
    _login_as(client, Role.ADMIN, name="Admin123h")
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


def _create_title(db, *, title_name="Test Movie", title_type=TitleType.MOVIE,
                  title_status=TitleStatus.AVAILABLE, root=None):
    title = Title(
        name=title_name,
        year=2024,
        type=title_type,
        status=title_status,
        tmdb_id=10000,
        root_folder_id=root.id if root else None,
    )
    db.add(title)
    db.flush()
    return title


def _attach_file(db, title, path, *, size=2048, quality="1080p"):
    """Attach a MediaFile row for an ABSOLUTE path (file may not exist)."""
    abspath = os.path.abspath(str(path))
    mf = MediaFile(title_id=title.id, path=abspath, size=size, quality=quality)
    db.add(mf)
    db.flush()
    return mf


def _add_channel(session, events=None, enabled=True, **kwargs):
    ch = NotificationChannel(
        name="TestChannel",
        type="webhook",
        enabled=enabled,
        events=events or [],
        settings={"url": "https://example.com/hook"},
        **kwargs,
    )
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _delete_file(client, title_id, file_id):
    return client.delete(f"/api/v1/titles/{title_id}/files/{file_id}")


def _delete_title(client, title_id):
    return client.delete(f"/api/v1/titles/{title_id}")


def _get_pending_notification_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


# ===========================================================================
# The happy path
# ===========================================================================


def test_successful_delete_queues_deleted_notification(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, quality="1080p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 200

    with _fresh_session(client) as db:
        jobs = _get_pending_notification_jobs(db)
        assert len(jobs) == 1
        payload = jobs[0].payload
        assert payload["event"] == "deleted"
        assert payload["title"] == "Deleted: Test Movie (2024)"
        assert "Title: Test Movie (2024)" in payload["body"]
        assert "Quality: 1080p" in payload["body"]
        assert payload["title_id"] == title_id
        # The history event is unchanged.
        events = db.query(HistoryEvent).filter(HistoryEvent.title_id == title_id).all()
        assert len(events) == 1
        assert events[0].type == "deleted"
        # The file row is gone.
        assert db.get(MediaFile, file_id) is None


def test_missing_file_still_queues_deleted_notification(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    # A path inside the root that was never written to disk.
    ghost = str(root_path / "Test Movie" / "ghost.mkv")
    mf = _attach_file(session, title, ghost, quality="720p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 200
    assert response.json() == {"deleted": None, "title_status": "approved"}

    with _fresh_session(client) as db:
        jobs = _get_pending_notification_jobs(db)
        assert len(jobs) == 1
        payload = jobs[0].payload
        assert payload["event"] == "deleted"
        assert "Quality: 720p" in payload["body"]


# ===========================================================================
# Quality edge cases
# ===========================================================================


def test_deleted_notification_without_quality_never_prints_none(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, quality=None)
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 200

    with _fresh_session(client) as db:
        jobs = _get_pending_notification_jobs(db)
        assert len(jobs) == 1
        body = jobs[0].payload["body"]
        # A null quality never prints "None": the Quality line is omitted,
        # but the file path always rides on the detail.
        assert "None" not in body
        assert "Quality:" not in body
        assert body == f"Title: Test Movie (2024)\nFile: {path}"


# ===========================================================================
# Dedupe: two different files of one title that share a quality are NOT
# collapsed by exact-duplicate suppression
# ===========================================================================


def test_two_same_quality_files_of_one_title_are_not_collapsed(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path_a = _write_file(root_path / "Test Movie" / "movie_a.mkv")
    path_b = _write_file(root_path / "Test Movie" / "movie_b.mkv")
    mf_a = _attach_file(session, title, path_a, quality="1080p")
    mf_b = _attach_file(session, title, path_b, quality="1080p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    id_a, id_b = mf_a.id, mf_b.id

    response_a = _delete_file(admin, title_id, id_a)
    response_b = _delete_file(admin, title_id, id_b)

    assert response_a.status_code == 200
    assert response_b.status_code == 200

    with _fresh_session(client) as db:
        jobs = _get_pending_notification_jobs(db)
        # Both deletions queue their own job: the file path in the detail
        # keeps the payloads distinct, so exact-duplicate suppression does
        # not collapse two same-quality files of one title.
        assert len(jobs) == 2
        bodies = {job.payload["body"] for job in jobs}
        assert len(bodies) == 2
        assert any(f"File: {path_a}" in body for body in bodies)
        assert any(f"File: {path_b}" in body for body in bodies)


# ===========================================================================
# Channel toggles
# ===========================================================================


def test_channel_not_subscribed_to_deleted_gets_nothing(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, quality="1080p")
    _add_channel(session, events=["grabbed"])  # not "deleted"
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 200

    with _fresh_session(client) as db:
        # The channel is not subscribed to "deleted", so nothing is queued.
        assert _get_pending_notification_jobs(db) == []
        # The deletion itself still happened.
        assert db.get(MediaFile, file_id) is None


def test_disabled_channel_gets_nothing(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, quality="1080p")
    _add_channel(session, events=["deleted"], enabled=False)
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 200

    with _fresh_session(client) as db:
        assert _get_pending_notification_jobs(db) == []


# ===========================================================================
# Safety paths queue nothing
# ===========================================================================


def test_409_outside_root_queues_nothing(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    outside = _write_file(tmp_path / "outside" / "movie.mkv")
    mf = _attach_file(session, title, outside, quality="1080p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    file_id = mf.id

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 409

    with _fresh_session(client) as db:
        # Nothing was queued and nothing was touched.
        assert _get_pending_notification_jobs(db) == []
        assert os.path.exists(outside)
        assert db.get(MediaFile, file_id) is not None


def test_500_disk_error_queues_nothing(admin, client, session, tmp_path, monkeypatch):
    import all_togetharr.catalog.title_removal as title_removal

    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    mf = _attach_file(session, title, path, quality="1080p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id
    file_id = mf.id

    def _boom(*args, **kwargs):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr(title_removal.os, "remove", _boom)

    response = _delete_file(admin, title_id, file_id)

    assert response.status_code == 500

    with _fresh_session(client) as db:
        # The failed delete queues no notification and keeps the row.
        assert _get_pending_notification_jobs(db) == []
        assert db.get(MediaFile, file_id) is not None
        assert os.path.exists(path)


# ===========================================================================
# The whole-title route never notifies
# ===========================================================================


def test_whole_title_delete_queues_no_deleted_notification(admin, client, session, tmp_path):
    root_path = tmp_path / "root"
    root = _add_root(session, root_path)
    title = _create_title(session, root=root)
    path = _write_file(root_path / "Test Movie" / "movie.mkv")
    _attach_file(session, title, path, quality="1080p")
    _add_channel(session, events=["deleted"])
    session.commit()
    title_id = title.id

    response = _delete_title(admin, title_id)

    assert response.status_code == 200

    with _fresh_session(client) as db:
        # The whole-title route records history but never notifies.
        assert _get_pending_notification_jobs(db) == []
        assert db.get(Title, title_id) is None