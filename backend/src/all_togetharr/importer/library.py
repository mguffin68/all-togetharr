"""Library import helpers — adopt an existing movie library in place."""

import logging
import re
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.service import (
    AddTitleValidationError,
    TitleExistsError,
    add_title,
)
from all_togetharr.decisions.engine import normalise_title
from all_togetharr.decisions.parser import QUALITY_NAMES, parse_release
from all_togetharr.importer.files import (
    VIDEO_EXTENSIONS,
    ImportFailure,
    list_videos,
    pick_main_video,
)
from all_togetharr.importer.probe import MediaInfo, probe_file
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError
from all_togetharr.platform.jobs.queue import enqueue

logger = logging.getLogger("all_togetharr.importer.library")

_ID_TAG_RE = re.compile(
    r"[\{\[]\s*(tmdb|tmdbid|imdb|imdbid)\s*-\s*([^\}\]]+?)\s*[\}\]]",
    re.IGNORECASE,
)
_TVDB_TAG_RE = re.compile(
    r"[\{\[]\s*(tvdbid|tvdb)\s*-\s*([^\}\]]+?)\s*[\}\]]",
    re.IGNORECASE,
)
_GROUP_RE = re.compile(r"[\{\[][^\}\]]*[\}\]]")
_BRACKET_GROUP_RE = re.compile(r"\[([^\]]+)\]|\{([^}]+)\}")
_SAMPLE_RE = re.compile(r"(?i)\bsample\b")


def parse_folder_name(name: str) -> dict:
    """Parse a movie folder name into title, year, tmdb_id and imdb_id."""
    tmdb_id: int | None = None
    imdb_id: str | None = None

    def _sub(match: re.Match) -> str:
        nonlocal tmdb_id, imdb_id
        kind = match.group(1).lower()
        value = match.group(2).strip()
        if kind.startswith("tmdb"):
            try:
                tmdb_id = int(value)
            except ValueError:
                pass
        else:
            imdb_id = value
        return " "

    remaining = _ID_TAG_RE.sub(_sub, name)
    remaining = _GROUP_RE.sub(" ", remaining)
    parsed = parse_release(remaining)
    return {
        "title": parsed.title,
        "year": parsed.year,
        "tmdb_id": tmdb_id,
        "imdb_id": imdb_id,
    }


def parse_series_folder_name(name: str) -> dict:
    """Parse a TV series folder name into title, year, tmdb_id, tvdb_id and imdb_id."""
    tvdb_id: int | None = None

    def _tvdb_sub(match: re.Match) -> str:
        nonlocal tvdb_id
        value = match.group(2).strip()
        try:
            tvdb_id = int(value)
        except ValueError:
            pass
        return " "

    remaining = _TVDB_TAG_RE.sub(_tvdb_sub, name)
    parsed = parse_folder_name(remaining)
    parsed["tvdb_id"] = tvdb_id
    return parsed


def file_quality(path: Path | str) -> str:
    """Quality of a video file, falling back to a bracketed quality group."""
    p = Path(path)
    quality = parse_release(p.stem).quality
    if quality != "Unknown":
        return quality
    for match in _BRACKET_GROUP_RE.finditer(p.name):
        group = (match.group(1) if match.group(1) is not None else match.group(2)).strip()
        if group in QUALITY_NAMES:
            return group
    return "Unknown"


def _existing_file_paths(db: Session) -> set[str]:
    paths: set[str] = set()
    for mf in db.query(MediaFile).all():
        try:
            paths.add(Path(mf.path).resolve().as_posix())
        except OSError:
            continue
    return paths


def _movie_tmdb_ids(db: Session) -> set[int]:
    stmt = select(Title.tmdb_id).where(Title.type == TitleType.MOVIE)
    return set(db.scalars(stmt).all())


def _series_tmdb_ids(db: Session) -> set[int]:
    stmt = select(Title.tmdb_id).where(Title.type == TitleType.SERIES)
    return set(db.scalars(stmt).all())


def loose_file_count(root_path: Path | str) -> int:
    """Count loose video files directly in a root folder (samples excluded)."""
    count = 0
    try:
        entries = list(Path(root_path).iterdir())
    except OSError:
        return 0
    for entry in entries:
        if not entry.is_file():
            continue
        ext = entry.suffix.lower().lstrip(".")
        if ext not in VIDEO_EXTENSIONS:
            continue
        if _SAMPLE_RE.search(entry.stem):
            continue
        count += 1
    return count


