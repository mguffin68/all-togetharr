"""Add download clients and remote path mappings.

Revision ID: 0015_download_clients
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015_download_clients"
down_revision: str | None = "0014_releases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "download_clients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("base_url", sa.String(length=1000), nullable=False),
        sa.Column("username", sa.String(length=200), nullable=False),
        sa.Column(
            "password_encrypted",
            sa.String(length=2000),
            nullable=False,
        ),
        sa.Column(
            "category",
            sa.String(length=100),
            nullable=False,
            server_default="all-togetharr",
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_kind", sa.String(length=50), nullable=True),
        sa.Column(
            "consecutive_failures",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "created_at",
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
        sa.CheckConstraint("kind IN ('qbittorrent')", name="ck_download_clients_kind"),
        sa.UniqueConstraint("kind", name="uq_download_clients_kind"),
    )

    op.create_table(
        "remote_path_mappings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("remote_path", sa.String(length=2000), nullable=False),
        sa.Column("local_path", sa.String(length=2000), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("remote_path", name="uq_remote_path_mappings_remote_path"),
    )


def downgrade() -> None:
    op.drop_table("remote_path_mappings")
    op.drop_table("download_clients")
