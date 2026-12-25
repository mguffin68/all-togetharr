"""Add import_lists and import_list_items tables.

Revision ID: 0045_import_lists
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0045_import_lists"
down_revision: str | None = "0044_title_series_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "import_lists",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default="1",
        ),
        sa.Column("source", sa.String(200), nullable=False),
        sa.Column("quality_profile_id", sa.Integer(), nullable=True),
        sa.Column("movie_root_folder_id", sa.Integer(), nullable=True),
        sa.Column("series_root_folder_id", sa.Integer(), nullable=True),
        sa.Column(
            "monitor",
            sa.String(20),
            nullable=False,
            server_default="all",
        ),
        sa.Column(
            "minimum_availability",
            sa.String(20),
            nullable=False,
            server_default="released",
        ),
        sa.Column(
            "search_on_add",
            sa.Boolean(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "sync_interval_hours",
            sa.Integer(),
            nullable=False,
            server_default="12",
        ),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(50), nullable=True),
        sa.Column(
            "last_added",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.UniqueConstraint("name", name="uq_import_lists_name"),
        sa.CheckConstraint(
            "kind IN ('tmdb_list', 'jellyfin_favorites')",
            name="ck_import_lists_kind",
        ),
        sa.CheckConstraint(
            "sync_interval_hours BETWEEN 1 AND 168",
            name="ck_import_lists_interval",
        ),
    )
    op.create_table(
        "import_list_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "list_id",
            sa.Integer(),
            sa.ForeignKey("import_lists.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("tmdb_id", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(10), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "list_id",
            "tmdb_id",
            "type",
            name="uq_import_list_items_list_tmdb_type",
        ),
    )
    op.create_index(
        "ix_import_list_items_list_id",
        "import_list_items",
        ["list_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_import_list_items_list_id", table_name="import_list_items")
    op.drop_table("import_list_items")
    op.drop_table("import_lists")