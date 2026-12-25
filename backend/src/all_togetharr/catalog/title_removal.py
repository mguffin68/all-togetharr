"""Service logic for deleting a title (movie or series) completely.

This module is the backend for Issue #24 part B (Task 95a) and Issue #39
(Task 101).  It:

1. Builds and validates the file plan first (:func:`build_deletion_plan`) —
   the preview route and the delete route share that one code path.  A
   file outside every root aborts here (HTTP 409) with nothing touched.
2. Deletes the title's MEDIA FILES first (the verified realpaths from the
   plan).  If any media file cannot be deleted, the whole operation aborts
   before the download client or the database is touched (HTTP 500, DB
   rolled back) — the files already deleted are named in the log and in
   the detail, because they cannot be undone.
3. Only after every media file is gone: cancels pending jobs whose payload
   references the title, removes the title's downloads from the torrent
   client (reusing ``remove_from_client`` from
   ``all_togetharr.downloads.removal``), deletes the title row (cascades to
   seasons, episodes, files, downloads, releases, blocklist, requests,
   history) and commits.  A client failure here is HTTP 502 — the media
   files are already gone, so the detail says so and the title is kept;
   retrying works because missing files are skipped.
4. AFTER the commit, best-effort cleanup of the title folder (sidecars
   such as ``.trickplay``, ``.nfo``, images): ``shutil.rmtree`` with an
   ``onexc`` handler that records every path it cannot remove instead of
   raising.  If the folder still exists it is left in place — a failure
   here is a warning, never an error.

File-deletion safety rules (the plan is provably conservative; when in
doubt it degrades to files-only):

A. Every root is resolved with ``os.path.realpath``; duplicate realpaths
   are ignored.
B. Every media file is resolved with ``os.path.realpath`` and must be
   *strictly* inside a root (``os.path.commonpath`` equality, not string
   prefix, and never equal to the root itself).  With nested roots the
   LONGEST matching root wins.  A file in no root aborts the whole plan
   with ``FileOutsideRootError`` (HTTP 409) before anything is touched.
C. The title-folder candidate for a file is ``root_real`` joined with the
   first component of ``os.path.relpath(file_real, root_real)``.  A file
   sitting directly in the root (relpath of one component) has no title
   folder.
D. A folder is removed with ``shutil.rmtree`` only if every media file of
   the title maps to the same ``(root_real, first_component)``, the
   candidate is a real directory, is NOT a symlink (checked both on the
   original configured root path joined with the first component and on
   the realpath candidate), and is not the root itself.  Otherwise the
   plan is files-only.
E. Files-only deletion removes ``file_real`` (the verified realpath, never
   the stored original path), and only when it is a regular file and not
   a symlink.  Missing files are skipped.
F. Immediately before every deletion the path is re-asserted to be
   strictly inside a ``root_real``; a violation raises
   ``TitleDeletionError`` (HTTP 500, DB rolled back).
G. The result and the log report exactly the paths that were deleted.
"""

from __future__ import annotations

import logging
import os
import shutil
from dataclasses import dataclass, field
from typing import NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleType,
)
from all_togetharr.downloads.client import DownloadClient
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.removal import ClientError, remove_from_client
from all_togetharr.platform.jobs.models import Job, JobStatus

logger = logging.getLogger("all_togetharr.catalog")


class TitleNotFoundError(Exception):
    """The title does not exist."""


class FileOutsideRootError(Exception):
    """A file is not strictly inside any configured root folder."""

    def __init__(self, path: str) -> None:
        super().__init__(f"File outside every configured root folder: {path}")
        self.path = path


class TitleDeletionError(Exception):
    """Filesystem deletion failed or an unsafe path was caught late.

    The database transaction is rolled back before this is raised; the
    ``deleted`` list carries exactly the paths already removed from disk
    (partial disk deletion is possible).
    """

    def __init__(self, detail: str, deleted: list[str] | None = None) -> None:
        super().__init__(detail)
        self.detail = detail
        self.deleted = deleted or []


class _FilePlacement(NamedTuple):
    """Where one media file sits, resolved against the roots."""

    root_real: str          # the longest root strictly containing the file
    first_component: str    # first relpath component below root_real
    file_real: str          # os.path.realpath of the stored path
    stored_path: str        # the original stored path (for error messages)


