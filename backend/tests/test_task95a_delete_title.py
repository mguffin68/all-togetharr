"""Task 95a: DELETE /api/v1/titles/{id} — delete a movie or series completely.

Covers:
- Admin-only access (401 anonymous, 403 manager/requester)
- 404 for unknown id
- Delete movie without files: row gone, files untouched, related rows gone
- Delete movie with files: title folder removed, root still exists
- Series with files in Season folders: whole series folder removed
- File outside every root → 409, nothing deleted (client and jobs untouched)
- Symlinked title folders: cross-root symlink, in-root symlink, same name in
  two roots → always files-only, never rmtree, never follows out
- Lone file directly in a root → deleted, root intact
- Nested roots → longest root wins, inner root never removed
- Mixed folders → files-only
- 502 body is flat {"detail", "error_kind": "client_<kind>"}; 409/500 bodies
  are flat {"detail": "<sentence>"}
- Preview uses the SAME plan: folder is what DELETE removes, null for
  files-only
- Active download removal; pending job cancellation (robust title_id match)
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.title_removal import (
    FileOutsideRootError,
    TitleNotFoundError,
    build_deletion_plan,
    delete_title,
)
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
)
from all_togetharr.downloads.models import (
    Download as DownloadModel,
)
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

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
    _login_as(client, Role.ADMIN, name="Admin95")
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


@pytest.fixture(autouse=True)
def _stop_job_runner(client):
    """Stop the app's background job runner so jobs a test creates stay as it left them (#100)."""
    client.app.state.job_runner.stop()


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
    """Save a download client config through the admin API."""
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

    test_client.app.state._mock_patch = patch(
        "all_togetharr.catalog.routes.build_client", return_value=fake,
    )
    test_client.app.state._mock_patch.start()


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
    """Attach a MediaFile row for an ABSOLUTE path (file may or may not exist)."""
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


def _preview(test_client, title_id=1):
    response = test_client.get(f"/api/v1/titles/{title_id}/delete-preview")
    assert response.status_code == 200
    return response.json()


# ===========================================================================
# Auth and 404
# ===========================================================================


class TestAuth:
    def test_401_anonymous(self, client, session):
        _create_title(session)
        session.commit()

        assert client.delete("/api/v1/titles/1").status_code == 401

    def test_403_manager(self, client, session):
        _create_title(session)
        session.commit()
        _login_as(client, Role.MANAGER, name="Manager95")

        assert client.delete("/api/v1/titles/1").status_code == 403

    def test_403_requester(self, client, session):
        _create_title(session)
        session.commit()
        _login_as(client, Role.REQUESTER, name="Requester95")

        assert client.delete("/api/v1/titles/1").status_code == 403

    def test_404_unknown_id(self, admin):
        response = admin.delete("/api/v1/titles/999")
        assert response.status_code == 404
        assert response.json() == {"detail": "Title not found"}


# ===========================================================================
# Cascades without files
# ===========================================================================


