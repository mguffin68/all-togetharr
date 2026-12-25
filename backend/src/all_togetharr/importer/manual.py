"""Manual import helpers — scan directories and import files by hand."""

import os
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from all_togetharr.catalog.models import MediaFile, RootFolder, Title, TitleType
from all_togetharr.decisions.engine import normalise_title
from all_togetharr.decisions.parser import parse_release
from all_togetharr.downloads.models import RemotePathMapping
from all_togetharr.importer.files import (
    VIDEO_EXTENSIONS,
    ImportFailure,
)
from all_togetharr.importer.probe import MediaInfo, probe_file
from all_togetharr.importer.service import import_file

_SAMPLE_RE = re.compile(r"(?i)\bsample\b")


def allowed_roots(db: Session) -> list[Path]:
    """Return every registered root folder path and every remote mapping
    local path, resolved to a :class:`Path`."""
    roots: list[Path] = []
    for folder in db.query(RootFolder).all():
        p = Path(folder.path)
        resolved = p.resolve()
        if resolved.exists():
            roots.append(resolved)
    for mapping in db.query(RemotePathMapping).all():
        p = Path(mapping.local_path)
        resolved = p.resolve()
        if resolved.exists():
            roots.append(resolved)
    return roots


def is_allowed(path: Path, roots: list[Path]) -> bool:
    """Return ``True`` when *path* equals a root or is inside one.

    Uses resolved paths so ``..`` and symlinks that escape are rejected.
    """
    resolved = path.resolve()
    for root in roots:
        if resolved == root or resolved.is_relative_to(root):
            return True
    return False


def scan(db: Session, path: Path) -> list[dict]:
    """Scan *path* for video files and return metadata with suggestions.

    *path* must exist and be inside an allowed root.  Walks the directory
    (or takes a single file) and skips ``Sample`` directories/files the
    same way :func:`pick_main_video` does.  Returns a list sorted by path.
    """
    resolved = path.resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {path}")

    roots = allowed_roots(db)
    if not is_allowed(path, roots):
        raise PermissionError(
            "Path is not inside a root folder or download path"
        )

    # Collect video files
    video_files: list[Path] = []

    if resolved.is_file():
        ext = resolved.suffix.lower().lstrip(".")
        if ext in VIDEO_EXTENSIONS:
            stem = resolved.stem
            if _SAMPLE_RE.search(stem):
                return []
            video_files.append(resolved)
    else:
        for dirpath, dirnames, filenames in os.walk(resolved):
            # Prune sample directories
            dirnames[:] = [
                d for d in dirnames
                if d.lower() not in ("sample", "samples")
            ]
            for fname in sorted(filenames):
                stem = Path(fname).stem
                if _SAMPLE_RE.search(stem):
                    continue
                ext = Path(fname).suffix.lower().lstrip(".")
                if ext not in VIDEO_EXTENSIONS:
                    continue
                video_files.append(Path(dirpath) / fname)

    video_files.sort()

    # Build a lookup of existing MediaFile paths
    existing_paths: set[str] = set()
    for mf in db.query(MediaFile).all():
        existing_paths.add(Path(mf.path).resolve().as_posix())

    # Pre-fetch all titles for suggestions
    all_titles = db.query(Title).filter_by(type=TitleType.MOVIE).all()

    results: list[dict] = []
    for vf in video_files:
        parsed = parse_release(vf.stem)
        suggestions = _suggest_titles(all_titles, parsed.title, parsed.year)
        already_imported = vf.resolve().as_posix() in existing_paths

        results.append({
            "path": str(vf),
            "name": vf.name,
            "size": vf.stat().st_size,
            "parsed_title": parsed.title,
            "parsed_year": parsed.year,
            "quality": parsed.quality,
            "suggestions": suggestions,
            "already_imported": already_imported,
        })

    return results


def import_items(
    db: Session,
    items: list[dict],
    *,
    recycle_dir: Path,
    now: datetime | None = None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
) -> list[dict]:
    """Import a batch of files.

    Each item is ``{path, title_id}``.  One failure does not stop others.
    Uses a SAVEPOINT per item so failures roll back only that item.

    Returns a list of ``{path, title_id, ok, error, dest}`` in the same
    order as the input.
    """
    if now is None:
        now = datetime.now(UTC)

    roots = allowed_roots(db)
    results: list[dict] = []

    for item in items:
        filepath = Path(item["path"])
        title_id = item["title_id"]

        # Use a savepoint so one failure rolls back only this item
        sp = db.begin_nested()
        try:
            # Check path is allowed
            if not is_allowed(filepath, roots):
                raise ImportFailure("not_allowed")

            # Check file exists
            if not filepath.exists():
                raise ImportFailure("source_missing")

            # Check it's a video file
            if filepath.suffix.lower().lstrip(".") not in VIDEO_EXTENSIONS:
                raise ImportFailure("not_video")

            # Check title exists
            title = db.get(Title, title_id)
            if title is None:
                raise ImportFailure("title_not_found")

            # Check title is a movie
            if title.type != TitleType.MOVIE:
                raise ImportFailure("not_a_movie")

            # Import the file
            result = import_file(
                db,
                title,
                filepath,
                quality=parse_release(filepath.stem).quality,
                format_score=0,
                release_name=filepath.stem,
                recycle_dir=recycle_dir,
                now=now,
                prober=prober,
                history_extra={"manual": True, "source_path": str(filepath)},
            )

            results.append({
                "path": str(filepath),
                "title_id": title_id,
                "ok": True,
                "error": None,
                "dest": result.path,
            })
        except ImportFailure as exc:
            sp.rollback()
            results.append({
                "path": str(filepath),
                "title_id": title_id,
                "ok": False,
                "error": exc.kind,
                "dest": None,
            })
        except Exception as exc:
            sp.rollback()
            results.append({
                "path": str(filepath),
                "title_id": title_id,
                "ok": False,
                "error": str(exc),
                "dest": None,
            })

    return results


def _suggest_titles(
    all_titles: list[Title],
    parsed_title: str,
    parsed_year: int | None,
) -> list[dict]:
    """Return up to 3 title suggestions matching *parsed_title*.

    First those with matching normalised title AND year within 1 year,
    then those with matching normalised title regardless of year. No
    duplicates.
    """
    normalised = normalise_title(parsed_title)
    if not normalised:
        return []

    seen_ids: set[int] = set()
    suggestions: list[dict] = []

    # First pass: title + year match
    for title in all_titles:
        if title.id in seen_ids:
            continue
        if normalise_title(title.name) == normalised:
            if title.year is not None and parsed_year is not None:
                if abs(title.year - parsed_year) <= 1:
                    seen_ids.add(title.id)
                    suggestions.append({
                        "title_id": title.id,
                        "name": title.name,
                        "year": title.year,
                    })
            elif title.year is None and parsed_year is None:
                seen_ids.add(title.id)
                suggestions.append({
                    "title_id": title.id,
                    "name": title.name,
                    "year": None,
                })

    # Second pass: title-only match
    for title in all_titles:
        if title.id in seen_ids:
            continue
        if normalise_title(title.name) == normalised:
            seen_ids.add(title.id)
            suggestions.append({
                "title_id": title.id,
                "name": title.name,
                "year": title.year,
            })
        if len(suggestions) >= 3:
            break

    return suggestions[:3]