@dataclass
class DeletionPlan:
    """The single source of truth for what deleting a title's files does.

    - ``files``: realpaths of every media file the title owns, in stable
      order (each strictly inside some root, guaranteed by the builder).
    - ``folder`` / ``folder_root``: the title folder ``shutil.rmtree``
      would remove, and the root it lives under; both ``None`` when the
      plan is files-only.
    """

    files: list[str]
    folder: str | None = None
    folder_root: str | None = None
    placements: list[_FilePlacement] = field(default_factory=list)


def _strictly_inside(root_real: str, path: str) -> bool:
    """True when ``path`` is ``root_real``-contained and not ``root_real``."""
    try:
        contained = os.path.commonpath([root_real, path]) == root_real
    except ValueError:
        # Different drives / mixed absolute-relative: not contained.
        return False
    return contained and path != root_real


def _resolve_roots(db: Session) -> list[str]:
    """Rule A: realpath of every RootFolder, duplicates dropped, stable."""
    roots: list[str] = []
    seen: set[str] = set()
    for folder in db.scalars(select(RootFolder)).all():
        root_real = os.path.realpath(folder.path)
        if root_real not in seen:
            seen.add(root_real)
            roots.append(root_real)
    return roots


def _place_file(file: MediaFile, roots: list[str]) -> _FilePlacement:
    """Rules B and C: locate one file; abort if it is in no root."""
    file_real = os.path.realpath(file.path)

    # Rule B: longest root_real that strictly contains the file.
    matched_root: str | None = None
    for root_real in roots:
        if not _strictly_inside(root_real, file_real):
            continue
        if matched_root is None or len(root_real) > len(matched_root):
            matched_root = root_real
    if matched_root is None:
        raise FileOutsideRootError(file.path)

    # Rule C: first relpath component below the winning root.  A file
    # sitting directly in the root (relpath of one component) has no
    # title folder — first_component is empty, which forces files-only.
    rel = os.path.relpath(file_real, matched_root)
    parts = rel.split(os.sep)
    first_component = parts[0] if len(parts) > 1 else ""
    return _FilePlacement(
        root_real=matched_root,
        first_component=first_component,
        file_real=file_real,
        stored_path=file.path,
    )


def _stored_view_is_clean(
    stored_path: str,
    first_component: str,
    root_real: str,
    configured_paths: list[str],
) -> bool:
    """True when one stored file path reaches the folder without symlinks.

    The unresolved path must sit under some configured root spelling whose
    realpath is ``root_real``, its first component below that root must be
    ``first_component``, and NO component below the root may be a symlink
    (rule D's islink check on the original configured root path, done
    thoroughly: it also catches a file stored through a symlink in a
    DIFFERENT root that happens to resolve into this one).
    """
    stored = os.path.abspath(stored_path)
    for configured in configured_paths:
        configured_abs = os.path.abspath(configured)
        if not _strictly_inside(configured_abs, stored):
            continue
        if os.path.realpath(configured_abs) != root_real:
            continue
        parts = os.path.relpath(stored, configured_abs).split(os.sep)
        if parts[0] != first_component:
            continue
        cursor = configured_abs
        for component in parts:
            cursor = os.path.join(cursor, component)
            if os.path.islink(cursor):
                break
        else:
            return True
    return False


def _folder_is_deletable(
    db: Session,
    root_real: str,
    folder: str,
    first_component: str,
    placements: list[_FilePlacement],
) -> bool:
    """Rule D checks for a folder candidate (everything is files-only otherwise)."""
    if folder == root_real:
        return False
    if not _strictly_inside(root_real, folder):
        return False
    if not os.path.isdir(folder):
        return False
    # The realpath candidate itself must not be a symlink.
    if os.path.islink(folder):
        return False
    # Every file must reach this folder cleanly: stored unresolved path
    # under a configured root spelling of the same real root, same first
    # component, and no symlinked component on the way.
    configured_paths = [row.path for row in db.scalars(select(RootFolder)).all()]
    return all(
        _stored_view_is_clean(
            p.stored_path, first_component, root_real, configured_paths
        )
        for p in placements
    )


