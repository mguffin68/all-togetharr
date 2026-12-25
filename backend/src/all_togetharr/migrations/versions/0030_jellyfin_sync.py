"""Add Jellyfin sync fields: path_mappings, public_url, watched_by.

Revision ID: 0030_jellyfin_sync
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0030_jellyfin_sync"
down_revision: str | None = "0029_indexer_stats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("media_servers") as batch_op:
        batch_op.add_column(
            sa.Column("path_mappings", sa.JSON(), nullable=False, server_default="[]")
        )
        batch_op.add_column(
            sa.Column("public_url", sa.String(length=1000), nullable=True)
        )
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(sa.Column("watched_by", sa.JSON(), nullable=True))
    op.execute("UPDATE titles SET watched_by = '[]' WHERE watched_by IS NULL")
    with op.batch_alter_table("titles") as batch_op:
        batch_op.alter_column(
            "watched_by", existing_type=sa.JSON(), nullable=False
        )


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("watched_by")
    with op.batch_alter_table("media_servers") as batch_op:
        batch_op.drop_column("public_url")
        batch_op.drop_column("path_mappings")
