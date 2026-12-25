"""Add indexers.session_encrypted for persisted Cardigann login sessions.

Revision ID: 0043_indexer_session
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0043_indexer_session"
down_revision: str | None = "0042_indexer_kind"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("indexers") as batch_op:
        batch_op.add_column(sa.Column("session_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("indexers") as batch_op:
        batch_op.drop_column("session_encrypted")
