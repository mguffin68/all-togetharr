"""Add download_episodes table and season_pack column to downloads.

Revision ID: 0033_download_episodes
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0033_download_episodes"
down_revision: str | None = "0032_release_episodes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "download_episodes",
        sa.Column("download_id", sa.Integer(), nullable=False),
        sa.Column("episode_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["download_id"],
            ["downloads.id"],
            name="fk_download_episodes_download",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["episodes.id"],
            name="fk_download_episodes_episode",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("download_id", "episode_id", name="pk_download_episodes"),
    )
    op.create_index(
        "ix_download_episodes_episode_id",
        "download_episodes",
        ["episode_id"],
    )
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.add_column(sa.Column("season_pack", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("downloads") as batch_op:
        batch_op.drop_column("season_pack")
    op.drop_index("ix_download_episodes_episode_id", table_name="download_episodes")
    op.drop_table("download_episodes")
