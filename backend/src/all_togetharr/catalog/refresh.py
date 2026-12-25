"""Daily refresh: update release dates from TMDB for monitored movies without media files."""

import logging
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from all_togetharr.catalog.availability import is_available
from all_togetharr.catalog.models import MediaFile, Title, TitleType
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue

logger = logging.getLogger(__name__)


def refresh_release_dates(db: Session, tmdb: TmdbClient) -> dict:
    """Update release dates for every monitored movie without a media file.

    Returns {"checked", "updated", "failed"}.
    """
    today = datetime.now(UTC).date()

    titles = (
        db.query(Title)
        .join(MediaFile, MediaFile.title_id == Title.id, isouter=True)
        .filter(
            Title.type == TitleType.MOVIE,
            Title.monitored.is_(True),
            MediaFile.id.is_(None),
        )
        .all()
    )

    checked = 0
    updated = 0
    failed = 0

    for title in titles:
        checked += 1
        old_dates = (title.in_cinemas_at, title.digital_release_at, title.physical_release_at)
        try:
            rd = tmdb.release_dates(title.tmdb_id)
        except TmdbError as exc:
            logger.error(
                "refresh_release_dates: TmdbError for title %d (tmdb_id=%d): %s",
                title.id, title.tmdb_id, exc,
            )
            failed += 1
            continue

        old_available = is_available(title, today)
        title.in_cinemas_at = rd.in_cinemas
        title.digital_release_at = rd.digital
        title.physical_release_at = rd.physical
        new_available = is_available(title, today)
        new_dates = (title.in_cinemas_at, title.digital_release_at, title.physical_release_at)

        if old_dates != new_dates:
            updated += 1

        # If title just became available and is eligible, enqueue auto_search_title
        if not old_available and new_available:
            from all_togetharr.decisions.auto import _is_eligible

            if _is_eligible(db, title, today):
                busy = (
                    db.query(Job)
                    .filter(
                        Job.name == "auto_search_title",
                        Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
                    )
                    .all()
                )
                if not any(j.payload.get("title_id") == title.id for j in busy):
                    enqueue(db, "auto_search_title", {"title_id": title.id}, max_attempts=3)

    return {"checked": checked, "updated": updated, "failed": failed}
