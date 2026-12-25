"""Grab a release: fetch, add to download client, record download."""

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.history import record_event
from all_togetharr.catalog.models import Episode, Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.decisions.parser import parse_release
from all_togetharr.downloads.client import (
    AddRequest,
    DownloadState,
    new_grab_tag,
)
from all_togetharr.downloads.episodes import labels_for_downloads
from all_togetharr.downloads.fetch import (
    FetchedRelease,
    ReleaseFetchError,
    ReleaseFetchErrorKind,
    fetch_release,
)
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.service import check_usable, clean_error_message
from all_togetharr.indexers.torznab import TorznabError, TorznabErrorKind
from all_togetharr.notifications.events import notify
from all_togetharr.platform.auth.models import User
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

from .service import build_client, get_client_config

# Deliberately in the indexers namespace: the Logs panel groups it under Indexers.
logger = logging.getLogger("all_togetharr.indexers.grab")


class GrabConflict(Exception):
    """Raised when a grab cannot proceed due to title state or release rejection."""

    def __init__(self, message: str) -> None:
        self.message = message
        super().__init__(message)


class ReleaseUnavailable(GrabConflict):
    """This release cannot be grabbed, but another release for the title may be."""


def _check_title_conflicts(
    db: Session,
    title: Title,
    is_series: bool,
    episode_ids: list[int] | None,
) -> None:
    """Raise GrabConflict when the title's status or active downloads block a grab.

    Shared by the first-pass check and the post-fetch re-check: another grab
    may have committed while a slow fetch was in flight (#106).
    """
    if is_series:
        # Active episode check: overlap with active downloads of this title
        active_states = (
            DownloadState.QUEUED,
            DownloadState.DOWNLOADING,
            DownloadState.PAUSED,
            DownloadState.STALLED,
        )
        active_downloads = (
            db.query(Download)
            .filter(
                Download.title_id == title.id,
                Download.state.in_(active_states),
            )
            .all()
        )
        if active_downloads:
            ep_ids_set = set(episode_ids)
            for ad in active_downloads:
                linked = (
                    db.query(DownloadEpisode)
                    .filter(DownloadEpisode.download_id == ad.id)
                    .all()
                )
                for de in linked:
                    if de.episode_id in ep_ids_set:
                        ep_row = db.get(Episode, de.episode_id)
                        s = str(ep_row.season_number).zfill(2)
                        e = str(ep_row.episode_number).zfill(2)
                        raise GrabConflict(f"S{s}E{e} already has an active download")
    else:
        # 1. Check title status conflicts (movies only)
        if title.status in (
            TitleStatus.REQUESTED,
            TitleStatus.IMPORTING,
            TitleStatus.AVAILABLE,
        ):
            raise GrabConflict(
                f"Title is {title.status.value}; cannot grab at this time"
            )

        # 2. Check for active downloads on this title (movies only)
        active_states = (
            DownloadState.QUEUED,
            DownloadState.DOWNLOADING,
            DownloadState.PAUSED,
            DownloadState.STALLED,
        )
        active = (
            db.query(Download)
            .filter(
                Download.title_id == title.id,
                Download.state.in_(active_states),
            )
            .first()
        )
        if active is not None:
            raise GrabConflict("Title already has an active download")


def _cardigann_fetch(factory, indexer, url) -> FetchedRelease:
    try:
        with factory(indexer) as adapter:
            return adapter.download(url)
    except TorznabError as exc:
        kind = (ReleaseFetchErrorKind.UNAUTHORIZED if exc.kind == TorznabErrorKind.UNAUTHORIZED
                else ReleaseFetchErrorKind.BAD_RESPONSE)
        raise ReleaseFetchError(kind) from None