def build_deletion_plan(db: Session, title: Title) -> DeletionPlan:
    """The one and only file plan for a title (rules A–D).

    Both ``GET /titles/{id}/delete-preview`` and
    ``DELETE /titles/{id}?delete_files=true`` use this, so the preview's
    ``folder`` is exactly what DELETE would remove (``None`` for
    files-only).

    Raises ``FileOutsideRootError`` if any file is in no root; nothing
    must be deleted then.
    """
    roots = _resolve_roots(db)
    placements = [_place_file(f, roots) for f in title.files]

    plan = DeletionPlan(files=[p.file_real for p in placements],
                        placements=placements)
    if not placements:
        return plan

    # Rule D: every file must map to the same (root_real,
    # first_component), and no file may sit directly in the root (an
    # empty component means "no title folder", rule C).
    keys = {(p.root_real, p.first_component) for p in placements}
    if len(keys) != 1:
        return plan
    root_real, first_component = next(iter(keys))
    if not first_component:
        return plan
    candidate = os.path.join(root_real, first_component)
    if candidate == root_real:
        return plan
    if not _folder_is_deletable(
        db, root_real, candidate, first_component, placements
    ):
        return plan

    plan.folder = candidate
    plan.folder_root = root_real
    return plan


def plan_file_deletion(db: Session, file: MediaFile) -> _FilePlacement:
    """Rules A and B for one file: resolve it against the configured roots."""
    return _place_file(file, _resolve_roots(db))


def delete_planned_file(placement: _FilePlacement) -> str | None:
    """Rules E-G for one file. Returns the deleted realpath, or None.

    Missing files and symlinks are skipped (None). An OSError raises
    TitleDeletionError with a readable detail; nothing else is touched.
    """
    # Rule F: re-assert containment immediately before the deletion.
    if not _strictly_inside(placement.root_real, placement.file_real):
        raise TitleDeletionError(
            f"Refusing to delete path outside a root: {placement.file_real}"
        )
    # Rule E: only real regular files, never symlinks; missing files are
    # simply skipped.
    if not os.path.isfile(placement.file_real) or os.path.islink(placement.file_real):
        return None
    try:
        os.remove(placement.file_real)
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise TitleDeletionError(
            f"Couldn't delete {placement.file_real}: {reason}. Nothing else was changed."
        ) from None
    return placement.file_real


def _delete_media_files(plan: DeletionPlan) -> list[str]:
    """Rules E–G: delete the plan's media files, return exactly what was removed.

    Missing files are skipped.  Any filesystem error raises
    ``TitleDeletionError`` with the detail readable for a human and the
    paths already deleted (which cannot be undone); the caller rolls the
    database back and must not touch the client or the DB.
    """
    deleted: list[str] = []
    for file_real in plan.files:
        # Rule F: re-assert containment immediately before the deletion.
        if not any(
            _strictly_inside(p.root_real, file_real)
            for p in plan.placements
        ):
            raise TitleDeletionError(
                f"Refusing to delete path outside a root: {file_real}",
                deleted,
            )
        # Rule E: only real regular files, never symlinks; missing
        # files are simply skipped.
        if not os.path.isfile(file_real) or os.path.islink(file_real):
            continue
        try:
            os.remove(file_real)
        except OSError as exc:
            reason = exc.strerror or str(exc)
            detail = f"Couldn't delete {file_real}: {reason}. Nothing else was changed."
            if deleted:
                detail += f" Already deleted: {', '.join(deleted)}."
            raise TitleDeletionError(detail, deleted) from None
        deleted.append(file_real)
    return deleted


def _cleanup_folder(folder: str, folder_root: str) -> tuple[bool, list[str], list[str]]:
    """Best-effort removal of the title folder after the commit.

    ``shutil.rmtree`` with an ``onexc`` handler records every path it
    cannot remove instead of raising; the folder is left in place when it
    still exists.  Never raises.  Returns ``(removed, leftovers, reasons)``
    where ``removed`` is True only when the folder is gone, and
    ``leftovers``/``reasons`` describe what could not be removed.
    """
    leftovers: list[str] = []
    reasons: list[str] = []

    def _onexc(func, path, exc) -> None:
        leftovers.append(path)
        reasons.append(exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc))

    try:
        # Rule F: re-assert containment immediately before deleting.
        if not _strictly_inside(folder_root, folder):
            raise TitleDeletionError(
                f"Refusing to delete path outside a root: {folder}"
            )
        if os.path.isdir(folder) and not os.path.islink(folder):
            shutil.rmtree(folder, onexc=_onexc)
    except Exception as exc:
        leftovers.append(folder)
        reasons.append(
            exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        )
    if os.path.exists(folder):
        return False, leftovers, reasons
    return True, leftovers, reasons


