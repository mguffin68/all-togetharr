"""Add watched_by column to episodes.

Revision ID: 0034_episode_watched_by
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0034_episode_watched_by"
down_revision: str | None = "0033_download_episodes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("episodes") as batch_op:
        batch_op.add_column(sa.Column("watched_by", sa.JSON(), nullable=True))
    op.execute("UPDATE episodes SET watched_by = '[]' WHERE watched_by IS NULL")
    with op.batch_alter_table("episodes") as batch_op:
        batch_op.alter_column("watched_by", existing_type=sa.JSON(), nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("episodes") as batch_op:
        batch_op.drop_column("watched_by")
