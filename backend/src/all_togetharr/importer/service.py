"""Import service — moves completed downloads into the library."""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.engine import normalise_title
from all_togetharr.decisions.parser import parse_release
from all_togetharr.downloads.episodes import episode_label
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.downloads.service import build_client, to_local_path
from all_togetharr.importer.files import (
    ImportFailure,
    list_videos,
    pick_main_video,
    place_file,
    recycle,
)
from all_togetharr.importer.naming import (
    DEFAULT_EPISODE_TEMPLATE,
    DEFAULT_MOVIE_TEMPLATE,
    EpisodeNamingContext,
    NamingContext,
    build_episode_path,
    build_movie_path,
)
from all_togetharr.importer.probe import MediaInfo, probe_file
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.notifications.events import notify, notify_open_requesters, notify_requesters
from all_togetharr.platform.jobs.queue import enqueue

logger = logging.getLogger("all_togetharr.jobs.import_download")


@dataclass(frozen=True)
class ImportResult:
    """Result of a single-file import."""

    path: str
    mode: str
    replaced: list[str]


def _probe_and_fill(db: Session, file: MediaFile, dest: Path,
                    prober: Callable[[Path], MediaInfo | None]) -> None:
    """Probe *dest* and fill codec info on *file*. Logs on exception."""
    try:
        info = prober(dest)
        if info is not None:
            file.video_codec = info.video_codec
            file.resolution = info.resolution
            file.hdr = info.hdr
            file.audio = info.audio
            file.subtitle_languages = info.subtitle_languages
    except Exception:
        logger.warning("Failed to probe %s for media info", dest, exc_info=True)


def _derive_old_quality(qualities: list[str | None]) -> str:
    """Join unique non-empty qualities in order; fall back to "Unknown".

    Used for the upgrade notification's old-quality string. Never returns
    an empty value or the literal "None": a replaced file whose quality was
    never recorded reads as "Unknown".
    """
    unique: list[str] = []
    for q in qualities:
        if q and q not in unique:
            unique.append(q)
    return ", ".join(unique) if unique else "Unknown"