def grab_release(
    db: Session,
    release: Release,
    *,
    user: User | None,
    override: bool = False,
    secret_box: SecretBox,
    client_factory: Callable | None = None,
    fetcher: Callable[[str], FetchedRelease] | None = None,
    cardigann_factory: Callable | None = None,
) -> Download:
    """Grab a release and add it to the download client.

    Returns the new Download row. The caller commits the transaction.
    Raises GrabConflict for state/precondition issues, DownloadClientError
    for client failures, or ReleaseFetchError for fetch failures.
    """
    title = db.get(Title, release.title_id)
    if title is None:
        raise GrabConflict("Title not found")

    is_series = title.type == TitleType.SERIES
    episode_ids = release.episode_ids if is_series else None

    # --- Series-specific checks (before movie guards) ---
    if is_series:
        # Series: only REQUESTED blocks
        if title.status == TitleStatus.REQUESTED:
            raise GrabConflict(
                f"Title is {title.status.value}; cannot grab at this time"
            )

        # Episode IDs check
        if not episode_ids:
            raise GrabConflict("Release covers no episodes")

        # Load episode rows to verify ids are valid
        episodes = (
            db.query(Episode)
            .filter(
                Episode.title_id == title.id,
                Episode.id.in_(episode_ids),
            )
            .all()
        )
        if len(episodes) != len(episode_ids):
            raise GrabConflict("Release episodes are out of date, search again")

    _check_title_conflicts(db, title, is_series, episode_ids)

    # 3. Check release acceptance
    if not release.accepted and not override:
        codes = [r["code"] for r in release.rejections]
        raise GrabConflict(
            f"Release rejected: {', '.join(codes)}"
        )

    # 3a. Check indexer availability (backoff / daily limit)
    indexer = db.execute(
        select(Indexer).where(Indexer.id == release.indexer_id)
    ).scalar_one_or_none()
    if indexer is None:
        raise GrabConflict("Indexer not found")

    reason = check_usable(db, indexer, kind="grab")
    if reason == "backoff":
        raise GrabConflict(f"Indexer {indexer.name} is paused after repeated failures")
    if reason == "limit_reached":
        raise GrabConflict(f"Indexer {indexer.name} has reached its daily grab limit")

    # 4. Get client config and build client
    config = get_client_config(db)
    if config is None:
        raise GrabConflict("No download client configured")

    if client_factory is None:
        client_factory = QBittorrentClient
    client = build_client(db, secret_box, factory=client_factory)
    if client is None:
        raise GrabConflict("No download client configured")

    # 5. Pick the source URL
    elapsed_ms: int | None = None
    now = datetime.now(UTC)
    fetched: FetchedRelease | None = None
    if release.magnet_url:
        # Magnet: skip fetcher, use AddRequest(magnet=...) directly
        pass
    else:
        if release.download_url_encrypted is None:
            raise GrabConflict("No magnet or download URL available")
        if indexer.kind != "torznab":
            if cardigann_factory is None:
                # Task 125 fetches .torrent files through the indexer's own session.
                raise ReleaseUnavailable(
                    f"Indexer {indexer.name} can't download .torrent files yet; "
                    "pick a magnet release"
                )
            try:
                plain_url = secret_box.decrypt(release.download_url_encrypted)
            except SecretDecryptError:
                raise GrabConflict(
                    "Stored indexer credentials can't be read"
                ) from None

            def do_fetch():
                return _cardigann_fetch(cardigann_factory, indexer, plain_url)
        else:
            try:
                plain_key = secret_box.decrypt(indexer.api_key_encrypted)
                plain_url = secret_box.decrypt(release.download_url_encrypted)
            except SecretDecryptError:
                raise GrabConflict(
                    "Stored indexer credentials can't be read"
                ) from None
            source_url = plain_url.replace("***", plain_key)

            def do_fetch():
                if fetcher is None:
                    return fetch_release(source_url)
                return fetcher(source_url)

        # Fetch the release (magnet or torrent bytes)
        t0 = time.monotonic()
        try:
            fetched = do_fetch()
        except ReleaseFetchError as exc:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            message = clean_error_message(str(exc))
            logger.warning(
                "Indexer %s failed (grab): %s", indexer.name, message or exc.kind
            )
            db.add(IndexerEvent(
                indexer_id=indexer.id,
                kind="grab",
                ok=False,
                elapsed_ms=elapsed_ms,
                error_kind="fetch_failed",
                error_message=message,
                created_at=now,
            ))
            db.flush()
            raise
        elapsed_ms = int((time.monotonic() - t0) * 1000)

    # Re-check: another grab may have committed while we were fetching (#106).
    db.refresh(title)
    _check_title_conflicts(db, title, is_series, episode_ids)

    # 6. Ensure category exists and add to client
    tag = new_grab_tag()
    magnet = release.magnet_url or (fetched.magnet if fetched is not None else None)
    with client:
        client.ensure_category(config.category)
        if magnet:
            client.add(
                AddRequest(magnet=magnet, category=config.category, tag=tag)
            )
        elif fetched is not None and fetched.torrent_bytes:
            client.add(
                AddRequest(
                    torrent_bytes=fetched.torrent_bytes,
                    category=config.category,
                    tag=tag,
                )
            )

    # Record successful grab event
    db.add(IndexerEvent(
        indexer_id=indexer.id,
        kind="grab",
        ok=True,
        elapsed_ms=elapsed_ms,
        error_kind=None,
        created_at=now,
    ))
    db.flush()

    # Record the download
    download = Download(
        title_id=title.id,
        # Store the kind we actually handed the release to, so a later action
        # can tell whether the configured client still owns this download.
        client_kind=config.kind,
        client_tag=tag,
        release_name=release.name,
        release_guid=release.guid,
        indexer_id=release.indexer_id,
        indexer_name=release.indexer_name,
        quality=release.quality,
        size_bytes=release.size_bytes,
        score=release.score,
        format_score=release.format_score,
        accepted=release.accepted,
        rejections=release.rejections,
        manual_override=not release.accepted and override,
        state=DownloadState.QUEUED,
        grabbed_by_user_id=user.id if user is not None else None,
    )
    db.add(download)
    db.flush()

    # Series: set season_pack and link episodes
    if is_series:
        download.season_pack = release.season_pack
        for eid in episode_ids:
            db.add(DownloadEpisode(download_id=download.id, episode_id=eid))
        db.flush()
    else:
        title.status = TitleStatus.DOWNLOADING

    payload = {
        "download_id": download.id,
        "release_name": release.name,
        "indexer_name": release.indexer_name,
        "quality": release.quality,
        "size_bytes": release.size_bytes,
        "flags": release.flags,
        "score": release.score,
        "accepted": release.accepted,
        "rejections": release.rejections,
        "manual_override": download.manual_override,
        "user_id": user.id if user is not None else None,
        "automatic": user is None,
    }
    if is_series:
        payload["episode_ids"] = sorted(episode_ids)
        payload["episode_label"] = labels_for_downloads(db, [download.id]).get(download.id)
    record_event(db, title.id, "grabbed", payload)

    # Notification
    episode_label = payload.get("episode_label")
    user_name = user.name if user is not None else None

    release_group = parse_release(release.name).group
    detail_lines: list[str] = []
    if release.quality:
        detail_lines.append(f"Quality: {release.quality}")
    if release.indexer_name:
        detail_lines.append(f"Indexer: {release.indexer_name}")
    detail_lines.append(f"Release: {release.name}")

    notify_fields: list[tuple[str, str]] = []
    if release.quality:
        notify_fields.append(("Quality", release.quality))
    if release.indexer_name:
        notify_fields.append(("Indexer", release.indexer_name))
    if release_group:
        notify_fields.append(("Source", release_group))

    notify(
        db, "grabbed", title,
        label=episode_label,
        user_name=user_name,
        detail="\n".join(detail_lines),
        fields=notify_fields,
    )

    return download
