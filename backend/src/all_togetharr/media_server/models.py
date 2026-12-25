"""Media server (Jellyfin or Silo) ORM model."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from all_togetharr.platform.db import Base, UtcDateTime


class MediaServer(Base):
    __tablename__ = "media_servers"

    __table_args__ = (
        CheckConstraint("kind IN ('jellyfin', 'silo')", name="ck_media_servers_kind"),
        UniqueConstraint("kind", name="uq_media_servers_kind"),
        Index(
            "ix_media_servers_is_active",
            "is_active",
            unique=True,
            sqlite_where=text("is_active = 1"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, default="jellyfin")
    base_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    api_key_encrypted: Mapped[str] = mapped_column(String(2000), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    path_mappings: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    public_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_error_kind: Mapped[str | None] = mapped_column(String(50), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime,
        nullable=False,
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    native_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
