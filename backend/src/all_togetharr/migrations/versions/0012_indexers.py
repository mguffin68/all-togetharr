"""Add indexers table.

Revision ID: 0012_indexers
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_indexers"
down_revision: str | None = "0011_title_runtime"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "indexers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("base_url", sa.String(length=1000), nullable=False),
        sa.Column("api_key_encrypted", sa.String(length=2000), nullable=False),
        sa.Column("categories", sa.JSON(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="25"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("name", name="uq_indexers_name"),
        sa.CheckConstraint("priority >= 0", name="ck_indexers_priority"),
    )


def downgrade() -> None:
    op.drop_table("indexers")
