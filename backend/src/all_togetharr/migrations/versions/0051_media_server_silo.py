"""Allow a Silo row in media_servers, with one active row.

Revision ID: 0051_media_server_silo
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0051_media_server_silo"
down_revision: str | None = "0050_title_jellyfin_item_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_COLUMNS = (
    "id, kind, base_url, api_key_encrypted, enabled, last_success_at, "
    "last_error_kind, consecutive_failures, created_at, updated_at, "
    "path_mappings, public_url, is_active, native_url"
)

_DOWNGRADE_COLUMNS = (
    "id, kind, base_url, api_key_encrypted, enabled, last_success_at, "
    "last_error_kind, consecutive_failures, created_at, updated_at, "
    "path_mappings, public_url"
)


def upgrade() -> None:
    bind = op.get_bind()
    row_count = bind.execute(sa.text("SELECT COUNT(*) FROM media_servers")).scalar_one()
    if row_count > 1:
        raise RuntimeError(
            "media_servers has more than one row; refusing to migrate to the one-active-row schema"
        )
    op.execute(
        "CREATE TABLE media_servers_new ("
        "id INTEGER NOT NULL, "
        "kind VARCHAR(20) NOT NULL, "
        "base_url VARCHAR(1000) NOT NULL, "
        "api_key_encrypted VARCHAR(2000) NOT NULL, "
        "enabled BOOLEAN NOT NULL, "
        "last_success_at DATETIME, "
        "last_error_kind VARCHAR(50), "
        "consecutive_failures INTEGER NOT NULL, "
        "created_at DATETIME NOT NULL, "
        "updated_at DATETIME NOT NULL, "
        "path_mappings JSON NOT NULL, "
        "public_url VARCHAR(1000), "
        "is_active BOOLEAN NOT NULL, "
        "native_url VARCHAR(1000), "
        "CONSTRAINT pk_media_servers PRIMARY KEY (id), "
        "CONSTRAINT ck_media_servers_ck_media_servers_kind "
        "CHECK (kind IN ('jellyfin', 'silo')), "
        "CONSTRAINT uq_media_servers_kind UNIQUE (kind)"
        ")"
    )
    # The single existing row becomes the active one, even if disabled.
    op.execute(
        f"INSERT INTO media_servers_new ({_UPGRADE_COLUMNS}) "
        "SELECT id, kind, base_url, api_key_encrypted, enabled, "
        "last_success_at, last_error_kind, consecutive_failures, "
        "created_at, updated_at, path_mappings, public_url, 1, NULL "
        "FROM media_servers"
    )
    op.execute("DROP TABLE media_servers")
    op.execute("ALTER TABLE media_servers_new RENAME TO media_servers")
    op.execute(
        "CREATE UNIQUE INDEX ix_media_servers_is_active "
        "ON media_servers (is_active) WHERE is_active = 1"
    )


def downgrade() -> None:
    bind = op.get_bind()
    silo_active = bind.execute(
        sa.text("SELECT is_active FROM media_servers WHERE kind = 'silo'")
    ).scalar_one_or_none()
    if silo_active == 1:
        op.execute("UPDATE titles SET jellyfin_item_id = NULL, watched_by = '[]'")
        op.execute("UPDATE episodes SET watched_by = '[]'")
        op.execute("UPDATE media_files SET jellyfin_item_id = NULL")
    op.execute("DELETE FROM media_servers WHERE kind = 'silo'")
    op.execute(
        "CREATE TABLE media_servers_new ("
        "id INTEGER NOT NULL, "
        "kind VARCHAR(20) NOT NULL, "
        "base_url VARCHAR(1000) NOT NULL, "
        "api_key_encrypted VARCHAR(2000) NOT NULL, "
        "enabled BOOLEAN NOT NULL, "
        "last_success_at DATETIME, "
        "last_error_kind VARCHAR(50), "
        "consecutive_failures INTEGER NOT NULL, "
        "created_at DATETIME NOT NULL, "
        "updated_at DATETIME NOT NULL, "
        "path_mappings JSON DEFAULT '[]' NOT NULL, "
        "public_url VARCHAR(1000), "
        "CONSTRAINT pk_media_servers PRIMARY KEY (id), "
        "CONSTRAINT ck_media_servers_ck_media_servers_kind "
        "CHECK (kind IN ('jellyfin'))"
        ")"
    )
    op.execute(
        f"INSERT INTO media_servers_new ({_DOWNGRADE_COLUMNS}) "
        "SELECT id, kind, base_url, api_key_encrypted, enabled, "
        "last_success_at, last_error_kind, consecutive_failures, "
        "created_at, updated_at, path_mappings, public_url "
        "FROM media_servers"
    )
    op.execute("DROP TABLE media_servers")
    op.execute("ALTER TABLE media_servers_new RENAME TO media_servers")
