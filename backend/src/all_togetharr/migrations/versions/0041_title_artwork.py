"""Add backdrop_path and artwork override URLs to titles.

Revision ID: 0041_title_artwork
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0041_title_artwork"
down_revision: str | None = "0040_downloads_seeding_done_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(
            sa.Column("backdrop_path", sa.String(length=255), nullable=True)
        )
        batch_op.add_column(
            sa.Column("poster_override_url", sa.String(length=1000), nullable=True)
        )
        batch_op.add_column(
            sa.Column("backdrop_override_url", sa.String(length=1000), nullable=True)
        )


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("backdrop_override_url")
        batch_op.drop_column("poster_override_url")
        batch_op.drop_column("backdrop_path")
