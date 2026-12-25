"""Task 174a: single-file deletion plan and its safe delete.

Covers the two new helpers in ``all_togetharr.catalog.title_removal``:

- ``plan_file_deletion``: rules A and B for ONE file — the realpath of the
  file and the longest root that strictly contains it, or
  ``FileOutsideRootError`` when no root contains it.
- ``delete_planned_file``: rules E-G for ONE file — re-asserts containment,
  deletes only a regular non-symlink file, skips a missing file (None), and
  turns an ``OSError`` into ``TitleDeletionError`` with a readable detail.
"""

from __future__ import annotations

import os

import pytest

from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleType,
)
from all_togetharr.catalog.title_removal import (
    FileOutsideRootError,
    TitleDeletionError,
    delete_planned_file,
    plan_file_deletion,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _stop_job_runner(client):
    """Stop the app's background job runner so it cannot touch the test DB."""
    client.app.state.job_runner.stop()


def _add_root(client, path) -> RootFolder:
    """Register a root folder row (the directory must exist)."""
    os.makedirs(str(path), exist_ok=True)
    with client.app.state.session_factory() as db:
        root = RootFolder(path=str(path))
        db.add(root)
        db.commit()
        db.refresh(root)
        return root


def _add_file(client, *, path: str, size: int = 1024) -> MediaFile:
    """Attach a MediaFile row for an absolute path (the file may not exist)."""
    with client.app.state.session_factory() as db:
        title = Title(type=TitleType.MOVIE, tmdb_id=1, name="t")
        db.add(title)
        db.flush()
        mf = MediaFile(title_id=title.id, path=os.path.abspath(path), size=size)
        db.add(mf)
        db.commit()
        db.refresh(mf)
        return mf


def _write_file(path, data: bytes = b"x" * 1024) -> str:
    p = os.path.abspath(str(path))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(data)
    return p


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_plan_and_delete_a_file_inside_a_root(client, tmp_path):
    root = tmp_path / "root"
    _add_root(client, root)
    path = _write_file(root / "t" / "f.mkv")
    mf = _add_file(client, path=path)

    with client.app.state.session_factory() as db:
        placement = plan_file_deletion(db, mf)

    assert placement.file_real == os.path.realpath(path)
    assert placement.root_real == os.path.realpath(str(root))
    assert placement.first_component == "t"

    deleted = delete_planned_file(placement)

    assert deleted == os.path.realpath(path)
    assert not os.path.exists(path)


def test_file_outside_every_root_is_refused(client, tmp_path):
    root = tmp_path / "root"
    _add_root(client, root)
    path = _write_file(tmp_path / "elsewhere" / "f.mkv")
    mf = _add_file(client, path=path)

    with client.app.state.session_factory() as db:
        with pytest.raises(FileOutsideRootError):
            plan_file_deletion(db, mf)

    assert os.path.isfile(path)


def test_missing_file_is_skipped(client, tmp_path):
    root = tmp_path / "root"
    _add_root(client, root)
    missing = os.path.join(str(root), "t", "never-written.mkv")
    mf = _add_file(client, path=missing)

    with client.app.state.session_factory() as db:
        placement = plan_file_deletion(db, mf)

    assert delete_planned_file(placement) is None


def test_symlink_to_a_target_outside_the_root_is_refused(client, tmp_path):
    root = tmp_path / "root"
    _add_root(client, root)
    outside = _write_file(tmp_path / "outside.mkv")
    link = os.path.join(str(root), "t", "f.mkv")
    os.makedirs(os.path.dirname(link), exist_ok=True)
    os.symlink(outside, link)
    mf = _add_file(client, path=link)

    with client.app.state.session_factory() as db:
        with pytest.raises(FileOutsideRootError):
            plan_file_deletion(db, mf)

    assert os.path.isfile(outside)


def test_remove_error_raises_title_deletion_error(client, tmp_path, monkeypatch):
    root = tmp_path / "root"
    _add_root(client, root)
    path = _write_file(root / "t" / "f.mkv")
    mf = _add_file(client, path=path)

    def boom(_path):
        raise OSError(13, "Permission denied")

    monkeypatch.setattr("all_togetharr.catalog.title_removal.os.remove", boom)

    with client.app.state.session_factory() as db:
        placement = plan_file_deletion(db, mf)

    with pytest.raises(TitleDeletionError) as exc:
        delete_planned_file(placement)

    assert "Permission denied" in exc.value.detail
    assert os.path.isfile(path)
