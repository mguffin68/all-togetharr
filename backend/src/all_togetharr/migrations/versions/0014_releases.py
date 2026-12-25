"""Add releases table.

Revision ID: 0014_releases
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014_releases"
down_revision: str | None = "0013_indexer_health"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "releases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "title_id",
            sa.Integer(),
            sa.ForeignKey("titles.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("indexer_id", sa.Integer(), nullable=False),
        sa.Column("indexer_name", sa.String(length=200), nullable=False),
        sa.Column("guid", sa.String(length=1000), nullable=False),
        sa.Column("name", sa.String(length=1000), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("seeders", sa.Integer(), nullable=True),
        sa.Column("peers", sa.Integer(), nullable=True),
        sa.Column(
            "download_url_encrypted",
            sa.String(length=2000),
            nullable=True,
        ),
        sa.Column("magnet_url", sa.String(length=1000), nullable=True),
        sa.Column("info_url", sa.String(length=1000), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("flags", sa.JSON(), nullable=False),
        sa.Column("quality", sa.String(length=50), nullable=True),
        sa.Column("accepted", sa.Boolean(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("rejections", sa.JSON(), nullable=False),
        sa.Column(
            "searched_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("score >= 0", name="ck_releases_score"),
    )


def downgrade() -> None:
    op.drop_table("releases")
