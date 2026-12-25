"""Download client and remote path mapping ORM models."""

from datetime import UTC, datetime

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


class DownloadClient(Base):
    __tablename__ = "download_clients"

    __table_args__ = (
        UniqueConstraint("kind", name="uq_download_clients_kind"),
        CheckConstraint("kind IN ('qbittorrent', 'embedded')", name="ck_download_clients_kind"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    base_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    username: Mapped[str] = mapped_column(String(200), nullable=False)
    password_encrypted: Mapped[str] = mapped_column(String(2000), nullable=False)
    category: Mapped[str] = mapped_column(String(100), nullable=False, default="all-togetharr")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_success_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True
    )
    last_error_kind: Mapped[str | None] = mapped_column(String(50), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class RemotePathMapping(Base):
    __tablename__ = "remote_path_mappings"

    __table_args__ = (
        UniqueConstraint("remote_path", name="uq_remote_path_mappings_remote_path"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    remote_path: Mapped[str] = mapped_column(String(2000), nullable=False)
    local_path: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )


class Download(Base):
    __tablename__ = "downloads"

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'downloading', 'completed', 'paused', 'stalled', "
            "'error', 'failed')",
            name="ck_downloads_state",
        ),
        UniqueConstraint("client_tag", name="uq_downloads_client_tag"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_kind: Mapped[str] = mapped_column(String(20), nullable=False)
    client_tag: Mapped[str] = mapped_column(String(100), nullable=False)
    client_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    release_name: Mapped[str] = mapped_column(String(1000), nullable=False)
    release_guid: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    indexer_id: Mapped[int] = mapped_column(Integer, nullable=False)
    indexer_name: Mapped[str] = mapped_column(String(200), nullable=False)
    quality: Mapped[str | None] = mapped_column(String(50), nullable=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    format_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    accepted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    rejections: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    manual_override: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False, default="queued")
    progress: Mapped[float] = mapped_column(Float, nullable=False, default=0)
    error_kind: Mapped[str | None] = mapped_column(String(50), nullable=True)
    grabbed_by_user_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    grabbed_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )
    stalled_since: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True,
    )
    imported_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True,
    )
    speed_bps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    eta_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    season_pack: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    seeding_done_at: Mapped[datetime | None] = mapped_column(
        UtcDateTime, nullable=True,
    )
    ratio: Mapped[float | None] = mapped_column(Float, nullable=True)
    seeding_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    inactive_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    upload_bps: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    num_peers: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    episodes: Mapped[list["DownloadEpisode"]] = relationship(
        "DownloadEpisode",
        back_populates="download",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class DownloadEpisode(Base):
    __tablename__ = "download_episodes"

    __table_args__ = ()

    download_id: Mapped[int] = mapped_column(
        ForeignKey("downloads.id", ondelete="CASCADE"), primary_key=True
    )
    episode_id: Mapped[int] = mapped_column(
        ForeignKey("episodes.id", ondelete="CASCADE"), primary_key=True, index=True
    )

    download: Mapped["Download"] = relationship(
        "Download", back_populates="episodes"
    )


class BlocklistEntry(Base):
    __tablename__ = "blocklist"

    id: Mapped[int] = mapped_column(primary_key=True)
    title_id: Mapped[int] = mapped_column(
        ForeignKey("titles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    indexer_id: Mapped[int] = mapped_column(Integer, nullable=False)
    release_guid: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    release_name: Mapped[str] = mapped_column(String(1000), nullable=False)
    reason: Mapped[str] = mapped_column(String(50), nullable=False)
    download_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
