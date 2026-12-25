"""Add seeding_done_at column to downloads.

Revision ID: 0040_downloads_seeding_done_at
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0040_downloads_seeding_done_at"
down_revision: str | None = "0039_download_client_embedded"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.add_column(
            sa.Column("seeding_done_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.drop_column("seeding_done_at")
