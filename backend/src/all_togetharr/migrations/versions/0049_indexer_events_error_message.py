"""Add indexer_events.error_message (redacted, capped failure text).

Revision ID: 0049_indexer_events_error_message
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0049_indexer_events_error_message"
down_revision: str | None = "0048_title_origin_country"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("indexer_events") as batch_op:
        batch_op.add_column(sa.Column("error_message", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("indexer_events") as batch_op:
        batch_op.drop_column("error_message")
