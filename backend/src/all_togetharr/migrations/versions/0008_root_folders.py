"""Add root_folders table.

Revision ID: 0008_root_folders
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008_root_folders"
down_revision: str | None = "0007_title_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "root_folders",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("path", sa.String(length=1024), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("path", name="uq_root_folders_path"),
    )


def downgrade() -> None:
    op.drop_table("root_folders")
