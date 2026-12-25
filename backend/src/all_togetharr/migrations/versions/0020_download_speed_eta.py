"""Add speed_bps and eta_seconds to downloads table.

Revision ID: 0020_download_speed_eta
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0020_download_speed_eta"
down_revision: str | None = "0019_media_server"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("downloads", sa.Column("speed_bps", sa.BigInteger(), nullable=True))
    op.add_column("downloads", sa.Column("eta_seconds", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("downloads", "eta_seconds")
    op.drop_column("downloads", "speed_bps")