"""Title history events."""

from collections.abc import Sequence
from datetime import UTC, datetime
from enum import StrEnum

from sqlalchemy import JSON, Integer, String, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from all_togetharr.platform.db import Base, UtcDateTime


class HistoryEventType(StrEnum):
    ADDED = "added"
    GRABBED = "grabbed"
    DOWNLOAD_FAILED = "download_failed"
    IMPORTED = "imported"
    IMPORT_FAILED = "import_failed"
    DELETED = "deleted"
    REQUESTED = "requested"
    SEEDING_DONE = "seeding_done"
    DOWNLOAD_REMOVED = "download_removed"


class HistoryEvent(Base):
    __tablename__ = "history_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    type: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


def record_event(session: Session, title_id: int, type: str, payload: dict | None = None) -> None:
    event = HistoryEvent(title_id=title_id, type=type, payload=payload or {})
    session.add(event)
    session.flush()


def list_all_events(
    session: Session, page: int, page_size: int, type: str | None = None
) -> tuple[Sequence[HistoryEvent], int]:
    stmt = select(HistoryEvent)
    count_stmt = select(func.count()).select_from(HistoryEvent)
    if type is not None:
        stmt = stmt.where(HistoryEvent.type == type)
        count_stmt = count_stmt.where(HistoryEvent.type == type)
    total = session.scalar(count_stmt)

    stmt = (
        stmt.order_by(HistoryEvent.created_at.desc(), HistoryEvent.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    events = list(session.scalars(stmt).all())
    return events, total


def list_events(
    session: Session, title_id: int, page: int, page_size: int
) -> tuple[Sequence[HistoryEvent], int]:
    count_stmt = select(func.count()).select_from(HistoryEvent).where(
        HistoryEvent.title_id == title_id
    )
    total = session.scalar(count_stmt)

    stmt = (
        select(HistoryEvent)
        .where(HistoryEvent.title_id == title_id)
        .order_by(HistoryEvent.created_at.desc(), HistoryEvent.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    events = list(session.scalars(stmt).all())
    return events, total
