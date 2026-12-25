"""Library import helpers — adopt an existing TV series library in place."""

import logging
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    MonitorOption,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.monitoring import apply_monitor_option
from all_togetharr.catalog.service import (
    AddTitleValidationError,
    TitleExistsError,
    add_title,
)
from all_togetharr.decisions.episode_parser import parse_episode_info
from all_togetharr.downloads.episodes import episode_label
from all_togetharr.importer.files import (
    ImportFailure,
    list_videos,
)
from all_togetharr.importer.library import (
    _existing_file_paths,
    _find_root_folder,
    file_quality,
)
from all_togetharr.importer.probe import MediaInfo, probe_file
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError
from all_togetharr.platform.jobs.queue import enqueue

logger = logging.getLogger("all_togetharr.importer.library_series")

# Regex for extracting episode number from filename
_E_ONLY_RE = re.compile(r"(?i)(?:^|[\s._-])e(\d{1,3})(?=[\s._-]|$)")
# Standalone number: 1-3 digits preceded by separator/start, followed by separator/end
_STANDALONE_NUM_RE = re.compile(
    r"(?:^|[\s._-])(\d{1,3})(?=[\s._-]|$)"
)
# Bracket groups to strip before standalone search
_BRACKET_STRIP_RE = re.compile(r"[\[\(][^\]\)]*[\]\)]")
# Season folder name patterns
_SEASON_FOLDER_RE = re.compile(r"^Season\s+(\d{1,2})$", re.IGNORECASE)
_S_FOLDER_RE = re.compile(r"^S(\d{1,2})$", re.IGNORECASE)
_SPECIALS_RE = re.compile(r"^Specials$", re.IGNORECASE)


def _find_season_from_folder(video: Path, series_folder: Path) -> int | None:
    """Find season number from parent folders between video and series folder.

    Walks from the video's parent directory up to (but not including) the
    series folder, looking for folders named like ``Season 1``, ``Season 01``,
    ``S01`` (case-insensitive) or ``Specials`` (= 0).
    Returns the first match (nearest to the video file).
    """
    current = video.parent.resolve()
    series_resolved = series_folder.resolve()

    while True:
        if current == series_resolved:
            break
        if not current.is_dir():
            break
        if not resolved_is_inside(current, series_resolved):
            break

        name = current.name
        m = _SEASON_FOLDER_RE.match(name)
        if m:
            return int(m.group(1))
        s_match = _S_FOLDER_RE.match(name)
        if s_match:
            return int(s_match.group(1))
        if _SPECIALS_RE.match(name):
            return 0

        current = current.parent

    return None


def resolved_is_inside(child: Path, parent: Path) -> bool:
    """Check if *child* is inside or equal to *parent*."""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _extract_episode_number(name: str) -> int | None:
    """Extract episode number from a filename stem.

    Tries the E05 pattern first, then a standalone number pattern.
    The standalone search strips bracket/paren groups and takes the
    **last** remaining 1-3 digit number.
    """
    stem = Path(name).stem

    m = _E_ONLY_RE.search(stem)
    if m:
        return int(m.group(1))

    # Strip bracket/paren groups (quality tags, release groups, etc.)
    cleaned = _BRACKET_STRIP_RE.sub(" ", stem)
    matches = list(_STANDALONE_NUM_RE.finditer(cleaned))
    if matches:
        return int(matches[-1].group(1))

    return None


