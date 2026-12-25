"""Add custom_formats table.

Revision ID: 0021_custom_formats
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021_custom_formats"
down_revision: str | None = "0020_download_speed_eta"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "custom_formats",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False, unique=True),
        sa.Column(
            "include_when_renaming",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("specifications", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )


def downgrade() -> None:
    op.drop_table("custom_formats")
