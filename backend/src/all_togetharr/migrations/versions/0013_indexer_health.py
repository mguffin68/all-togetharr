"""Add indexer health columns.

Revision ID: 0013_indexer_health
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013_indexer_health"
down_revision: str | None = "0012_indexers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "indexers",
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "indexers",
        sa.Column("last_error_kind", sa.String(length=50), nullable=True),
    )
    op.add_column(
        "indexers",
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("indexers", "consecutive_failures")
    op.drop_column("indexers", "last_error_kind")
    op.drop_column("indexers", "last_success_at")