def import_file(
    db: Session,
    title: Title,
    video_path: Path,
    *,
    quality: str | None,
    format_score: int,
    release_name: str,
    recycle_dir: Path,
    template: str = DEFAULT_MOVIE_TEMPLATE,
    now: datetime | None = None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
    history_extra: dict | None = None,
) -> ImportResult:
    """Import a single video file into the library.

    Raises ``ImportFailure("no_root_folder")`` when the title has no usable
    root folder.
    """
    if now is None:
        now = datetime.now(UTC)

    # Check root folder
    if title.root_folder_id is None:
        raise ImportFailure("no_root_folder")

    root_folder = db.get(RootFolder, title.root_folder_id)
    if root_folder is None:
        raise ImportFailure("no_root_folder")

    # Build the destination path
    release_parse = parse_release(release_name)
    ctx = NamingContext(
        title=title.name,
        year=title.year,
        imdb_id=title.imdb_id,
        tmdb_id=title.tmdb_id,
        quality=quality,
        proper=release_parse.proper,
        repack=release_parse.repack,
        release_group=release_parse.group,
        ext=video_path.suffix.lower().lstrip("."),
    )

    relative_path = build_movie_path(template, ctx)
    dest = Path(root_folder.path) / relative_path

    # Recycle existing files
    replaced: list[str] = []
    replaced_qualities: list[str | None] = []
    existing_files = db.query(MediaFile).filter_by(
        title_id=title.id
    ).all()

    for mf in existing_files:
        existing_path = Path(mf.path)
        if existing_path.exists():
            if os.path.samefile(existing_path, video_path):
                continue
            recycle(existing_path, recycle_dir, now=now)
            replaced.append(mf.path)
            replaced_qualities.append(mf.quality)

    # Delete old MediaFile rows
    for mf in existing_files:
        db.delete(mf)

    # Flush deletes before adding new rows to avoid UNIQUE constraint issues
    db.flush()

    # Place the file
    if dest.exists() and not os.path.samefile(dest, video_path):
        recycle(dest, recycle_dir, now=now)
    mode = place_file(video_path, dest)

    # Add the new MediaFile
    new_file = MediaFile(
        title_id=title.id,
        path=str(dest),
        size=dest.stat().st_size,
        quality=quality,
        custom_format_score=format_score,
    )
    db.add(new_file)

    # Probe the file for media info
    _probe_and_fill(db, new_file, dest, prober)

    # Update title status
    title.status = TitleStatus.AVAILABLE

    # Record history
    payload = {
        "path": str(dest),
        "mode": mode,
        "quality": quality,
        "replaced": replaced,
    }
    if history_extra is not None:
        payload.update(history_extra)
    record_event(db, title.id, HistoryEventType.IMPORTED, payload)

    # Notification: a replacement import is an "upgrade", a first import an
    # "imported"; the two are mutually exclusive (Q1). A missing quality is
    # never printed as "None": on a first import the Quality line/field is
    # omitted, on an upgrade the new quality reads "Unknown".
    if replaced:
        old_quality = _derive_old_quality(replaced_qualities)
        new_quality = quality or "Unknown"
        quality_str = f"{old_quality} → {new_quality}"
        event = "upgrade"
        detail = f"Quality: {quality_str}"
        fields = [("Quality", quality_str)]
    else:
        event = "imported"
        detail = f"Quality: {quality}" if quality else None
        fields = [("Quality", quality)] if quality else []

    notify(
        db, event, title,
        detail=detail,
        fields=fields,
    )

    db.flush()

    # Mark request available if the title is now complete.
    from all_togetharr.requests.service import mark_available_requests
    changed = mark_available_requests(db, title, now=now)
    if changed:
        user_names = ", ".join(
            r.user.name
            for r in changed
            if r.user is not None and r.user.name
        )
        notify(db, "available", title, user_name=user_names)
        notify_requesters(
            db, "available", title,
            [r.user for r in changed if r.user is not None],
        )

    # Enqueue a Jellyfin refresh when a server is configured and enabled.
    media_server = get_media_server_config(db)
    if media_server is not None and media_server.enabled:
        enqueue(
            db,
            "jellyfin_refresh",
            payload={"path": str(dest)},
            max_attempts=3,
        )

    return ImportResult(path=str(dest), mode=mode, replaced=replaced)


