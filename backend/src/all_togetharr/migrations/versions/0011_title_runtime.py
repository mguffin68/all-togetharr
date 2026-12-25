"""Add runtime_minutes to titles.

Revision ID: 0011_title_runtime
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_title_runtime"
down_revision: str | None = "0010_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "titles",
        sa.Column("runtime_minutes", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("titles", "runtime_minutes")
