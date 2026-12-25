"""Add downloads table.

Revision ID: 0016_downloads
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016_downloads"
down_revision: str | None = "0015_download_clients"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "downloads",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "title_id",
            sa.Integer(),
            sa.ForeignKey("titles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("client_kind", sa.String(length=20), nullable=False),
        sa.Column("client_tag", sa.String(length=100), nullable=False),
        sa.Column("client_hash", sa.String(length=64), nullable=True),
        sa.Column("release_name", sa.String(length=1000), nullable=False),
        sa.Column("release_guid", sa.String(length=1000), nullable=True),
        sa.Column("indexer_id", sa.Integer(), nullable=False),
        sa.Column("indexer_name", sa.String(length=200), nullable=False),
        sa.Column("quality", sa.String(length=50), nullable=True),
        sa.Column(
            "size_bytes",
            sa.BigInteger(),
            nullable=False,
        ),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("accepted", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("rejections", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column(
            "manual_override",
            sa.Boolean(),
            nullable=False,
            server_default="false",
        ),
        sa.Column(
            "state",
            sa.String(length=20),
            nullable=False,
            server_default="queued",
        ),
        sa.Column(
            "progress",
            sa.Float(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("error_kind", sa.String(length=50), nullable=True),
        sa.Column("grabbed_by_user_id", sa.Integer(), nullable=True),
        sa.Column(
            "grabbed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "state IN ('queued', 'downloading', 'completed', 'paused', "
            "'stalled', 'error', 'failed')",
            name="ck_downloads_state",
        ),
        sa.UniqueConstraint("client_tag", name="uq_downloads_client_tag"),
    )


def downgrade() -> None:
    op.drop_table("downloads")