def import_episode_file(
    db: Session,
    title: Title,
    video_path: Path,
    episodes: list[Episode],
    *,
    quality: str,
    format_score: int,
    release_name: str,
    recycle_dir: Path,
    template: str = DEFAULT_EPISODE_TEMPLATE,
    now: datetime | None = None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
    history_extra: dict | None = None,
) -> ImportResult:
    """Import an episode (or multi-episode) file into the library.

    Raises ``ValueError`` when preconditions are not met, or
    ``ImportFailure("no_root_folder")`` when the title has no usable
    root folder.
    """
    if now is None:
        now = datetime.now(UTC)

    # Preconditions
    if title.type != TitleType.SERIES:
        raise ValueError("import_episode_file requires a series title")

    if not episodes:
        raise ValueError("episodes must not be empty")

    first_season = episodes[0].season_number
    for ep in episodes:
        if ep.title_id != title.id:
            raise ValueError(
                f"All episodes must belong to title {title.id}, "
                f"got episode {ep.id} with title_id {ep.title_id}"
            )
        if ep.season_number != first_season:
            raise ValueError(
                f"All episodes must be in season {first_season}, "
                f"got episode {ep.id} in season {ep.season_number}"
            )

    # Check root folder
    if title.root_folder_id is None:
        raise ImportFailure("no_root_folder")

    root_folder = db.get(RootFolder, title.root_folder_id)
    if root_folder is None:
        raise ImportFailure("no_root_folder")

    # Build destination path
    release_parse = parse_release(release_name)
    ctx = EpisodeNamingContext(
        series_title=title.name,
        series_year=title.year,
        season=first_season,
        episodes=[(ep.episode_number, ep.name) for ep in episodes],
        quality=quality,
        proper=release_parse.proper,
        repack=release_parse.repack,
        release_group=release_parse.group,
        ext=video_path.suffix.lower().lstrip("."),
        imdb_id=title.imdb_id,
        tmdb_id=title.tmdb_id,
    )

    relative_path = build_episode_path(template, ctx)
    dest = Path(root_folder.path) / relative_path

    # Collect distinct MediaFiles referenced by covered episodes
    covered_file_ids: set[int] = set()
    covered_files: list[MediaFile] = []
    for ep in episodes:
        if ep.file_id is not None:
            if ep.file_id not in covered_file_ids:
                covered_file_ids.add(ep.file_id)
                covered_files.append(ep.file)

    # Determine which old files to recycle and delete
    replaced: list[str] = []
    replaced_qualities: list[str | None] = []
    files_to_delete: list[MediaFile] = []

    covered_ids = {ep.id for ep in episodes}

    for mf in covered_files:
        # Check if any episode NOT in episodes still points at this file
        other_episodes = db.query(Episode).filter(
            Episode.file_id == mf.id,
            Episode.id.notin_(covered_ids),
        ).all()
        still_used = len(other_episodes) > 0

        if still_used:
            # Keep the file on disk and keep the row
            continue
        else:
            files_to_delete.append(mf)
            existing_path = Path(mf.path)
            if existing_path.exists() and not os.path.samefile(existing_path, video_path):
                recycle(existing_path, recycle_dir, now=now)
                replaced.append(mf.path)
                replaced_qualities.append(mf.quality)

    # Order: delete old rows first, then flush
    for mf in files_to_delete:
        db.delete(mf)

    db.flush()

    # Recycle anything already at dest that is not the same file
    if dest.exists() and not os.path.samefile(dest, video_path):
        recycle(dest, recycle_dir, now=now)

    # Place the file
    mode = place_file(video_path, dest)

    # Add the new MediaFile
    new_file = MediaFile(
        title_id=title.id,
        path=str(dest),
        size=dest.stat().st_size,
        quality=quality,
        custom_format_score=format_score,
    )
    db.add(new_file)
    db.flush()

    # Probe the new file
    _probe_and_fill(db, new_file, dest, prober)

    # Set episode.file = new_file for each covered episode
    for ep in episodes:
        ep.file = new_file

    db.flush()

    # Record history
    episode_ids = sorted(ep.id for ep in episodes)
    label = episode_label(episodes, False)
    payload = {
        "path": str(dest),
        "mode": mode,
        "quality": quality,
        "replaced": replaced,
        "episode_ids": episode_ids,
        "episode_label": label,
    }
    if history_extra is not None:
        payload.update(history_extra)
    record_event(db, title.id, HistoryEventType.IMPORTED, payload)

    # Notification: a replacement import is an "upgrade", a first import an
    # "imported"; the two are mutually exclusive (Q1). Episode label rides on
    # both. A missing quality is never printed as "None": on a first import
    # the Quality line/field is omitted, on an upgrade the new quality reads
    # "Unknown".
    label = payload.get("episode_label")
    if replaced:
        old_quality = _derive_old_quality(replaced_qualities)
        new_quality = quality or "Unknown"
        quality_str = f"{old_quality} → {new_quality}"
        event = "upgrade"
        detail = f"Quality: {quality_str}"
        fields = [("Quality", quality_str)]
    else:
        event = "imported"
        detail = f"Quality: {quality}" if quality else None
        fields = [("Quality", quality)] if quality else []

    notify(
        db, event, title,
        label=label,
        detail=detail,
        fields=fields,
    )

    # Mark request available if the title is now complete.
    from all_togetharr.requests.service import mark_available_requests
    changed = mark_available_requests(db, title, now=now)
    if changed:
        user_names = ", ".join(
            r.user.name
            for r in changed
            if r.user is not None and r.user.name
        )
        notify(db, "available", title, user_name=user_names)
        notify_requesters(
            db, "available", title,
            [r.user for r in changed if r.user is not None],
        )

    return ImportResult(path=str(dest), mode=mode, replaced=replaced)


