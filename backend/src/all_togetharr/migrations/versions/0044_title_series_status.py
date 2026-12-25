"""Add titles.series_status (continuing / ended / upcoming) for series cards.

Revision ID: 0044_title_series_status
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0044_title_series_status"
down_revision: str | None = "0043_indexer_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(sa.Column("series_status", sa.String(length=20), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("series_status")