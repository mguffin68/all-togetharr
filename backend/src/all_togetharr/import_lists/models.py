"""Import list and import list item models."""

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from all_togetharr.platform.db import Base, UtcDateTime

IMPORT_LIST_KINDS = ("tmdb_list", "jellyfin_favorites")


class ImportList(Base):
    __tablename__ = "import_lists"
    __table_args__ = (
        UniqueConstraint("name", name="uq_import_lists_name"),
        CheckConstraint(
            "kind IN ('tmdb_list', 'jellyfin_favorites')",
            name="ck_import_lists_kind",
        ),
        CheckConstraint(
            "sync_interval_hours BETWEEN 1 AND 168",
            name="ck_import_lists_interval",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    source: Mapped[str] = mapped_column(String(200), nullable=False)
    quality_profile_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    movie_root_folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    series_root_folder_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monitor: Mapped[str] = mapped_column(String(20), nullable=False, default="all")
    minimum_availability: Mapped[str] = mapped_column(
        String(20), nullable=False, default="released"
    )
    search_on_add: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    sync_interval_hours: Mapped[int] = mapped_column(
        Integer, nullable=False, default=12
    )
    last_synced_at: Mapped[datetime | None] = mapped_column(UtcDateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(50), nullable=True)
    last_added: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )

    items: Mapped[list["ImportListItem"]] = relationship(
        "ImportListItem", back_populates="import_list", cascade="all, delete-orphan"
    )


class ImportListItem(Base):
    __tablename__ = "import_list_items"
    __table_args__ = (
        UniqueConstraint(
            "list_id", "tmdb_id", "type", name="uq_import_list_items_list_tmdb_type"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    list_id: Mapped[int] = mapped_column(
        ForeignKey("import_lists.id", ondelete="CASCADE"), nullable=False, index=True
    )
    tmdb_id: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(10), nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        UtcDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )

    import_list: Mapped["ImportList"] = relationship(
        "ImportList", back_populates="items"
    )