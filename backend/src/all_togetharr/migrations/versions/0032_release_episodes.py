"""Add episode search columns to releases.

Revision ID: 0032_release_episodes
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0032_release_episodes"
down_revision: str | None = "0031_series_monitoring"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("releases") as batch_op:
        batch_op.add_column(sa.Column("search_season", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("search_episode", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("episode_ids", sa.JSON(), nullable=True))
        batch_op.add_column(sa.Column("season_pack", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("releases") as batch_op:
        batch_op.drop_column("season_pack")
        batch_op.drop_column("episode_ids")
        batch_op.drop_column("search_episode")
        batch_op.drop_column("search_season")