class TestDeleteNoFiles:
    def test_rows_cascade(self, admin, session):
        root = _add_root(session, "/tmp/root_1")
        title = _create_title(
            session, title_type=TitleType.SERIES, title_name="Test Series",
            root=root,
        )
        _attach_file(session, title, "/tmp/definitely-not-on-disk-95a.mp4", size=10)
        season = Season(title_id=title.id, season_number=1)
        session.add(season)
        session.flush()
        episode = Episode(
            title_id=title.id, season_number=1, episode_number=1,
            air_date=None, monitored=True,
        )
        session.add(episode)
        session.add(
            Release(
                title_id=title.id, indexer_id=1, indexer_name="test",
                guid="g", name="r", size_bytes=1, quality="1080p",
            )
        )
        download = _create_download(session, title)
        download_id = download.id
        session.add(
            DownloadModel(
                title_id=title.id, client_kind=QB, client_tag="t",
                client_hash=None, release_name="n", release_guid="g2",
                indexer_id=1, indexer_name="t", quality="q",
                size_bytes=1, score=0, format_score=0, accepted=True,
                rejections=[], manual_override=False, state="queued",
                progress=0.0,
            )
        )
        session.flush()
        from all_togetharr.downloads.models import BlocklistEntry, DownloadEpisode
        from all_togetharr.requests.models import MediaRequest

        session.add(DownloadEpisode(
            download_id=download_id, episode_id=episode.id,
        ))
        session.add(BlocklistEntry(
            title_id=title.id, indexer_id=1,
            release_name="b", reason="manual",
        ))
        session.add(MediaRequest(user_id=1, title_id=title.id, seasons=None))
        session.commit()

        response = admin.delete("/api/v1/titles/1")
        assert response.status_code == 200
        assert session.get(Title, 1) is None
        assert session.query(MediaFile).filter_by(title_id=1).count() == 0
        assert session.query(Season).filter_by(title_id=1).count() == 0
        assert session.query(Episode).filter_by(title_id=1).count() == 0
        assert session.query(Release).filter_by(title_id=1).count() == 0
        assert session.query(DownloadModel).filter_by(title_id=1).count() == 0
        assert session.query(DownloadEpisode).filter_by(
            download_id=download_id
        ).count() == 0
        assert session.query(BlocklistEntry).filter_by(title_id=1).count() == 0
        assert session.query(MediaRequest).filter_by(title_id=1).count() == 0

    def test_gone_from_lists_after_delete(self, admin, session, tmp_path):
        """A successful delete drops the title from titles, wanted, and queue."""
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(
            session,
            title_type=TitleType.MOVIE,
            title_status=TitleStatus.DOWNLOADING,
            root=root,
        )
        _create_download(session, title, state="downloading", client_hash="hq")
        session.commit()

        # Visible everywhere before the delete.
        listing = admin.get("/api/v1/titles").json()
        assert any(t["id"] == 1 for t in listing["items"])
        wanted = admin.get("/api/v1/wanted").json()
        assert any(t["id"] == 1 for t in wanted["items"])
        queue = admin.get("/api/v1/downloads?state=all").json()
        assert any(d["title_id"] == 1 for d in queue["items"])

        assert admin.delete("/api/v1/titles/1").status_code == 200

        listing = admin.get("/api/v1/titles").json()
        assert not any(t["id"] == 1 for t in listing["items"])
        wanted = admin.get("/api/v1/wanted").json()
        assert not any(t["id"] == 1 for t in wanted["items"])
        queue = admin.get("/api/v1/downloads?state=all").json()
        assert not any(d["title_id"] == 1 for d in queue["items"])

    def test_files_untouched_on_disk(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "Test Movie" / "movie.mkv")
        _attach_file(session, title, f)
        session.commit()

        assert admin.delete("/api/v1/titles/1").status_code == 200
        assert os.path.exists(f)  # delete_files=false keeps the disk alone


# ===========================================================================
# Folder deletion cases (tmp_path, real files)
# ===========================================================================


