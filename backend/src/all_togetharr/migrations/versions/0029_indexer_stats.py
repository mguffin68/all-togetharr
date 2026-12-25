"""Add indexer stats: events table, daily limits, backoff columns.

Revision ID: 0029_indexer_stats
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0029_indexer_stats"
down_revision: str | None = "0028_media_info"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "indexer_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "indexer_id",
            sa.Integer(),
            sa.ForeignKey("indexers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("elapsed_ms", sa.Integer(), nullable=True),
        sa.Column("error_kind", sa.String(50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_indexer_events_indexer_id_created_at",
        "indexer_events",
        ["indexer_id", "created_at"],
    )

    op.add_column(
        "indexers",
        sa.Column("query_limit_per_day", sa.Integer(), nullable=True),
    )
    op.add_column(
        "indexers",
        sa.Column("grab_limit_per_day", sa.Integer(), nullable=True),
    )
    op.add_column(
        "indexers",
        sa.Column("disabled_until", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("indexers") as batch_op:
        batch_op.drop_column("disabled_until")
        batch_op.drop_column("grab_limit_per_day")
        batch_op.drop_column("query_limit_per_day")

    op.drop_table("indexer_events")
