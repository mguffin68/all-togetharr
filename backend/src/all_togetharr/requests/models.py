"""Media request model and status enum."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from all_togetharr.platform.db import Base, UtcDateTime

if TYPE_CHECKING:
    from all_togetharr.catalog.models import Title
    from all_togetharr.platform.auth.models import User


class RequestStatus(StrEnum):
    requested = "requested"
    available = "available"
    failed = "failed"


class MediaRequest(Base):
    __tablename__ = "requests"

    __table_args__ = (
        UniqueConstraint("user_id", "title_id", name="uq_requests_user_title"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    seasons: Mapped[list[int] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=RequestStatus.requested
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    available_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="requests")
    title: Mapped["Title"] = relationship("Title", back_populates="requests")
