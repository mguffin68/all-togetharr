"""Add titles.jellyfin_item_id for series-level Jellyfin deep links.

Revision ID: 0050_title_jellyfin_item_id
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050_title_jellyfin_item_id"
down_revision: str | None = "0049_indexer_events_error_message"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(sa.Column("jellyfin_item_id", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("jellyfin_item_id")