def _import_movie_download(
    db: Session,
    title: Title,
    download: Download,
    local_path: Path,
    recycle_dir: Path,
    template: str,
    now: datetime,
    prober: Callable[[Path], MediaInfo | None],
) -> None:
    """Movie branch of import_download."""
    video_path = pick_main_video(local_path)

    release_parse = parse_release(download.release_name)
    file_parse = parse_release(video_path.stem)

    normalised_title = normalise_title(title.name)
    normalised_release = normalise_title(release_parse.title)
    normalised_file = normalise_title(file_parse.title)

    if normalised_release != normalised_title and normalised_file != normalised_title:
        raise ImportFailure("title_mismatch")

    # Year check
    if (title.year is not None and release_parse.year is not None
            and file_parse.year is not None):
        release_year_ok = abs(release_parse.year - title.year) <= 1
        file_year_ok = abs(file_parse.year - title.year) <= 1
        if not (release_year_ok or file_year_ok):
            raise ImportFailure("title_mismatch")

    import_file(
        db,
        title,
        video_path,
        quality=download.quality,
        format_score=download.format_score,
        release_name=download.release_name,
        recycle_dir=recycle_dir,
        template=template,
        now=now,
        prober=prober,
        history_extra={"download_id": download.id},
    )

    download.imported_at = now
    download.error_kind = None
    db.flush()


def _import_series_download(
    db: Session,
    title: Title,
    download: Download,
    local_path: Path,
    recycle_dir: Path,
    now: datetime,
    prober: Callable[[Path], MediaInfo | None],
) -> None:
    """Series branch of import_download."""
    # 1. Linked episodes
    linked_episodes = (
        db.query(Episode)
        .join(DownloadEpisode)
        .filter(DownloadEpisode.download_id == download.id)
        .all()
    )
    if not linked_episodes:
        raise ImportFailure("no_episodes")

    # 2. Videos
    videos = list_videos(local_path)

    # 3. Title check
    normalised_title = normalise_title(title.name)
    release_parse_dl = parse_release(download.release_name)
    normalised_release = normalise_title(release_parse_dl.title)

    any_video_title_ok = any(
        normalise_title(parse_release(v.stem).title) == normalised_title
        for v in videos
    )
    if normalised_release != normalised_title and not any_video_title_ok:
        raise ImportFailure("title_mismatch")

    # 4. Two-pass approach: first collect all imports and skipped,
    #    then do all imports with skipped info in history_extra.

    # Pass 1: match videos to episodes
    series_type = title.series_type
    imports: list[tuple[Path, list[Episode]]] = []
    skipped: list[dict] = []

    matched_episode_ids: set[int] = set()

    for video in videos:
        parsed = parse_release(video.stem)

        # Find matching episodes
        if series_type == "daily" and parsed.air_date is not None:
            matched = [
                ep for ep in linked_episodes
                if ep.air_date == parsed.air_date
            ]
        elif parsed.season is not None and parsed.episodes:
            matched = [
                ep for ep in linked_episodes
                if ep.season_number == parsed.season
                and ep.episode_number in parsed.episodes
            ]
        else:
            matched = []

        # Fallback: exactly one video, matched nothing, parsed has no season/episode
        # info, and all linked share one season.
        if (not matched and len(videos) == 1
                and parsed.season is None and not parsed.episodes):
            seasons = {ep.season_number for ep in linked_episodes}
            if len(seasons) == 1:
                matched = list(linked_episodes)

        # Determine not-yet-imported episodes
        unmapped = [ep for ep in matched if ep.id not in matched_episode_ids]

        if not unmapped:
            if not matched:
                skipped.append({"file": video.name, "reason": "no_match"})
            elif matched:
                skipped.append({"file": video.name, "reason": "duplicate"})
            continue

        for ep in unmapped:
            matched_episode_ids.add(ep.id)

        imports.append((video, unmapped))

    if not imports:
        raise ImportFailure("no_matching_files")

    # Pass 2: import all
    history_extra = {"download_id": download.id}
    if skipped:
        history_extra["skipped"] = skipped

    first_result = None
    for video, episodes in imports:
        first_result = import_episode_file(
            db, title, video, episodes,
            quality=download.quality,
            format_score=download.format_score,
            release_name=download.release_name,
            recycle_dir=recycle_dir,
            now=now,
            prober=prober,
            history_extra=history_extra,
        )

    # Mark download as imported
    download.imported_at = now
    download.error_kind = None
    db.flush()

    # Jellyfin refresh: ONE job for the series folder
    media_server = get_media_server_config(db)
    if media_server is not None and media_server.enabled and first_result is not None:
        result_path = Path(first_result.path)
        root = db.get(RootFolder, title.root_folder_id)
        if root is not None:
            rel = result_path.relative_to(root.path)
            series_folder = Path(root.path) / rel.parts[0]
        else:
            series_folder = result_path
        enqueue(
            db,
            "jellyfin_refresh",
            payload={"path": str(series_folder)},
            max_attempts=3,
        )