class TestFolderDeletion:
    def test_title_folder_removed_root_kept(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        sibling = _write_file(tmp_path / "movies" / "Other" / "other.mkv")
        _attach_file(session, title, f)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not folder.exists()          # rmtree'd
        assert (tmp_path / "movies").exists()  # root kept
        assert os.path.exists(sibling)      # sibling title untouched

    def test_series_folder_removed(self, admin, session, tmp_path):
        root = _add_root(
            session, tmp_path / "tv",
        )
        title = _create_title(
            session, title_name="Test Series", title_type=TitleType.SERIES,
            root=root,
        )
        for sn in (1, 2):
            f = _write_file(
                tmp_path / "tv" / "Test Series" / f"Season {sn}" / f"e{sn}.mkv"
            )
            _attach_file(session, title, f)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200
        assert not (tmp_path / "tv" / "Test Series").exists()
        assert (tmp_path / "tv").exists()

    def test_missing_files_skipped(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        _attach_file(
            session, title, str(tmp_path / "movies" / "Ghost" / "gone.mkv"),
            size=10,
        )
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200
        assert session.get(Title, 1) is None

    def test_lone_file_directly_in_root(self, admin, session, tmp_path):
        """A file whose relpath has one component: no title folder, files-only."""
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "loose.mkv")
        other = _write_file(tmp_path / "movies" / "keep.mkv")
        _attach_file(session, title, f)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200
        assert not os.path.exists(f)
        assert (tmp_path / "movies").exists()  # root intact
        assert os.path.exists(other)

    def test_mixed_folders_files_only(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, title_name="Split", root=root)
        f1 = _write_file(tmp_path / "movies" / "FolderA" / "a.mkv")
        f2 = _write_file(tmp_path / "movies" / "FolderB" / "b.mkv")
        _attach_file(session, title, f1)
        _attach_file(session, title, f2)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not os.path.exists(f1) and not os.path.exists(f2)  # files gone
        assert (tmp_path / "movies" / "FolderA").exists()  # folders kept
        assert (tmp_path / "movies" / "FolderB").exists()


# ===========================================================================
# Symlinks and nested roots (rules B/C/D)
# ===========================================================================


class TestSymlinkSafety:
    def test_title_folder_symlink_across_roots(self, admin, session, tmp_path):
        """Title folder in root A symlinks to a real folder in root B.

        Rule B maps the file's realpath into root B; rule D sees the
        symlink under root A and refuses rmtree → files-only.  Root B's
        other files and the target folder itself stay, root A's symlink
        stays.
        """
        root_a = _add_root(session, tmp_path / "rootA")
        _add_root(session, tmp_path / "rootB")
        title = _create_title(session, root=root_a)

        # Real folder lives in root B with the title's file and a stranger.
        real_dir = tmp_path / "rootB" / "Real"
        own = _write_file(real_dir / "movie.mkv")
        stranger = _write_file(real_dir / "other-title.mkv")
        # Root A's title folder is a symlink to it.
        link = tmp_path / "rootA" / "Test Movie"
        link.symlink_to(real_dir)
        # The stored path goes through the symlink in root A.
        _attach_file(session, title, str(link / "movie.mkv"), size=1024)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not os.path.exists(own)            # own media file removed
        assert real_dir.is_dir()                  # target folder untouched
        assert os.path.exists(stranger)           # root B's other files kept
        assert link.is_symlink()                  # root A's symlink kept
        assert (tmp_path / "rootA").is_dir()
        assert (tmp_path / "rootB").is_dir()

    def test_same_title_name_in_two_roots_files_only(
        self, admin, session, tmp_path
    ):
        """Files with the same folder name under different roots: files-only."""
        root_a = _add_root(session, tmp_path / "rootA")
        _add_root(session, tmp_path / "rootB")
        title = _create_title(session, root=root_a)
        f1 = _write_file(tmp_path / "rootA" / "Test Movie" / "disc1.mkv")
        f2 = _write_file(tmp_path / "rootB" / "Test Movie" / "disc2.mkv")
        _attach_file(session, title, f1)
        _attach_file(session, title, f2)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not os.path.exists(f1) and not os.path.exists(f2)
        assert (tmp_path / "rootA" / "Test Movie").is_dir()
        assert (tmp_path / "rootB" / "Test Movie").is_dir()

    def test_in_root_symlinked_folder_files_only(self, admin, session, tmp_path):
        """Folder inside the root that is a symlink → no rmtree of anything."""
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        target = tmp_path / "movies" / "Target"
        f = _write_file(target / "movie.mkv")
        (tmp_path / "movies" / "Test Movie").symlink_to(target)
        _attach_file(
            session, title,
            str(tmp_path / "movies" / "Test Movie" / "movie.mkv"), size=1024,
        )
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not os.path.exists(f)                      # realpath removed
        assert target.is_dir()                            # target kept
        assert (tmp_path / "movies" / "Test Movie").is_symlink()  # link kept

    def test_nested_roots_longest_wins(self, admin, session, tmp_path):
        """/x and /x/movies both configured: the longer root matches."""
        outer = _add_root(session, tmp_path / "x")
        inner = _add_root(session, tmp_path / "x" / "movies")
        title = _create_title(session, root=inner)
        f = _write_file(tmp_path / "x" / "movies" / "Test Movie" / "movie.mkv")
        keeper = _write_file(tmp_path / "x" / "elsewhere.mkv")
        _attach_file(session, title, f)
        session.commit()

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200

        assert not (tmp_path / "x" / "movies" / "Test Movie").exists()
        assert (tmp_path / "x" / "movies").is_dir()  # inner root never removed
        assert outer.path is not None
        assert (tmp_path / "x").is_dir()
        assert os.path.exists(keeper)

    def test_file_whose_realpath_is_a_root_409(self, admin, session, tmp_path):
        """A file that resolves TO a root: not strictly inside → 409, no crash."""
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        # A row whose path resolves exactly to the root directory.
        _attach_file(session, title, str(tmp_path / "movies"), size=0)
        session.commit()

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 409
        assert isinstance(response.json()["detail"], str)
        assert session.get(Title, 1) is not None


# ===========================================================================
# File outside every root → 409, nothing touched
# ===========================================================================


class TestFileOutsideRoot:
    def test_409_flat_detail_and_nothing_touched(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        inside = _write_file(tmp_path / "movies" / "Test Movie" / "ok.mkv")
        outside = _write_file(tmp_path / "elsewhere" / "bad.mkv")
        _attach_file(session, title, inside)
        _attach_file(session, title, outside)
        _create_download(session, title, client_hash="h-409")
        job = _create_job(session, 1)
        session.commit()

        fake = _FakeClient()
        _use_fake(admin, fake)

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 409
        body = response.json()
        assert set(body) == {"detail"}
        assert isinstance(body["detail"], str)

        # Nothing in the DB, on disk, in the client, or in the queue.
        assert session.get(Title, 1) is not None
        assert os.path.exists(inside) and os.path.exists(outside)
        assert fake.removes == []
        assert session.get(Job, job.id).status == JobStatus.PENDING


# ===========================================================================
# Filesystem failure → 500, rollback, and the error log names what was
# already deleted (partial disk deletion is possible)
# ===========================================================================


class TestFilesystemFailure500:
    def test_rmtree_failure_200_warning_row_gone(self, admin, session, tmp_path):
        """The post-commit folder cleanup never raises: a failed rmtree is a 200 warning."""
        from unittest.mock import patch

        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        folder = tmp_path / "movies" / "Test Movie"
        f = _write_file(folder / "movie.mkv")
        _attach_file(session, title, f)
        session.commit()

        with patch(
            "all_togetharr.catalog.title_removal.shutil.rmtree",
            side_effect=OSError("disk on fire"),
        ):
            response = admin.delete("/api/v1/titles/1?delete_files=1")

        assert response.status_code == 200
        body = response.json()
        assert set(body) == {"deleted", "leftovers", "warning"}
        # The media file was removed before the folder cleanup ran.
        assert os.path.realpath(f) in body["deleted"]
        assert not os.path.exists(f)
        # The folder could not be removed: leftovers and a warning name it.
        assert os.path.realpath(str(folder)) in body["leftovers"]
        assert body["warning"]
        assert os.path.realpath(str(folder)) in body["warning"]
        # The title row was committed — the folder cleanup is best-effort.
        assert session.get(Title, 1) is None

    def test_partial_delete_logged_and_500(self, admin, session, tmp_path, caplog):
        """Second file fails: the first is really gone and named in the log."""
        from unittest.mock import patch

        _add_root(session, tmp_path / "movies")
        title = _create_title(session, title_name="Split")
        f1 = _write_file(tmp_path / "movies" / "FolderA" / "a.mkv")
        f2 = _write_file(tmp_path / "movies" / "FolderB" / "b.mkv")
        _attach_file(session, title, f1)
        _attach_file(session, title, f2)
        session.commit()

        with caplog.at_level("ERROR", logger="all_togetharr.catalog"):
            real_remove = os.remove

            def flaky_remove(path):
                # Delete the first file for real, fail on the second.
                if str(path).endswith("a.mkv"):
                    real_remove(path)
                else:
                    raise OSError("read-only")

            with patch(
                "all_togetharr.catalog.title_removal.os.remove",
                side_effect=flaky_remove,
            ):
                response = admin.delete("/api/v1/titles/1?delete_files=1")

        assert response.status_code == 500
        assert set(response.json()) == {"detail"}
        assert isinstance(response.json()["detail"], str)
        assert session.get(Title, 1) is not None  # rolled back
        assert not os.path.exists(f1)             # really deleted before the failure
        assert os.path.exists(f2)                 # the failing file survives
        # Rule G: the error line names exactly what was already deleted.
        errors = [
            r for r in caplog.records
            if r.levelname == "ERROR" and r.name == "all_togetharr.catalog"
        ]
        assert errors, "expected an ERROR log on all_togetharr.catalog"
        line = errors[-1].getMessage()
        assert f1 in line
        assert "id=1" in line
        assert "Split" in line


# ===========================================================================
# Client step and 502 contract
# ===========================================================================


class TestClientRemoval:
    def test_unfinished_and_completed_flags(self, admin, session):
        _save_client_config(admin)
        title = _create_title(session)
        _create_download(session, title, state="downloading", client_hash="h1")
        _create_download(session, title, state="completed", client_hash="h2")
        session.commit()

        fake = _FakeClient()
        _use_fake(admin, fake)

        assert admin.delete("/api/v1/titles/1").status_code == 200
        assert sorted(fake.removes) == [("h1", True), ("h2", False)]

    def test_502_body_is_flat(self, admin, session, tmp_path):
        _save_client_config(admin)
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "Test Movie" / "movie.mkv")
        _attach_file(session, title, f)
        _create_download(session, title, state="downloading", client_hash="h1")
        job = _create_job(session, 1)
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        _use_fake(admin, fake)

        response = admin.delete("/api/v1/titles/1?delete_files=1")
        assert response.status_code == 502
        body = response.json()
        assert set(body) == {"detail", "error_kind"}
        assert isinstance(body["detail"], str)
        assert body["error_kind"] == "client_unreachable"
        # The media file was already deleted before the client step.
        assert "The files were deleted" in body["detail"]

        # The title and job are kept; the file is gone (cannot be undone).
        assert session.get(Title, 1) is not None
        assert not os.path.exists(f)
        assert session.get(Job, job.id).status == JobStatus.PENDING
        assert fake.closed is True

    def test_client_build_error_502_flat(self, admin, session):
        from unittest.mock import patch

        with patch(
            "all_togetharr.catalog.routes.build_client",
            side_effect=DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED),
        ):
            response = admin.delete("/api/v1/titles/1")
        assert response.status_code == 502
        body = response.json()
        assert set(body) == {"detail", "error_kind"}
        assert isinstance(body["detail"], str)
        assert body["error_kind"] == "client_unauthorized"

    def test_no_client_configured_still_deletes(self, admin, session):
        _create_title(session)
        session.commit()
        assert admin.delete("/api/v1/titles/1").status_code == 200
        assert session.get(Title, 1) is None

    def test_qbittorrent_real_client(self, admin, session):
        """The real QBittorrentClient drives a successful delete."""
        _save_client_config(admin)
        title = _create_title(session)
        _create_download(session, title, client_hash="gone1234")
        session.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/auth/login"):
                return httpx.Response(200, text="Ok.")
            if request.url.path.endswith("/api/v2/torrents/delete"):
                return httpx.Response(200, text="Ok.")
            return httpx.Response(500, text="Unexpected call")

        from unittest.mock import patch

        admin.app.state._mock_patch = patch(
            "all_togetharr.catalog.routes.build_client",
            return_value=QBittorrentClient(
                "http://qbittorrent:8080", "admin", "pass",
                transport=httpx.MockTransport(handler),
            ),
        )
        admin.app.state._mock_patch.start()

        assert admin.delete("/api/v1/titles/1").status_code == 200
        assert session.get(Title, 1) is None


