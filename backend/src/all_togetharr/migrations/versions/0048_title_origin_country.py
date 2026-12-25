"""Add titles.origin_country (ISO 3166-1 alpha-2) for the country of origin.

Revision ID: 0048_title_origin_country
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0048_title_origin_country"
down_revision: str | None = "0047_downloads_seeding_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.add_column(sa.Column("origin_country", sa.String(length=2), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("titles") as batch_op:
        batch_op.drop_column("origin_country")
