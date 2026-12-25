"""Add media_servers table.

Revision ID: 0019_media_server
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0019_media_server"
down_revision: str | None = "0018_download_imported_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "media_servers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("base_url", sa.String(length=1000), nullable=False),
        sa.Column("api_key_encrypted", sa.String(length=2000), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, default=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_kind", sa.String(length=50), nullable=True),
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, default=0),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('jellyfin')", name="ck_media_servers_kind"),
    )


def downgrade() -> None:
    op.drop_table("media_servers")
