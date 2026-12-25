"""Add delay_profiles table and releases.first_seen_at column.

Revision ID: 0025_delay_profile
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision: str = "0025_delay_profile"
down_revision: str | None = "0024_release_profiles"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "releases",
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "delay_profiles",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("delay_minutes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "bypass_if_highest_quality",
            sa.Boolean(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
        sa.UniqueConstraint("id", name="uq_delay_profiles_id"),
    )

    op.execute(
        text(
            "INSERT INTO delay_profiles (id, delay_minutes, bypass_if_highest_quality, updated_at) "
            "VALUES (1, 0, 0, datetime('now'))"
        )
    )


def downgrade() -> None:
    op.execute(text("DELETE FROM delay_profiles"))
    op.drop_table("delay_profiles")
    op.drop_column("releases", "first_seen_at")