# ===========================================================================
# Pending job cancellation
# ===========================================================================


class TestJobCancellation:
    def test_pending_cancelled_others_kept(self, admin, session):
        _create_title(session, title_id=1)
        other = _create_title(session, title_id=2, title_name="Other")
        mine = _create_job(session, 1)
        theirs = _create_job(session, 2)
        running = _create_job(session, 1, status=JobStatus.RUNNING)
        session.commit()
        assert other.id == 2

        assert admin.delete("/api/v1/titles/1").status_code == 200

        assert session.get(Job, mine.id).status == JobStatus.FAILED
        assert session.get(Job, theirs.id).status == JobStatus.PENDING
        assert session.get(Job, running.id).status == JobStatus.RUNNING

    def test_payload_title_id_matched_robustly(self, admin, session):
        """A string payload title_id still matches (int coercion)."""
        _create_title(session)
        job = Job(
            name="auto_search_title",
            payload={"title_id": "1"},
            status=JobStatus.PENDING,
            run_at=datetime.now(UTC),
        )
        junk = Job(
            name="auto_search_title",
            payload={"title_id": "not-a-number"},
            status=JobStatus.PENDING,
            run_at=datetime.now(UTC),
        )
        session.add(job)
        session.add(junk)
        session.commit()

        assert admin.delete("/api/v1/titles/1").status_code == 200
        assert session.get(Job, job.id).status == JobStatus.FAILED
        assert session.get(Job, junk.id).status == JobStatus.PENDING


