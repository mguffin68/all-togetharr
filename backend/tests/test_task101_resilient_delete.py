"""Task 101: resilient title deletion (Gitea #39).

Covers the reordered delete flow:
- Media files are deleted FIRST.  If any media file cannot be deleted, the
  operation aborts before the download client or the DB is touched (500).
- Only after every media file is gone: jobs are cancelled, downloads are
  removed from the client (502 on client error — the files are already
  gone, the title is kept, and retrying works), the title row is deleted
  and committed.
- AFTER the commit, the title folder is cleaned up best-effort: a
  sidecar owned by another app (e.g. Jellyfin trickplay) leaves a 200
  with a warning and leftovers, never an error.

Skipped when running as root (chmod-based undeletable folders don't work).
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

import pytest

from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
)
from all_togetharr.downloads.models import Download as DownloadModel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

PASSWORD = "correct horse battery"
QB = "qbittorrent"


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
    _login_as(client, Role.ADMIN, name="Admin101")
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
    if hasattr(client.app.state, "_mock_patch"):
        client.app.state._mock_patch.stop()
        del client.app.state._mock_patch


class _FakeClient:
    """A DownloadClient stand-in that records calls and can simulate errors."""

    def __init__(
        self,
        *,
        remove_error: DownloadClientError | None = None,
    ) -> None:
        self.removes: list[tuple[str, bool]] = []
        self.closed = False
        self._remove_error = remove_error

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def add(self, request) -> None:
        pass

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        return None

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        self.removes.append((hash, delete_files))
        if self._remove_error is not None:
            raise self._remove_error

    def action(self, hash: str, action: str) -> None:
        pass

    def version(self) -> str:
        return "1.0"

    def ensure_category(self, name: str) -> None:
        pass

    def detail(self, hash: str) -> Any:
        raise NotImplementedError

    def set_file_priority(self, hash: str, index: int, priority: int) -> None:
        pass


def _save_client_config(test_client, kind=QB, password=None):
    if password is None:
        password = "pass" if kind == QB else "engine-token"
    response = test_client.put(
        "/api/v1/download-client",
        json={
            "base_url": f"http://{kind}:8080",
            "kind": kind,
            "username": "admin" if kind == QB else "",
            "password": password,
        },
    )
    assert response.status_code == 200
    return password


def _use_fake(test_client, fake):
    from unittest.mock import patch

    # Stop any previously installed patch before replacing it, so the
    # first fake never leaks into the next test.
    old = getattr(test_client.app.state, "_mock_patch", None)
    if old is not None:
        old.stop()
    test_client.app.state._mock_patch = patch(
        "all_togetharr.catalog.routes.build_client", return_value=fake,
    )
    test_client.app.state._mock_patch.start()


def _add_root(db, path) -> RootFolder:
    os.makedirs(str(path), exist_ok=True)
    root = RootFolder(path=str(path))
    db.add(root)
    db.flush()
    return root


def _write_file(path, data: bytes = b"x" * 1024):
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
    title_status: TitleStatus = TitleStatus.APPROVED,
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


def _attach_file(db, title: Title, path: str, size: int | None = None) -> MediaFile:
    abspath = os.path.abspath(str(path))
    if size is None:
        size = os.path.getsize(abspath) if os.path.exists(abspath) else 1024
    mf = MediaFile(title_id=title.id, path=abspath, size=size)
    db.add(mf)
    db.flush()
    return mf


def _create_download(
    db,
    title: Title,
    *,
    state: str = "downloading",
    client_hash: str = "abcd1234",
) -> DownloadModel:
    download = DownloadModel(
        title_id=title.id,
        client_kind=QB,
        client_tag=f"at-test-{client_hash}",
        client_hash=client_hash,
        release_name=f"test.release.{client_hash}",
        release_guid=f"guid-{client_hash}",
        indexer_id=1,
        indexer_name="test",
        quality="1080p",
        size_bytes=1024 * 1024 * 500,
        score=0,
        format_score=0,
        accepted=True,
        rejections=[],
        manual_override=False,
        state=state,
        progress=0.5,
    )
    db.add(download)
    db.flush()
    return download


def _create_job(db, title_id: Any, status: JobStatus = JobStatus.PENDING) -> Job:
    job = Job(
        name="auto_search_title",
        payload={"title_id": title_id},
        status=status,
        run_at=datetime.now(UTC),
    )
    db.add(job)
    db.flush()
    return job


def _assert_title_gone_everywhere(admin, session):
    assert session.get(Title, 1) is None
    listing = admin.get("/api/v1/titles").json()
    assert not any(t["id"] == 1 for t in listing["items"])
    wanted = admin.get("/api/v1/wanted").json()
    assert not any(t["id"] == 1 for t in wanted["items"])
    queue = admin.get("/api/v1/downloads?state=all").json()
    assert not any(d["title_id"] == 1 for d in queue["items"])


# ===========================================================================
# Happy path
# ===========================================================================


class TestHappyPath:
    def test_200_deleted_listing_folder_and_files(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        _attach_file(session, title, f)
        session.commit()

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"deleted", "leftovers", "warning"}
        assert body["warning"] is None
        assert body["leftovers"] == []
        assert os.path.realpath(f) in body["deleted"]
        assert os.path.realpath(str(folder)) in body["deleted"]
        assert not os.path.exists(f)
        assert not folder.exists()
        assert session.get(Title, 1) is None


# ===========================================================================
# Undeletable sidecar sub-folder → 200 with warning
# ===========================================================================


@pytest.mark.skipif(os.geteuid() == 0, reason="chmod-based tests need a non-root user")
class TestUndeletableSidecar:
    def test_partial_success_warning_leftovers_title_gone(
        self, admin, session, tmp_path
    ):
        _save_client_config(admin)
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        # A Jellyfin-style sidecar tree the app cannot delete.
        sidecar = _write_file(folder / "Test Movie.trickplay" / "320 - 10x10" / "x.jpg")
        _attach_file(session, title, f)
        _create_download(session, title, client_hash="h-101")
        session.commit()

        trickplay = folder / "Test Movie.trickplay"
        os.chmod(trickplay, 0o500)
        try:
            fake = _FakeClient()
            _use_fake(admin, fake)
            response = admin.delete("/api/v1/titles/1?delete_files=1")
        finally:
            os.chmod(trickplay, 0o755)

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"deleted", "leftovers", "warning"}
        # Media file gone, title gone everywhere, client called.
        assert not os.path.exists(f)
        assert os.path.realpath(f) in body["deleted"]
        _assert_title_gone_everywhere(admin, session)
        assert fake.removes == [("h-101", True)]
        # The sidecar could not be removed: warning names the folder.
        assert body["leftovers"]
        assert body["warning"]
        assert os.path.realpath(str(folder)) in body["warning"]
        assert os.path.realpath(str(trickplay)) in body["leftovers"]
        # The sidecar tree is still there (its parent is not writable).
        assert os.path.exists(trickplay)
        assert os.path.exists(trickplay / "320 - 10x10")
        assert not os.path.exists(sidecar)  # its parent dir is writable, so it was removed


# ===========================================================================
# Undeletable media file → 500, nothing changed
# ===========================================================================


@pytest.mark.skipif(os.geteuid() == 0, reason="chmod-based tests need a non-root user")
class TestUndeletableMediaFile:
    def test_500_nothing_changed_client_not_called(self, admin, session, tmp_path):
        _save_client_config(admin)
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        _attach_file(session, title, f)
        _create_download(session, title, client_hash="h-101b")
        job = _create_job(session, 1)
        session.commit()

        # Make the media file's directory unwritable.
        os.chmod(folder, 0o500)
        try:
            fake = _FakeClient()
            _use_fake(admin, fake)
            response = admin.delete("/api/v1/titles/1?delete_files=1")
        finally:
            os.chmod(folder, 0o755)

        assert response.status_code == 500
        body = response.json()
        assert set(body) == {"detail"}
        assert isinstance(body["detail"], str)
        assert "Couldn't delete" in body["detail"]
        assert "Nothing else was changed" in body["detail"]
        # Nothing changed: file, title, job, and the client.
        assert os.path.exists(f)
        assert session.get(Title, 1) is not None
        assert session.get(Job, job.id).status == JobStatus.PENDING
        assert fake.removes == []
        listing = admin.get("/api/v1/titles").json()
        assert any(t["id"] == 1 for t in listing["items"])


# ===========================================================================
# Client error after the media files are deleted → 502, retry succeeds
# ===========================================================================


class TestClientErrorAfterFilesDeleted:
    def test_502_files_deleted_title_kept_retry_succeeds(
        self, admin, session, tmp_path
    ):
        _save_client_config(admin)
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        _attach_file(session, title, f)
        _create_download(session, title, client_hash="h-101c")
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        _use_fake(admin, fake)

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 502
        body = response.json()
        assert set(body) == {"detail", "error_kind"}
        assert body["error_kind"] == "client_unreachable"
        assert "The files were deleted" in body["detail"]
        assert "The title was kept" in body["detail"]

        # The media file is gone (cannot be undone); the title is kept.
        assert not os.path.exists(f)
        assert session.get(Title, 1) is not None
        assert fake.removes == [("h-101c", True)]

        # Retry: the missing file is skipped, the client succeeds, 200.
        fake2 = _FakeClient()
        _use_fake(admin, fake2)
        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 200
        body = response.json()
        assert body["warning"] is None
        assert body["leftovers"] == []
        session.expire_all()
        assert session.get(Title, 1) is None
        assert fake2.removes == [("h-101c", True)]
        assert not folder.exists()


# ===========================================================================
# Safety: 409 outside root — nothing touched (regression)
# ===========================================================================


class TestSafetyRegression:
    def test_409_outside_root_nothing_touched(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        inside = _write_file(tmp_path / "movies" / "Test Movie" / "ok.mkv")
        outside = _write_file(tmp_path / "elsewhere" / "bad.mkv")
        _attach_file(session, title, inside)
        _attach_file(session, title, outside)
        _create_download(session, title, client_hash="h-101d")
        session.commit()

        fake = _FakeClient()
        _use_fake(admin, fake)

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 409
        assert session.get(Title, 1) is not None
        assert os.path.exists(inside) and os.path.exists(outside)
        assert fake.removes == []
