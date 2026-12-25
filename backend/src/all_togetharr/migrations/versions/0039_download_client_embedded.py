"""Allow embedded as a download client kind.

Revision ID: 0039_download_client_embedded
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0039_download_client_embedded"
down_revision: str | None = "0038_users_ntfy_topic"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("download_clients") as batch_op:
        batch_op.drop_constraint("ck_download_clients_kind", type_="check")
        batch_op.create_check_constraint(
            "ck_download_clients_kind",
            "kind IN ('qbittorrent', 'embedded')",
        )


def downgrade() -> None:
    op.execute("DELETE FROM download_clients WHERE kind = 'embedded'")
    with op.batch_alter_table("download_clients") as batch_op:
        batch_op.drop_constraint("ck_download_clients_kind", type_="check")
        batch_op.create_check_constraint(
            "ck_download_clients_kind",
            "kind IN ('qbittorrent')",
        )
