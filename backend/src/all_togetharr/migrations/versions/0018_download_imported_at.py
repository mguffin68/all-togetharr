"""Add imported_at column to downloads.

Revision ID: 0018_download_imported_at
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0018_download_imported_at"
down_revision: str | None = "0017_blocklist"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "downloads",
        sa.Column(
            "imported_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("downloads", "imported_at")
