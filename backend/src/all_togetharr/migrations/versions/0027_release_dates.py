"""Add title release dates columns and minimum_availability.

Revision ID: 0027_release_dates
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027_release_dates"
down_revision: str | None = "0026_indexer_last_rss_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "titles",
        sa.Column("in_cinemas_at", sa.Date(), nullable=True),
    )
    op.add_column(
        "titles",
        sa.Column("digital_release_at", sa.Date(), nullable=True),
    )
    op.add_column(
        "titles",
        sa.Column("physical_release_at", sa.Date(), nullable=True),
    )
    op.add_column(
        "titles",
        sa.Column(
            "minimum_availability",
            sa.String(20),
            nullable=False,
            server_default="released",
        ),
    )


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("minimum_availability")
        batch_op.drop_column("physical_release_at")
        batch_op.drop_column("digital_release_at")
        batch_op.drop_column("in_cinemas_at")
