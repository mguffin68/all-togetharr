"""Add media file probe columns (video_codec, resolution, hdr, audio, subtitle_languages).

Revision ID: 0028_media_info
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028_media_info"
down_revision: str | None = "0027_release_dates"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "media_files",
        sa.Column("video_codec", sa.String(50), nullable=True),
    )
    op.add_column(
        "media_files",
        sa.Column("resolution", sa.String(20), nullable=True),
    )
    op.add_column(
        "media_files",
        sa.Column("hdr", sa.String(10), nullable=True),
    )
    op.add_column(
        "media_files",
        sa.Column("audio", sa.JSON(), nullable=True),
    )
    op.add_column(
        "media_files",
        sa.Column("subtitle_languages", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("media_files") as batch_op:
        batch_op.drop_column("subtitle_languages")
        batch_op.drop_column("audio")
        batch_op.drop_column("hdr")
        batch_op.drop_column("resolution")
        batch_op.drop_column("video_codec")
