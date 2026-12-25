"""Add indexers.last_rss_at column.

Revision ID: 0026_indexer_last_rss_at
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026_indexer_last_rss_at"
down_revision: str | None = "0025_delay_profile"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "indexers",
        sa.Column("last_rss_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("indexers", "last_rss_at")
