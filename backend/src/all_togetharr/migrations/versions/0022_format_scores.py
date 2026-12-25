"""Add custom format score columns to quality_profiles and releases.

Revision ID: 0022_format_scores
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0022_format_scores"
down_revision: str | None = "0021_custom_formats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("quality_profiles") as batch_op:
        batch_op.add_column(
            sa.Column("format_scores", sa.JSON(), nullable=False, server_default="{}"),
        )
        batch_op.add_column(
            sa.Column("min_format_score", sa.Integer(), nullable=False, server_default="0"),
        )
        batch_op.add_column(
            sa.Column(
                "cutoff_format_score", sa.Integer(), nullable=False, server_default="0"
            ),
        )
    with op.batch_alter_table("releases") as batch_op:
        batch_op.add_column(
            sa.Column("format_score", sa.Integer(), nullable=False, server_default="0"),
        )
        batch_op.add_column(
            sa.Column("matched_formats", sa.JSON(), nullable=False, server_default="[]"),
        )


def downgrade() -> None:
    with op.batch_alter_table("quality_profiles") as batch_op:
        batch_op.drop_column("cutoff_format_score")
        batch_op.drop_column("min_format_score")
        batch_op.drop_column("format_scores")
    with op.batch_alter_table("releases") as batch_op:
        batch_op.drop_column("matched_formats")
        batch_op.drop_column("format_score")
