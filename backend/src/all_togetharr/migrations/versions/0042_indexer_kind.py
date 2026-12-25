"""Add indexer kind, definition, and privacy fields.

Revision ID: 0042_indexer_kind
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0042_indexer_kind"
down_revision: str | None = "0041_title_artwork"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("indexers") as batch_op:
        batch_op.add_column(
            sa.Column("kind", sa.String(length=20), nullable=False, server_default="torznab")
        )
        batch_op.add_column(
            sa.Column("definition_file", sa.String(length=200), nullable=True)
        )
        batch_op.add_column(
            sa.Column("definition_version", sa.String(length=20), nullable=True)
        )
        batch_op.add_column(
            sa.Column("settings_encrypted", sa.Text(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("url", sa.String(length=1000), nullable=True)
        )
        batch_op.add_column(
            sa.Column("privacy", sa.String(length=20), nullable=True)
        )
        batch_op.add_column(
            sa.Column("protocol", sa.String(length=20), nullable=False, server_default="torrent")
        )
        batch_op.add_column(
            sa.Column("supports_search", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column("supports_rss", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch_op.add_column(
            sa.Column("request_delay_seconds", sa.Float(), nullable=False, server_default="0")
        )
        batch_op.alter_column("base_url", existing_type=sa.String(length=1000), nullable=True)
        batch_op.alter_column(
            "api_key_encrypted", existing_type=sa.String(length=2000), nullable=True
        )
        batch_op.create_check_constraint("ck_indexers_kind", "kind IN ('torznab', 'cardigann')")
        batch_op.create_check_constraint(
            "ck_indexers_privacy",
            "privacy IS NULL OR privacy IN ('public', 'semi-private', 'private')",
        )
        batch_op.create_check_constraint(
            "ck_indexers_kind_fields",
            "(kind = 'torznab' AND base_url IS NOT NULL AND api_key_encrypted IS NOT NULL)"
            " OR (kind = 'cardigann' AND definition_file IS NOT NULL"
            " AND settings_encrypted IS NOT NULL)",
        )
        batch_op.create_unique_constraint(
            "uq_indexers_definition_url", ["kind", "definition_file", "url"]
        )


def downgrade() -> None:
    op.execute("DELETE FROM indexers WHERE kind = 'cardigann'")
    with op.batch_alter_table("indexers") as batch_op:
        batch_op.drop_constraint("uq_indexers_definition_url", type_="unique")
        batch_op.drop_constraint("ck_indexers_kind_fields", type_="check")
        batch_op.drop_constraint("ck_indexers_privacy", type_="check")
        batch_op.drop_constraint("ck_indexers_kind", type_="check")
        batch_op.alter_column(
            "api_key_encrypted", existing_type=sa.String(length=2000), nullable=False
        )
        batch_op.alter_column("base_url", existing_type=sa.String(length=1000), nullable=False)
        for name in ("request_delay_seconds", "supports_rss", "supports_search",
                     "protocol", "privacy", "url", "settings_encrypted",
                     "definition_version", "definition_file", "kind"):
            batch_op.drop_column(name)