# ===========================================================================
# Delete preview = what DELETE does (one code path)
# ===========================================================================


class TestPreviewMatchesDelete:
    def test_preview_counts_and_folder(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "Test Movie" / "movie.mkv")
        _attach_file(session, title, f)
        _create_download(session, title, client_hash="h1")
        session.commit()

        body = _preview(admin)
        assert body["name"] == "Test Movie"
        assert body["type"] == "movie"
        assert body["file_count"] == 1
        assert body["size_bytes"] == os.path.getsize(f)
        assert body["folder"] == os.path.join(
            os.path.realpath(str(tmp_path / "movies")), "Test Movie"
        )
        assert body["active_downloads"] == 1

        # DELETE really removes exactly that folder and nothing else.
        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200
        assert not os.path.exists(body["folder"])

    def test_preview_folder_null_when_files_only(self, admin, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        target = tmp_path / "movies" / "Target"
        f = _write_file(target / "movie.mkv")
        (tmp_path / "movies" / "Test Movie").symlink_to(target)
        _attach_file(
            session, title,
            str(tmp_path / "movies" / "Test Movie" / "movie.mkv"), size=1024,
        )
        session.commit()

        body = _preview(admin)
        assert body["folder"] is None  # files-only: nothing is rmtree'd

        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 200
        assert target.is_dir()
        assert not os.path.exists(f)

    def test_preview_folder_null_when_file_outside_root(
        self, admin, session, tmp_path
    ):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "Test Movie" / "movie.mkv")
        _attach_file(session, title, f)
        outside = str(tmp_path / "elsewhere" / "extra.mkv")
        _write_file(outside)
        _attach_file(session, title, outside)
        session.commit()

        body = _preview(admin)
        assert body["folder"] is None

        # DELETE refuses (409) and keeps everything.
        assert admin.delete("/api/v1/titles/1?delete_files=1").status_code == 409
        assert os.path.exists(f)
        assert (tmp_path / "movies" / "Test Movie").is_dir()

    def test_preview_no_files(self, admin, session):
        _create_title(session)
        session.commit()
        body = _preview(admin)
        assert body["file_count"] == 0
        assert body["folder"] is None

    def test_preview_404(self, admin):
        assert admin.get("/api/v1/titles/999/delete-preview").status_code == 404