def adopt_series(
    db: Session,
    tmdb: TmdbClient,
    items: list[dict],
    *,
    monitor: MonitorOption = MonitorOption.none,
    quality_profile_id: int | None = None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
    today: date | None = None,
) -> list[dict]:
    """Adopt existing series folders as titles, keeping files in place."""
    existing_paths = _existing_file_paths(db)
    results: list[dict] = []

    if today is None:
        today = datetime.now(UTC).date()

    for item in items:
        folder = item["folder"]
        tmdb_id = item["tmdb_id"]
        sp = db.begin_nested()
        try:
            folder_path = Path(folder).resolve()

            # 1. Validate: root folder, videos exist, series doesn't exist
            root = _find_root_folder(db, folder_path)
            if root is None:
                raise ImportFailure("not_in_root_folder")

            try:
                videos = list_videos(folder_path)
            except ImportFailure as exc:
                raise ImportFailure("no_video") from exc

            existing_title = db.scalar(select(Title).where(
                Title.tmdb_id == tmdb_id, Title.type == TitleType.SERIES,
            ))
            if existing_title is not None:
                raise ImportFailure("title_exists")

            # 2. Add title (creates seasons/episodes from TMDB)
            title = add_title(
                db, tmdb, tmdb_id, TitleType.SERIES,
                quality_profile_id=quality_profile_id,
                root_folder_id=root.id,
                status=TitleStatus.AVAILABLE,
                monitor=monitor,
            )
            title.monitored = monitor is not MonitorOption.none
            db.flush()

            # 3. Match videos to episodes
            episodes_by_num: dict[tuple[int, int], Episode] = {}
            episodes_by_air_date: dict[date, list[Episode]] = {}
            for season in title.seasons:
                for ep in season.episodes:
                    episodes_by_num[(season.season_number, ep.episode_number)] = ep
                    if ep.air_date is not None:
                        episodes_by_air_date.setdefault(ep.air_date, []).append(ep)

            matched = 0
            unmatched: list[str] = []
            duplicates: list[str] = []
            linked_episode_ids: set[int] = set()

            for video in videos:
                video_resolved = video.resolve()
                video_resolved_posix = video_resolved.as_posix()

                # Check if already in media_files
                if video_resolved_posix in existing_paths:
                    rel_path = video_resolved.relative_to(folder_path).as_posix()
                    duplicates.append(rel_path)
                    continue

                # Parse episode info from filename
                info = parse_episode_info(video.name)

                # Determine matched episodes
                matched_eps: list[Episode] = []

                if info.air_date is not None:
                    # Daily series: match by air_date
                    matched_eps = episodes_by_air_date.get(info.air_date, [])
                elif info.episodes:
                    # Has episodes from parser
                    season_num = info.season
                    if season_num is None:
                        season_num = _find_season_from_folder(video, folder_path)

                    if season_num is not None:
                        for ep_num in info.episodes:
                            ep = episodes_by_num.get((season_num, ep_num))
                            if ep is not None:
                                matched_eps.append(ep)
                    # else: no season found, will be unmatched below
                else:
                    # No air_date, no episodes from parser.
                    # Only use parent folder season.
                    season_num = _find_season_from_folder(video, folder_path)
                    if season_num is not None:
                        ep_num = _extract_episode_number(video.name)
                        if ep_num is not None:
                            ep = episodes_by_num.get((season_num, ep_num))
                            if ep is not None:
                                matched_eps.append(ep)

                # Check for matches
                if not matched_eps:
                    rel_path = video_resolved.relative_to(folder_path).as_posix()
                    unmatched.append(rel_path)
                    continue

                # Check for duplicates (episode already linked in this item)
                is_duplicate = False
                for ep in matched_eps:
                    if ep.id in linked_episode_ids:
                        is_duplicate = True
                        break

                if is_duplicate:
                    rel_path = video_resolved.relative_to(folder_path).as_posix()
                    duplicates.append(rel_path)
                    continue

                # 4. Create MediaFile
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

                # Probe
                try:
                    probe_info = prober(video)
                    if probe_info is not None:
                        mf.video_codec = probe_info.video_codec
                        mf.resolution = probe_info.resolution
                        mf.hdr = probe_info.hdr
                        mf.audio = probe_info.audio
                        mf.subtitle_languages = probe_info.subtitle_languages
                except Exception:
                    logger.warning(
                        "Failed to probe %s for media info", video, exc_info=True,
                    )

                # Set file_id on covered episodes (multi-episode share one id)
                for ep in matched_eps:
                    ep.file_id = mf.id
                    linked_episode_ids.add(ep.id)

                # Record history event
                record_event(db, title.id, HistoryEventType.IMPORTED, {
                    "path": str(video),
                    "mode": "existing",
                    "quality": quality,
                    "episode_label": episode_label(matched_eps, False),
                })

                existing_paths.add(video_resolved_posix)
                matched += 1

            # 5. No match -> fail (rolls back title too)
            if matched == 0:
                raise ImportFailure("no_matching_files")

            # 6. Re-apply monitor if missing (episodes with files become unmonitored)
            if monitor is MonitorOption.missing:
                apply_monitor_option(title, monitor, today)
                db.flush()

            results.append({
                "folder": folder,
                "ok": True,
                "title_id": title.id,
                "matched": matched,
                "unmatched": unmatched,
                "duplicates": duplicates,
            })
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

    # 8. Sync job at the end
    if any(r["ok"] for r in results):
        media_server = get_media_server_config(db)
        if media_server is not None and media_server.enabled:
            enqueue(db, "jellyfin_sync", max_attempts=1)

    db.commit()
    return results