def _load_title_with_relations(db: Session, title_id: int) -> Title:
    """Load a title and eagerly load the relations the plan needs."""
    title = db.execute(
        select(Title)
        .options(
            selectinload(Title.files),
            selectinload(Title.seasons),
        )
        .where(Title.id == title_id)
    ).scalar_one_or_none()
    if title is None:
        raise TitleNotFoundError(title_id)
    return title


def _load_downloads_for_title(db: Session, title_id: int) -> list[Download]:
    """Load all downloads for a title."""
    return db.scalars(
        select(Download).where(Download.title_id == title_id)
    ).all()


def _job_targets_title(job: Job, title_id: int) -> bool:
    """True when the job payload's title_id matches, coerced via int().

    Payload JSON can carry the id as an int, a numeric string, or a
    float; anything else (missing, non-numeric) is not a match.
    """
    payload = job.payload if isinstance(job.payload, dict) else {}
    raw = payload.get("title_id")
    try:
        return int(raw) == title_id
    except (TypeError, ValueError):
        return False


def _cancel_pending_jobs(db: Session, title_id: int) -> int:
    """Cancel (set FAILED) all pending jobs for this title.

    Returns the number of jobs cancelled.  Running jobs are left alone
    (they are in-flight and should finish or be killed by the runner).
    Chosen representation of "cancelled": status FAILED, rows kept.
    """
    cancelled = 0
    for job in db.scalars(
        select(Job).where(Job.status == JobStatus.PENDING)
    ).all():
        if _job_targets_title(job, title_id):
            job.status = JobStatus.FAILED
            cancelled += 1
    return cancelled


def _remove_active_downloads(
    db: Session,
    title: Title,
    client: DownloadClient | None,
) -> list[Download]:
    """Remove every download with a client_hash from the torrent client.

    For unfinished downloads (state != "completed") ``delete_files=True``
    is passed; for completed downloads ``delete_files=False`` because the
    imported file's source is handled by the disk-deletion step.

    If the torrent is already gone from the client the call is a no-op
    (same semantics as ``remove_from_client``).  Any other client error
    is re-raised as ``ClientError``.

    Returns the list of downloads that were removed from the client.
    """
    if client is None:
        return []

    removed: list[Download] = []
    for download in _load_downloads_for_title(db, title.id):
        if not download.client_hash:
            continue
        delete_files = download.state != "completed"
        remove_from_client(client, download, delete_files=delete_files)
        removed.append(download)
    return removed