# ===========================================================================
# Service-layer plan tests
# ===========================================================================


class TestPlanUnit:
    def test_plan_folder_matches_delete(self, client, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        f = _write_file(tmp_path / "movies" / "Test Movie" / "movie.mkv")
        _attach_file(session, title, f)
        session.commit()

        plan = build_deletion_plan(session, title)
        assert plan.folder == os.path.join(
            os.path.realpath(str(tmp_path / "movies")), "Test Movie"
        )
        assert plan.files == [os.path.realpath(f)]

        result = delete_title(session, 1, None, delete_files=True)
        # Rule G: exactly the paths deleted — the media file and the folder.
        assert result["files_deleted"] == [os.path.realpath(f)]
        assert result["folder_deleted"] == plan.folder
        assert result["deleted"] == [os.path.realpath(f), plan.folder]
        assert result["leftovers"] == []
        assert result["warning"] is None

    def test_plan_files_only_on_symlink(self, client, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        target = tmp_path / "movies" / "Target"
        f = _write_file(target / "movie.mkv")
        (tmp_path / "movies" / "Test Movie").symlink_to(target)
        _attach_file(
            session, title,
            str(tmp_path / "movies" / "Test Movie" / "movie.mkv"), size=1024,
        )
        session.commit()

        plan = build_deletion_plan(session, title)
        assert plan.folder is None
        assert plan.files == [os.path.realpath(f)]

        result = delete_title(session, 1, None, delete_files=True)
        assert result["files_deleted"] == [os.path.realpath(f)]
        assert target.is_dir()

    def test_plan_outside_root_raises(self, client, session, tmp_path):
        root = _add_root(session, tmp_path / "movies")
        title = _create_title(session, root=root)
        _attach_file(session, title, str(tmp_path / "outside.mkv"), size=1)
        with pytest.raises(FileOutsideRootError):
            build_deletion_plan(session, title)

    def test_service_not_found(self, client, session):
        with pytest.raises(TitleNotFoundError):
            delete_title(session, 999, None, delete_files=False)