def scan_root(db: Session, root_folder: RootFolder) -> list[dict]:
    """Scan a root folder for movie subdirectories and return scan items."""
    root_path = Path(root_folder.path).resolve()

    try:
        subdirs = [
            d for d in root_path.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        ]
    except OSError:
        subdirs = []
    subdirs.sort(key=lambda d: d.name.lower())

    existing_paths = _existing_file_paths(db)
    movie_tmdb_ids = _movie_tmdb_ids(db)

    items: list[dict] = []
    for sub in subdirs:
        try:
            video = pick_main_video(sub)
            size = video.stat().st_size
        except (ImportFailure, OSError):
            continue

        parsed = parse_folder_name(sub.name)
        quality = file_quality(video)
        status = "new"
        try:
            video_posix = video.resolve().as_posix()
        except OSError:
            video_posix = str(video)
        if video_posix in existing_paths:
            status = "in_library"
        elif parsed["tmdb_id"] is not None and parsed["tmdb_id"] in movie_tmdb_ids:
            status = "in_library"

        items.append({
            "folder": str(sub),
            "name": sub.name,
            "parsed_title": parsed["title"],
            "parsed_year": parsed["year"],
            "tmdb_id": parsed["tmdb_id"],
            "imdb_id": parsed["imdb_id"],
            "video_path": str(video),
            "size": size,
            "quality": quality,
            "status": status,
        })
    return items


def scan_series_root(db: Session, root_folder: RootFolder) -> list[dict]:
    """Scan a root folder for TV series subdirectories and return scan items."""
    root_path = Path(root_folder.path).resolve()

    try:
        subdirs = [
            d for d in root_path.iterdir()
            if d.is_dir() and not d.name.startswith(".")
        ]
    except OSError:
        subdirs = []
    subdirs.sort(key=lambda d: d.name.lower())

    existing_paths = _existing_file_paths(db)
    series_tmdb_ids = _series_tmdb_ids(db)

    items: list[dict] = []
    for sub in subdirs:
        try:
            videos = list_videos(sub)
        except (ImportFailure, OSError):
            continue

        parsed = parse_series_folder_name(sub.name)
        total_size = sum(v.stat().st_size for v in videos)

        status = "new"
        for v in videos:
            try:
                video_posix = v.resolve().as_posix()
            except OSError:
                continue
            if video_posix in existing_paths:
                status = "in_library"
                break
        if (
            status != "in_library"
            and parsed["tmdb_id"] is not None
            and parsed["tmdb_id"] in series_tmdb_ids
        ):
            status = "in_library"

        items.append({
            "folder": str(sub),
            "name": sub.name,
            "parsed_title": parsed["title"],
            "parsed_year": parsed["year"],
            "tmdb_id": parsed["tmdb_id"],
            "tvdb_id": parsed["tvdb_id"],
            "imdb_id": parsed["imdb_id"],
            "video_count": len(videos),
            "size": total_size,
            "video_path": None,
            "quality": None,
            "status": status,
        })
    return items


def _rank_candidates(candidates: list[dict], parsed_year: int | None) -> list[dict]:
    exact: list[dict] = []
    close: list[dict] = []
    rest: list[dict] = []
    for candidate in candidates:
        if parsed_year is not None and candidate["year"] is not None:
            if candidate["year"] == parsed_year:
                exact.append(candidate)
                continue
            if abs(candidate["year"] - parsed_year) <= 1:
                close.append(candidate)
                continue
        rest.append(candidate)
    return exact + close + rest


