"""Add series_type column to titles.

Revision ID: 0031_series_monitoring
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0031_series_monitoring"
down_revision: str | None = "0030_jellyfin_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(sa.Column("series_type", sa.String(length=20), nullable=True))
    op.execute("UPDATE titles SET series_type = 'standard' WHERE type = 'series'")


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("series_type")
