"""Indexer health recording and event tracking."""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.platform.logging import redact_tracker_keys

ERROR_MESSAGE_MAX_LENGTH = 1000

logger = logging.getLogger("all_togetharr.indexers.service")


def _utc_now() -> datetime:
    return datetime.now(UTC)


def clean_error_message(text: str | None) -> str | None:
    """Redact secrets from, and cap, a failure message before storing or logging it."""
    if not text or not text.strip():
        return None
    cleaned = redact_tracker_keys(text)
    return cleaned[:ERROR_MESSAGE_MAX_LENGTH]


def record_success(
    db: Session,
    indexer: Indexer,
    *,
    now: datetime | None = None,
    event_kind: str | None = None,
    elapsed_ms: int | None = None,
) -> None:
    """Record a successful indexer operation."""
    now = now or _utc_now()
    indexer.last_success_at = now
    indexer.last_error_kind = None
    indexer.consecutive_failures = 0
    indexer.disabled_until = None
    db.flush()
    if event_kind is not None:
        event = IndexerEvent(
            indexer_id=indexer.id,
            kind=event_kind,
            ok=True,
            elapsed_ms=elapsed_ms,
            error_kind=None,
            created_at=now,
        )
        db.add(event)
        db.flush()


def record_failure(
    db: Session,
    indexer: Indexer,
    kind: str,
    *,
    now: datetime | None = None,
    event_kind: str | None = None,
    elapsed_ms: int | None = None,
    error_message: str | None = None,
) -> None:
    """Record a failed indexer operation with backoff logic."""
    now = now or _utc_now()
    cleaned = clean_error_message(error_message)
    logger.warning("Indexer %s failed (%s): %s", indexer.name, kind, cleaned or kind)
    indexer.last_error_kind = kind
    indexer.consecutive_failures += 1
    db.flush()

    # Backoff: set disabled_until after 3+ consecutive failures
    if indexer.consecutive_failures >= 3:
        if indexer.consecutive_failures == 3:
            indexer.disabled_until = now + timedelta(minutes=15)
        elif indexer.consecutive_failures == 4:
            indexer.disabled_until = now + timedelta(hours=1)
        else:
            indexer.disabled_until = now + timedelta(hours=6)
        db.flush()

    if event_kind is not None:
        event = IndexerEvent(
            indexer_id=indexer.id,
            kind=event_kind,
            ok=False,
            elapsed_ms=elapsed_ms,
            error_kind=kind,
            error_message=cleaned,
            created_at=now,
        )
        db.add(event)
        db.flush()


def check_usable(
    db: Session,
    indexer: Indexer,
    *,
    kind: str,
    now: datetime | None = None,
) -> str | None:
    """Check if an indexer is usable for the given kind.

    Returns None if usable, or a reason string ("backoff" or "limit_reached").
    """
    now = now or _utc_now()

    # Check backoff
    if indexer.disabled_until is not None:
        disabled = indexer.disabled_until
        if disabled.tzinfo is None:
            disabled = disabled.replace(tzinfo=UTC)
        if disabled > now:
            return "backoff"

    # Check daily limits
    if kind == "grab":
        limit = indexer.grab_limit_per_day
        if limit is not None:
            cutoff = now - timedelta(hours=24)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=UTC)
            count = db.scalar(
                select(func.count())
                .select_from(IndexerEvent)
                .where(
                    IndexerEvent.indexer_id == indexer.id,
                    IndexerEvent.kind == "grab",
                    IndexerEvent.created_at >= cutoff,
                )
            )
            if count is not None and count >= limit:
                return "limit_reached"
    else:
        # "query" and "rss" share the query_limit_per_day
        limit = indexer.query_limit_per_day
        if limit is not None:
            cutoff = now - timedelta(hours=24)
            if cutoff.tzinfo is None:
                cutoff = cutoff.replace(tzinfo=UTC)
            count = db.scalar(
                select(func.count())
                .select_from(IndexerEvent)
                .where(
                    IndexerEvent.indexer_id == indexer.id,
                    IndexerEvent.kind.in_(("query", "rss")),
                    IndexerEvent.created_at >= cutoff,
                )
            )
            if count is not None and count >= limit:
                return "limit_reached"

    return None


def prune_events(
    db: Session,
    *,
    now: datetime | None = None,
    days: int = 30,
) -> int:
    """Delete events older than *days* days. Returns the count deleted."""
    now = now or _utc_now()
    cutoff = now - timedelta(days=days)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)

    stmt = (
        select(func.count())
        .select_from(IndexerEvent)
        .where(IndexerEvent.created_at < cutoff)
    )
    count = db.scalar(stmt) or 0
    if count > 0:
        db.query(IndexerEvent).filter(IndexerEvent.created_at < cutoff).delete()
        db.flush()

    return count
