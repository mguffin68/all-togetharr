"""Automatic search: search eligible titles and grab the top accepted release."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.orm import Session

from all_togetharr.catalog.availability import is_available
from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.decisions.cutoff import meets_cutoff
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.search import (
    NoQualityProfileError,
    _get_existing_file,
    _get_profile,
    search_title,
)
from all_togetharr.decisions.service import get_delay_profile
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.fetch import FetchedRelease, ReleaseFetchError
from all_togetharr.downloads.grab import GrabConflict, ReleaseUnavailable, grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import TorznabClient
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretBox

logger = logging.getLogger(__name__)

SEARCH_SPACING = timedelta(seconds=30)

AUTO_SEARCH_JOB = "auto_search_title"
_MAX_CANDIDATES = 3
_ACTIVE_STATES = (
    DownloadState.QUEUED,
    DownloadState.DOWNLOADING,
    DownloadState.PAUSED,
    DownloadState.STALLED,
)


def _has_active_download(db: Session, title_id: int) -> bool:
    return (
        db.query(Download)
        .filter(
            Download.title_id == title_id,
            Download.state.in_(_ACTIVE_STATES),
        )
        .first()
        is not None
    )


def _has_media_file(db: Session, title_id: int) -> bool:
    return (
        db.query(MediaFile)
        .filter(MediaFile.title_id == title_id)
        .first()
        is not None
    )


def _is_eligible(
    db: Session,
    title: Title,
    today: date | None = None,
    *,
    upgrade: bool = False,
) -> bool:
    """A monitored movie, approved, with no file and no active download.

    With ``upgrade=True`` a movie that has a file is also eligible when the
    existing file does not meet the quality-profile cutoff.
    """
    if title.type is not TitleType.MOVIE:
        return False
    if not title.monitored:
        return False
    if title.status is not TitleStatus.APPROVED:
        return False
    if _has_active_download(db, title.id):
        return False
    if today is None:
        today = datetime.now(UTC).date()
    if not is_available(title, today):
        return False

    if _has_media_file(db, title.id):
        if not upgrade:
            return False
        existing = _get_existing_file(db, title)
        if existing is None:
            return False
        try:
            profile = _get_profile(db, title)
        except NoQualityProfileError:
            return False
        if meets_cutoff(existing.quality, existing.custom_format_score, profile):
            return False
        return True

    return True


def auto_search_title(
    db: Session,
    title_id: int,
    *,
    secret_box: SecretBox,
    torznab_factory: Callable[[str, str], TorznabClient],
    cardigann_factory: Callable | None = None,
    client_factory: Callable | None = None,
    fetcher: Callable[[str], FetchedRelease] | None = None,
    recheck: bool = False,
    upgrade: bool = False,
    now: datetime | None = None,
) -> str:
    """Search a title and grab its best accepted release.

    Returns an outcome string:

    - ``"skipped"``: the title is not eligible (or a grab conflict arises).
    - ``"no_results"``: no indexers enabled, or nothing acceptable came back.
    - ``"grabbed"``: a release was successfully added to the client.
    - ``"fetch_failed"``: every tried candidate failed to fetch.
    - ``"delayed"``: the release is too new; a recheck job was queued.

    ``DownloadClientError`` propagates so the job can be retried.
    Commits before each network step (search, each grab attempt) so SQLite's
    write lock is never held across a network call; the runner commits the
    final grab.
    """
    if now is None:
        now = datetime.now(UTC)

    title = db.get(Title, title_id)
    if title is None or not _is_eligible(db, title, datetime.now(UTC).date(), upgrade=upgrade):
        return "skipped"

    db.commit()

    if not recheck:
        search_title(
            db,
            title,
            secret_box=secret_box,
            torznab_factory=torznab_factory,
            cardigann_factory=cardigann_factory,
            refresh=True,
        )
        db.commit()

    if db.query(Indexer).filter(Indexer.enabled.is_(True)).first() is None:
        return "no_results"

    candidates = (
        db.query(Release)
        .filter(Release.title_id == title.id, Release.accepted.is_(True))
        .order_by(
            Release.score.desc(),
            Release.format_score.desc(),
            Release.seeders.desc().nulls_last(),
            Release.id,
        )
        .limit(_MAX_CANDIDATES)
        .all()
    )
    if not candidates:
        return "no_results"

    # --- Delay logic ---
    if _delay_blocks(db, title, candidates, now):
        payload: dict = {"title_id": title_id, "recheck": True}
        if upgrade:
            payload["upgrade"] = True
        return _queue_delayed_recheck(
            db, AUTO_SEARCH_JOB, payload, now
        )

    for release in candidates:
        try:
            grab_release(
                db,
                release,
                user=None,
                override=False,
                secret_box=secret_box,
                client_factory=client_factory,
                fetcher=fetcher,
                cardigann_factory=cardigann_factory,
            )
        except ReleaseFetchError as exc:
            logger.error(
                "Auto search: could not fetch release %r for title %s: %s",
                release.name,
                title_id,
                exc,
            )
            db.commit()
            continue
        except ReleaseUnavailable:
            db.commit()
            continue
        except GrabConflict:
            return "skipped"
        return "grabbed"

    return "fetch_failed"


def _delay_blocks(
    db: Session,
    title: Title,
    candidates: list[Release],
    now: datetime,
    *,
    age_pool: list[Release] | None = None,
) -> bool:
    """Return True when the delay profile blocks an immediate grab.

    Applies to *candidates* only (the accepted releases that passed all
    other filters).  *age_pool* determines which accepted releases are
    considered for age calculation: when None (movies) query all accepted
    releases of the title; when provided (e.g. series) use *candidates*
    so that old rows from other scopes do not make a new release look old.
    Returns True when a recheck should be queued.
    """
    profile = get_delay_profile(db)
    delay_minutes = profile.delay_minutes

    if delay_minutes <= 0:
        return False

    if age_pool is None:
        all_accepted = (
            db.query(Release)
            .filter(Release.title_id == title.id, Release.accepted.is_(True))
            .all()
        )
    else:
        all_accepted = age_pool
    oldest_start = None
    for r in all_accepted:
        age_start = r.published_at or r.first_seen_at
        if age_start is None:
            continue
        if age_start.tzinfo is None:
            age_start = age_start.replace(tzinfo=UTC)
        if oldest_start is None or age_start < oldest_start:
            oldest_start = age_start

    if oldest_start is None:
        return False

    age = now - oldest_start
    if age < timedelta(minutes=delay_minutes):
        if profile.bypass_if_highest_quality and candidates:
            best_candidate = candidates[0]
            if title.quality_profile_id is not None:
                qp = db.get(QualityProfile, title.quality_profile_id)
                top_quality = (
                    qp.qualities[0]
                    if qp and qp.qualities
                    else None
                )
            else:
                top_quality = None
            if best_candidate.quality == top_quality:
                return False  # bypass allows grab

        return True

    return False


def _queue_delayed_recheck(
    db: Session,
    job_name: str,
    payload: dict,
    now: datetime,
) -> str:
    """Queue a delayed-recheck job if none is pending, and return 'delayed'.

    Only PENDING jobs count as busy: this function usually runs inside the
    title's own RUNNING job, which must not stop the
    recheck from being queued.
    Dedupes on the full scope (title_id, season, episode).
    """
    busy = (
        db.query(Job)
        .filter(
            Job.name == job_name,
            Job.status == JobStatus.PENDING,
        )
        .all()
    )
    if not any(
        all(j.payload.get(k) == payload.get(k) for k in ("title_id", "season", "episode"))
        for j in busy
    ):
        run_at = now + timedelta(minutes=5)
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=UTC)
        enqueue(
            db,
            job_name,
            payload,
            run_at=run_at,
            max_attempts=3,
        )
    return "delayed"


def queue_missing_searches(
    db: Session,
    *,
    now: datetime | None = None,
    spacing: timedelta = SEARCH_SPACING,
) -> int:
    """Queue spaced-out ``auto_search_title`` jobs for eligible titles.

    Returns the number of jobs enqueued.  Titles that already have a
    pending or running auto-search job are skipped.  Never commits.
    """
    if now is None:
        now = datetime.now(UTC)

    titles = (
        db.query(Title)
        .filter(
            Title.type == TitleType.MOVIE,
            Title.monitored.is_(True),
            Title.status == TitleStatus.APPROVED,
        )
        .order_by(Title.id)
        .all()
    )

    busy_title_ids = {
        job.payload.get("title_id")
        for job in db.query(Job)
        .filter(
            Job.name == AUTO_SEARCH_JOB,
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    }

    queued = 0
    today = datetime.now(UTC).date()
    for i, title in enumerate(titles):
        if title.id in busy_title_ids:
            continue
        if not _is_eligible(db, title, today):
            continue
        enqueue(
            db,
            AUTO_SEARCH_JOB,
            {"title_id": title.id},
            run_at=now + i * spacing,
            max_attempts=3,
        )
        queued += 1

    # Also queue series searches for monitored, non-REQUESTED series.
    from all_togetharr.decisions.auto_series import queue_series_searches

    series_titles = (
        db.query(Title)
        .filter(
            Title.type == TitleType.SERIES,
            Title.monitored.is_(True),
            Title.status != TitleStatus.REQUESTED,
        )
        .order_by(Title.id)
        .all()
    )
    for title in series_titles:
        queued += queue_series_searches(db, title, now=now, spacing=spacing, start=queued)

    return queued