def import_download(
    db: Session,
    download_id: int,
    *,
    secret_box,
    client_factory: Callable | None = None,
    recycle_dir: Path,
    template: str = DEFAULT_MOVIE_TEMPLATE,
    now: datetime | None = None,
    prober: Callable[[Path], MediaInfo | None] = probe_file,
) -> None:
    """Import a completed download into the library.

    This function is idempotent: if the download already has ``imported_at``
    set, or its state is not ``completed``, it returns without doing anything.
    """
    if now is None:
        now = datetime.now(UTC)

    # 1. Load the download
    download = db.get(Download, download_id)
    if download is None:
        logger.warning("Download %d not found", download_id)
        return

    # 2. Idempotency check
    if download.imported_at is not None or download.state != "completed":
        return

    # 3. Load the title
    title = db.get(Title, download.title_id)
    if title is None:
        logger.warning("Title %d not found for download %d", download.title_id, download_id)
        return

    try:
        # 3a. Check root folder
        if title.root_folder_id is None:
            raise ImportFailure("no_root_folder")

        root_folder = db.get(RootFolder, title.root_folder_id)
        if root_folder is None:
            raise ImportFailure("no_root_folder")

        # 3b. Build the client
        client = build_client(db, secret_box, factory=client_factory)
        if client is None:
            raise ImportFailure("no_client")

        # 3c. Look up the content in the client
        with client:
            content = client.get_by_tag(download.client_tag)

        if content is None:
            raise ImportFailure("missing_from_client")

        # 4. Map content path
        local_path = to_local_path(db, content.content_path)

        if title.type == TitleType.SERIES:
            _import_series_download(
                db, title, download, Path(local_path),
                recycle_dir, now, prober,
            )
        else:
            _import_movie_download(
                db, title, download, Path(local_path),
                recycle_dir, template, now, prober,
            )
    except ImportFailure as exc:
        logger.warning("Import failed for download %d: %s", download_id, exc.kind)
        _handle_failure(db, title, download, exc.kind, download.release_name)


def _handle_failure(
    db: Session,
    title: Title,
    download: Download,
    kind: str,
    release_name: str,
) -> None:
    """Handle an import failure: set error_kind, reset title, record history."""
    download.error_kind = f"import_{kind}"
    if title.status == TitleStatus.IMPORTING:
        title.status = TitleStatus.DOWNLOADING

    record_event(db, title.id, HistoryEventType.IMPORT_FAILED, {
        "download_id": download.id,
        "release_name": release_name,
        "reason": kind,
    })

    # Notification
    notify(db, "import_failed", title, detail=kind)

    # Personal notification for everyone still waiting on this title.
    notify_open_requesters(db, title, detail=kind)

    db.flush()
