"""Indexer ORM model."""

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import (
    true as sa_true,
)
from sqlalchemy.orm import Mapped, mapped_column

from all_togetharr.platform.db import Base, UtcDateTime


class IndexerEvent(Base):
    __tablename__ = "indexer_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    indexer_id: Mapped[int] = mapped_column(
        ForeignKey("indexers.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(50), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, nullable=False)

    __table_args__ = (
        Index("ix_indexer_events_indexer_id_created_at", "indexer_id", "created_at"),
    )


class Indexer(Base):
    __tablename__ = "indexers"

    __table_args__ = (
        UniqueConstraint("name", name="uq_indexers_name"),
        UniqueConstraint("kind", "definition_file", "url", name="uq_indexers_definition_url"),
        CheckConstraint("priority >= 0", name="ck_indexers_priority"),
        CheckConstraint("kind IN ('torznab', 'cardigann')", name="ck_indexers_kind"),
        CheckConstraint(
            "privacy IS NULL OR privacy IN ('public', 'semi-private', 'private')",
            name="ck_indexers_privacy",
        ),
        CheckConstraint(
            "(kind = 'torznab' AND base_url IS NOT NULL AND api_key_encrypted IS NOT NULL)"
            " OR (kind = 'cardigann' AND definition_file IS NOT NULL"
            " AND settings_encrypted IS NOT NULL)",
            name="ck_indexers_kind_fields",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    api_key_encrypted: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    categories: Mapped[list] = mapped_column(
        JSON, nullable=False, default=[2000]
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=25)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_success_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    last_error_kind: Mapped[str | None] = mapped_column(String(50), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    last_rss_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    query_limit_per_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    grab_limit_per_day: Mapped[int | None] = mapped_column(
        Integer, nullable=True
    )
    disabled_until: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="torznab", server_default="torznab"
    )
    definition_file: Mapped[str | None] = mapped_column(String(200), nullable=True)
    definition_version: Mapped[str | None] = mapped_column(String(20), nullable=True)
    settings_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    privacy: Mapped[str | None] = mapped_column(String(20), nullable=True)
    protocol: Mapped[str] = mapped_column(
        String(20), nullable=False, default="torrent", server_default="torrent"
    )
    supports_search: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    supports_rss: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=sa_true()
    )
    request_delay_seconds: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default="0"
    )
