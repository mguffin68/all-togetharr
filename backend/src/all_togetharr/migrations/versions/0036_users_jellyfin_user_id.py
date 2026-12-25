"""Add jellyfin_user_id to users.

Revision ID: 0036_users_jellyfin_user_id
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0036_users_jellyfin_user_id"
down_revision: str | None = "0035_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("jellyfin_user_id", sa.String(64), nullable=True),
        )
        batch_op.create_unique_constraint(
            "uq_users_jellyfin_user_id", ["jellyfin_user_id"]
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint(
            "uq_users_jellyfin_user_id", type_="unique"
        )
        batch_op.drop_column("jellyfin_user_id")