def delete_title(
    db: Session,
    title_id: int,
    client: DownloadClient | None,
    delete_files: bool = False,
) -> dict:
    """Delete a title completely.

    Steps (in order):
    a. Load the title and compute the file plan FIRST — an outside-root
       file aborts here (409) with nothing removed from the client, the
       jobs, or the disk.
    b. If delete_files: delete the media files (the verified realpaths
       from the plan).  If any media file cannot be deleted, abort before
       the client or the DB is touched (500, DB rolled back); the files
       already deleted are logged and named in the detail, because they
       cannot be undone.
    c. Cancel pending jobs for this title.
    d. Remove active downloads from the client.  A client failure here is
       502 — the media files are already gone, so the detail says so and
       the title is kept (DB rolled back); retrying works because missing
       files are skipped.
    e. Delete the title row (cascades to all children) and commit.
    f. AFTER the commit, best-effort cleanup of the title folder (sidecars
       such as .trickplay): rmtree with an onexc handler that records
       every path it cannot remove instead of raising.  Never raises.

    Returns a dict with keys:
    - "title_id": int
    - "title_name": str
    - "delete_files": bool
    - "files_deleted": list[str]  (media files removed — rule G)
    - "folder_deleted": str | None  (the folder, when fully removed)
    - "deleted": list[str]  (media files + the folder, exactly what was removed)
    - "leftovers": list[str]  (paths that could not be removed)
    - "warning": str | None  (readable sentence when leftovers remain)
    - "jobs_cancelled": int
    - "downloads_removed": int

    Raises:
    - TitleNotFoundError: title does not exist.
    - ClientError: client removal failed (title kept, files may be gone).
    - FileOutsideRootError: file outside root with delete_files=True.
    - TitleDeletionError: filesystem deletion raised (DB rolled back).
    """
    title = _load_title_with_relations(db, title_id)
    title_name = title.name

    # Step a: the plan is computed before anything is touched, so a
    # FileOutsideRootError here leaves the client, the jobs, and the
    # disk completely untouched.
    plan: DeletionPlan | None = None
    if delete_files:
        plan = build_deletion_plan(db, title)

    # Step b: delete the media files first.  On failure the DB is rolled
    # back and nothing else is touched; log exactly what was already
    # deleted before the failure (it cannot be undone).
    files_deleted: list[str] = []
    if plan is not None:
        try:
            files_deleted = _delete_media_files(plan)
        except TitleDeletionError as exc:
            db.rollback()
            logger.error(
                "Title deletion failed; database rolled back. "
                "Title id=%s name=%r. Paths already deleted: %s",
                title_id,
                title_name,
                ", ".join(exc.deleted) or "(none)",
                extra={
                    "title_id": title_id,
                    "title_name": title_name,
                    "files_deleted": exc.deleted,
                },
            )
            raise

    # Step c: Cancel pending jobs.
    jobs_cancelled = _cancel_pending_jobs(db, title_id)

    # Step d: Remove active downloads from client.  On failure the DB is
    # rolled back (the title is kept) and the detail says the media files
    # are already gone — the caller must not claim nothing was changed.
    downloads_removed = 0
    if client is not None:
        try:
            removed = _remove_active_downloads(db, title, client)
            downloads_removed = len(removed)
        except ClientError as exc:
            if files_deleted:
                logger.warning(
                    "Title deletion failed at the client step; "
                    "the media files are already deleted. "
                    "Title id=%s name=%r. Paths deleted: %s",
                    title_id,
                    title_name,
                    ", ".join(files_deleted),
                    extra={
                        "title_id": title_id,
                        "title_name": title_name,
                        "files_deleted": files_deleted,
                    },
                )
                raise ClientError(
                    detail=(
                        "The files were deleted, but the download client failed: "
                        f"{exc.detail}. The title was kept; try again."
                    ),
                    kind=exc.kind,
                ) from exc
            raise

    # Step e: Delete the title row (cascades to all children) and commit.
    db.delete(title)
    db.commit()

    # Step f: AFTER the commit, best-effort cleanup of the title folder.
    # Never raises — a failure here is a warning, not an error.
    folder_deleted: str | None = None
    leftovers: list[str] = []
    warning: str | None = None
    if plan is not None and plan.folder is not None:
        folder_removed, leftovers, reasons = _cleanup_folder(
            plan.folder, plan.folder_root
        )
        if folder_removed:
            folder_deleted = plan.folder
        if leftovers:
            reason = reasons[0] if reasons else "unknown error"
            if reason == "Permission denied":
                reason = "Permission denied (owned by another app, e.g. Jellyfin trickplay)"
            kind = "movie" if title.type == TitleType.MOVIE else "series"
            n = len(leftovers)
            warning = (
                f"Deleted the {kind}. Couldn't remove {n} leftover item"
                f"{'s' if n != 1 else ''} in {plan.folder}: {reason}."
            )
            logger.warning(
                "Title deleted; leftover items remain. Title id=%s name=%r. "
                "Leftovers: %s",
                title_id,
                title_name,
                ", ".join(leftovers),
                extra={
                    "title_id": title_id,
                    "title_name": title_name,
                    "leftovers": leftovers,
                },
            )

    deleted = list(files_deleted)
    if folder_deleted is not None:
        deleted.append(folder_deleted)

    logger.info(
        "Title deleted",
        extra={
            "title_id": title_id,
            "title_name": title_name,
            "delete_files": delete_files,
            "files_deleted": files_deleted,
            "folder_deleted": folder_deleted,
            "deleted": deleted,
            "leftovers": leftovers,
            "jobs_cancelled": jobs_cancelled,
            "downloads_removed": downloads_removed,
        },
    )

    return {
        "title_id": title_id,
        "title_name": title_name,
        "delete_files": delete_files,
        "files_deleted": files_deleted,
        "folder_deleted": folder_deleted,
        "deleted": deleted,
        "leftovers": leftovers,
        "warning": warning,
        "jobs_cancelled": jobs_cancelled,
        "downloads_removed": downloads_removed,
    }
