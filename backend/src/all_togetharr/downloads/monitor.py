"""Background job that polls active downloads and updates their state."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from all_togetharr.catalog.history import record_event
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.blocklist import add_to_blocklist
from all_togetharr.downloads.client import (
    DownloadClient,
    DownloadClientError,
    DownloadState,
)
from all_togetharr.downloads.episodes import labels_for_downloads
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.downloads.seeding import (
    apply_seeding_rules,
    load_rules,
    seeding_candidates,
)
from all_togetharr.downloads.service import (
    build_client,
    get_client_config,
    record_client_failure,
    record_client_success,
)
from all_togetharr.notifications.events import notify, notify_open_requesters
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger("all_togetharr.jobs.monitor")

STALL_TIMEOUT = timedelta(hours=6)
MISSING_GRACE = timedelta(minutes=10)

ACTIVE_STATES = ("queued", "downloading", "paused", "stalled")


def _fail_download(
    db,
    row: Download,
    reason: str,
) -> None:
    """Mark a download as failed, blocklist it, record history, and reset the title."""
    row.state = "failed"
    row.error_kind = reason
    add_to_blocklist(db, row, reason)

    payload: dict = {
        "download_id": row.id,
        "release_name": row.release_name,
        "indexer_name": row.indexer_name,
        "reason": reason,
    }

    title = db.get(Title, row.title_id)
    is_series = title is not None and title.type == TitleType.SERIES

    if is_series:
        ep_ids = db.execute(
            select(DownloadEpisode.episode_id)
            .where(DownloadEpisode.download_id == row.id)
            .order_by(DownloadEpisode.episode_id)
        ).all()
        payload["episode_ids"] = [r[0] for r in ep_ids]
        payload["episode_label"] = labels_for_downloads(db, [row.id]).get(row.id)

    record_event(db, row.title_id, "download_failed", payload)

    # Notification
    reason = payload.get("reason", "")
    notify(
        db, "download_failed", title,
        label=payload.get("episode_label"),
        detail=reason,
    )

    # Personal notification for everyone still waiting on this title.
    notify_open_requesters(
        db, title,
        label=payload.get("episode_label"),
        detail=reason,
    )

    if not is_series:
        if title is not None and title.status == TitleStatus.DOWNLOADING:
            title.status = TitleStatus.APPROVED

        # Immediate re-search: enqueue auto_search_title unless one is already pending.
        pending_jobs = (
            db.query(Job)
            .filter(
                Job.name == "auto_search_title",
                Job.status == "pending",
            )
            .all()
        )
        title_busy = any(j.payload.get("title_id") == row.title_id for j in pending_jobs)
        if not title_busy:
            enqueue(db, "auto_search_title", {"title_id": row.title_id}, max_attempts=3)

    if is_series:
        # Enqueue auto_search_series unless a PENDING one already exists.
        pending_series = (
            db.query(Job)
            .filter(
                Job.name == "auto_search_series",
                Job.status == "pending",
            )
            .all()
        )
        title_busy = any(j.payload.get("title_id") == row.title_id for j in pending_series)
        if not title_busy:
            enqueue(db, "auto_search_series", {"title_id": row.title_id}, max_attempts=3)


def monitor_downloads(
    db,
    *,
    secret_box,
    client_factory: Callable[[str, str, str], DownloadClient],
    now: datetime | None = None,
    stall_timeout: timedelta = STALL_TIMEOUT,
    missing_grace: timedelta = MISSING_GRACE,
) -> None:
    """Poll active downloads and update their state."""
    if now is None:
        now = datetime.now(UTC)

    config = get_client_config(db)
    if config is None or not config.enabled:
        return

    active = (
        db.query(Download)
        .filter(Download.state.in_(ACTIVE_STATES))
        .all()
    )

    # Load the seeding rules once; load_rules never raises.
    store = SettingsStore(db, secret_box)
    rules = load_rules(store)
    rules_apply = rules.has_limits()

    # Seeding candidates are polled whether or not any limit is configured, so
    # the snapshot stays current even when no rule is set.
    candidates = seeding_candidates(db, config.kind)

    # Idle poll: nothing to do, so never build a client.
    if not active and not candidates:
        return

    try:
        client = build_client(db, secret_box, factory=client_factory)
    except DownloadClientError as exc:
        record_client_failure(db, config, exc.kind)
        logger.warning("Download client error: %s", exc.kind)
        return

    if client is None:
        return

    try:
        with client:
            failed_rows = 0

            for row in active:
                try:
                    status = client.get_by_tag(row.client_tag)
                except DownloadClientError as exc:
                    kind = exc.kind
                    logger.debug("Per-row client error (%s) for download %d", kind, row.id)
                    failed_rows += 1
                    continue

                if status is None:
                    if now - row.grabbed_at > missing_grace:
                        _fail_download(db, row, "missing_from_client")
                    continue

                row.client_hash = status.hash
                row.progress = status.progress
                row.state = status.state

                # Update speed_bps and eta_seconds from status
                if status.state == DownloadState.DOWNLOADING:
                    row.speed_bps = status.speed_bps
                    row.eta_seconds = status.eta_seconds
                else:
                    # Clear speed and eta when not downloading
                    row.speed_bps = None
                    row.eta_seconds = None

                if status.state == DownloadState.COMPLETED:
                    row.progress = 1.0
                    title = db.get(Title, row.title_id)
                    if title is not None and title.type == TitleType.MOVIE:
                        title.status = TitleStatus.IMPORTING
                    enqueue(db, "import_download", {"download_id": row.id}, max_attempts=3)

                elif status.state == DownloadState.ERROR:
                    _fail_download(db, row, "client_error")

                elif status.state == DownloadState.STALLED:
                    if row.stalled_since is None:
                        row.stalled_since = now
                        # First entry into the stalled state: warn once. The
                        # lookup is per-row here (the COMPLETED branch above has
                        # its own); notify guards a missing title internally.
                        # The episode label rides in the body so that two
                        # concurrent downloads of one series produce distinct
                        # payloads and each one warns.
                        title = db.get(Title, row.title_id)
                        notify(
                            db,
                            "download_warning",
                            title,
                            label=labels_for_downloads(db, [row.id]).get(row.id),
                            detail="stalled",
                        )
                    elif now - row.stalled_since > stall_timeout:
                        _fail_download(db, row, "stalled")

                else:
                    row.stalled_since = None

            # Seeding candidates keep their snapshot current whether or not any
            # limit is configured. A per-row client error only affects that row
            # (log and leave the last snapshot); it never fails, blocklists or
            # resets the row, and it does not count toward failed_rows.
            for row in candidates:
                try:
                    status = client.get_by_tag(row.client_tag)
                except DownloadClientError as exc:
                    logger.debug(
                        "Per-candidate client error (%s) for download %d",
                        exc.kind,
                        row.id,
                    )
                    continue

                if status is None:
                    # Torrent removed by hand: stamp done, no history event.
                    row.seeding_done_at = now
                    continue

                # A client-reported error state is recorded on the row itself;
                # the row is never failed, blocklisted or reset here, and its
                # state stays "completed". A normal status clears the field on
                # recovery.
                row.error_kind = (
                    "client_error" if status.state == DownloadState.ERROR else None
                )

                # Persist the seeding snapshot. Never change state, never
                # enqueue an import, never fail the row; seeding_done_at stays
                # NULL so the row remains a seeding candidate. The client_hash
                # is the torrent's stable identifier and is never rewritten here.
                row.ratio = status.ratio
                row.seeding_seconds = status.seeding_seconds
                row.inactive_seconds = status.inactive_seconds
                row.uploaded_bytes = status.uploaded_bytes
                row.upload_bps = status.upload_bps
                row.num_peers = status.num_peers
                row.paused = status.paused

            if active and failed_rows == len(active):
                # Every row lookup raised -> client is probably down.
                record_client_failure(db, config, "per_row_error")
                logger.warning("All active downloads failed during poll")
                return

            record_client_success(db, config)

            # Apply seeding rules to completed, imported downloads
            if rules_apply and candidates:
                apply_seeding_rules(
                    db, client, config_kind=config.kind, now=now, rules=rules
                )

    except DownloadClientError as exc:
        kind = exc.kind
        db.rollback()
        record_client_failure(db, config, kind)
        logger.warning("Download client error during poll: %s", kind)
