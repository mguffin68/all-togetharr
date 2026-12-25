"""Quality definitions, quality profile and release ORM models."""

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from all_togetharr.platform.db import Base, UtcDateTime

if TYPE_CHECKING:
    from all_togetharr.catalog.models import Title


class QualityDefinition(Base):
    __tablename__ = "quality_definitions"

    __table_args__ = (
        UniqueConstraint("name", name="uq_quality_definitions_name"),
        UniqueConstraint("rank", name="uq_quality_definitions_rank"),
        CheckConstraint("rank >= 0", name="ck_quality_definitions_rank"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(50), nullable=False)
    rank: Mapped[int] = mapped_column(Integer, nullable=False)
    min_mb_per_min: Mapped[float] = mapped_column(Float, nullable=False)
    max_mb_per_min: Mapped[float | None] = mapped_column(Float, nullable=True)


class QualityProfile(Base):
    __tablename__ = "quality_profiles"

    __table_args__ = (
        UniqueConstraint("name", name="uq_quality_profiles_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    qualities: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    cutoff: Mapped[str] = mapped_column(String(50), nullable=False)
    is_default: Mapped[bool] = mapped_column(nullable=False, default=False)
    # Custom-format scoring: {format_id: points}; the engine sums the points
    # of every format that matches a release and compares the total against
    # the two thresholds below.
    format_scores: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    min_format_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cutoff_format_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Release(Base):
    __tablename__ = "releases"

    __table_args__ = (
        CheckConstraint("score >= 0", name="ck_releases_score"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    indexer_id: Mapped[int] = mapped_column(Integer, nullable=False)
    indexer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    guid: Mapped[str] = mapped_column(String(1000), nullable=False)
    name: Mapped[str] = mapped_column(String(1000), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    seeders: Mapped[int | None] = mapped_column(Integer, nullable=True)
    peers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    download_url_encrypted: Mapped[str | None] = mapped_column(
        String(2000), nullable=True
    )
    magnet_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    info_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    flags: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    quality: Mapped[str | None] = mapped_column(String(50), nullable=True)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    format_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    matched_formats: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    rejections: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    first_seen_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    searched_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    search_season: Mapped[int | None] = mapped_column(Integer, nullable=True)
    search_episode: Mapped[int | None] = mapped_column(Integer, nullable=True)
    episode_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    season_pack: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    title: Mapped["Title"] = relationship(
        "Title",
        back_populates="releases",
    )


class CustomFormat(Base):
    __tablename__ = "custom_formats"

    __table_args__ = (
        UniqueConstraint("name", name="uq_custom_formats_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    include_when_renaming: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    specifications: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class ReleaseProfile(Base):
    __tablename__ = "release_profiles"

    __table_args__ = (
        UniqueConstraint("name", name="uq_release_profiles_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    must_contain: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    must_not_contain: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class DelayProfile(Base):
    __tablename__ = "delay_profiles"

    __table_args__ = (
        UniqueConstraint("id", name="uq_delay_profiles_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    delay_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bypass_if_highest_quality: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