def suggest_matches(
    tmdb: TmdbClient, items: list[dict], title_type: TitleType = TitleType.MOVIE
) -> list[dict]:
    """Suggest TMDB matches for each parsed folder."""
    results: list[dict] = []
    for item in items:
        folder = item["folder"]
        title = item.get("title") or ""
        year = item.get("year")
        tmdb_id = item.get("tmdb_id")
        try:
            if tmdb_id is not None:
                details = tmdb.details(tmdb_id, title_type)
                candidates = [{
                    "tmdb_id": details.tmdb_id,
                    "name": details.name,
                    "year": details.year,
                    "poster_path": details.poster_path,
                }]
            else:
                search_results = tmdb.search(title, title_type)
                candidates = [{
                    "tmdb_id": r.tmdb_id,
                    "name": r.name,
                    "year": r.year,
                    "poster_path": r.poster_path,
                } for r in search_results]
                candidates = _rank_candidates(candidates, year)[:3]
        except TmdbError as exc:
            results.append({
                "folder": folder,
                "candidates": [],
                "confident": False,
                "error": exc.kind.value,
            })
            continue

        confident = False
        if candidates:
            top = candidates[0]
            confident = (
                normalise_title(top["name"]) == normalise_title(title)
                and top["year"] == year
            )
        results.append({
            "folder": folder,
            "candidates": candidates,
            "confident": confident,
            "error": None,
        })
    return results


def _find_root_folder(db: Session, folder_path: Path) -> RootFolder | None:
    resolved = folder_path.resolve()
    for root in db.query(RootFolder).all():
        try:
            root_path = Path(root.path).resolve()
        except OSError:
            continue
        if resolved == root_path or resolved.is_relative_to(root_path):
            return root
    return None


def adopt(
    db: Session,
    tmdb: TmdbClient,
    items: list[dict],
    *,
    monitored: bool,
    quality_profile_id: int | None = None,
    now=None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
) -> list[dict]:
    """Adopt existing movie folders as titles, keeping files in place."""
    existing_paths = _existing_file_paths(db)
    results: list[dict] = []

    for item in items:
        folder = item["folder"]
        tmdb_id = item["tmdb_id"]
        sp = db.begin_nested()
        try:
            folder_path = Path(folder).resolve()

            root = _find_root_folder(db, folder_path)
            if root is None:
                raise ImportFailure("not_in_root_folder")

            try:
                video = pick_main_video(folder_path)
            except ImportFailure as exc:
                raise ImportFailure("no_video") from exc

            video_posix = video.resolve().as_posix()
            if video_posix in existing_paths:
                raise ImportFailure("already_imported")

            existing_title = db.scalar(select(Title).where(
                Title.tmdb_id == tmdb_id, Title.type == TitleType.MOVIE,
            ))
            if existing_title is not None:
                raise ImportFailure("title_exists")

            title = add_title(
                db, tmdb, tmdb_id, TitleType.MOVIE,
                quality_profile_id=quality_profile_id,
                root_folder_id=root.id,
                status=TitleStatus.AVAILABLE,
            )
            title.monitored = monitored
            db.flush()

            quality = file_quality(video)
            mf = MediaFile(
                title_id=title.id,
                path=str(video),
                size=video.stat().st_size,
                quality=quality,
                custom_format_score=0,
            )
            db.add(mf)
            db.flush()

            try:
                info = prober(video)
                if info is not None:
                    mf.video_codec = info.video_codec
                    mf.resolution = info.resolution
                    mf.hdr = info.hdr
                    mf.audio = info.audio
                    mf.subtitle_languages = info.subtitle_languages
            except Exception:
                logger.warning("Failed to probe %s for media info", video, exc_info=True)

            record_event(db, title.id, HistoryEventType.IMPORTED, {
                "path": str(video),
                "mode": "existing",
                "quality": quality,
            })

            existing_paths.add(video_posix)
            results.append({"folder": folder, "ok": True, "title_id": title.id})
        except ImportFailure as exc:
            sp.rollback()
            results.append({"folder": folder, "ok": False, "error": exc.kind})
        except TitleExistsError:
            sp.rollback()
            results.append({"folder": folder, "ok": False, "error": "title_exists"})
        except AddTitleValidationError:
            sp.rollback()
            results.append({"folder": folder, "ok": False, "error": "invalid_input"})
        except TmdbError as exc:
            sp.rollback()
            results.append({"folder": folder, "ok": False, "error": exc.kind.value})
        except Exception:
            sp.rollback()
            logger.exception("Library import failed for %s", folder)
            results.append({"folder": folder, "ok": False, "error": "unexpected_error"})

    if any(r["ok"] for r in results):
        media_server = get_media_server_config(db)
        if media_server is not None and media_server.enabled:
            enqueue(db, "jellyfin_sync", max_attempts=1)

    db.commit()
    return results
