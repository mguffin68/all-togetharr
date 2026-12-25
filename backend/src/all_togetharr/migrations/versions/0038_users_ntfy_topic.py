"""Add ntfy_topic to users.

Revision ID: 0038_users_ntfy_topic
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0038_users_ntfy_topic"
down_revision: str | None = "0037_notification_channels"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("ntfy_topic", sa.String(64), nullable=True),
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("ntfy_topic")
