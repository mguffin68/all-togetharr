"""Add users.jellyfin_token_encrypted.

Revision ID: 0046_user_jellyfin_token
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0046_user_jellyfin_token"
down_revision: str | None = "0045_import_lists"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(
            sa.Column("jellyfin_token_encrypted", sa.String(2000), nullable=True),
        )


def downgrade() -> None:
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("jellyfin_token_encrypted")
