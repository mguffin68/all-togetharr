"""Add blocklist table and stalled_since column.

Revision ID: 0017_blocklist
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017_blocklist"
down_revision: str | None = "0016_downloads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "downloads",
        sa.Column(
            "stalled_since",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )

    op.create_table(
        "blocklist",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "title_id",
            sa.Integer(),
            sa.ForeignKey("titles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("indexer_id", sa.Integer(), nullable=False),
        sa.Column("release_guid", sa.String(length=1000), nullable=True),
        sa.Column("release_name", sa.String(length=1000), nullable=False),
        sa.Column("reason", sa.String(length=50), nullable=False),
        sa.Column("download_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_blocklist_title_id", "blocklist", ["title_id"])


def downgrade() -> None:
    op.drop_index("ix_blocklist_title_id", table_name="blocklist")
    op.drop_table("blocklist")
    op.drop_column("downloads", "stalled_since")
