"""Add the seeding snapshot columns to downloads.

Revision ID: 0047_downloads_seeding_snapshot
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0047_downloads_seeding_snapshot"
down_revision: str | None = "0046_user_jellyfin_token"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.add_column(sa.Column("ratio", sa.Float(), nullable=True))
        batch_op.add_column(sa.Column("seeding_seconds", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("inactive_seconds", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("uploaded_bytes", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("upload_bps", sa.BigInteger(), nullable=True))
        batch_op.add_column(sa.Column("num_peers", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade() -> None:
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.drop_column("paused")
        batch_op.drop_column("num_peers")
        batch_op.drop_column("upload_bps")
        batch_op.drop_column("uploaded_bytes")
        batch_op.drop_column("inactive_seconds")
        batch_op.drop_column("seeding_seconds")
        batch_op.drop_column("ratio")
