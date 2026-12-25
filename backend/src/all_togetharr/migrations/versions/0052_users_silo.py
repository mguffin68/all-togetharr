"""Add Silo user linking to users: silo_user_id and silo_token_encrypted.

Revision ID: 0052_users_silo
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0052_users_silo"
down_revision: str | None = "0051_media_server_silo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_COLUMNS = (
    "id, name, name_key, role, auth_source, password_hash, created_at, "
    "jellyfin_user_id, ntfy_topic, jellyfin_token_encrypted, silo_user_id, "
    "silo_token_encrypted"
)

_DOWNGRADE_COLUMNS = (
    "id, name, name_key, role, auth_source, password_hash, created_at, "
    "jellyfin_user_id, ntfy_topic, jellyfin_token_encrypted"
)


def upgrade() -> None:
    op.execute(
        "CREATE TABLE users_new ("
        "id INTEGER NOT NULL, "
        "name VARCHAR(100) NOT NULL, "
        "name_key VARCHAR(100) NOT NULL, "
        "role VARCHAR(20) NOT NULL, "
        "auth_source VARCHAR(20) NOT NULL, "
        "password_hash VARCHAR(255), "
        "created_at DATETIME NOT NULL, "
        "jellyfin_user_id VARCHAR(64), "
        "ntfy_topic VARCHAR(64), "
        "jellyfin_token_encrypted VARCHAR(2000), "
        "silo_user_id VARCHAR(64), "
        "silo_token_encrypted VARCHAR(2000), "
        "CONSTRAINT pk_users PRIMARY KEY (id), "
        "CONSTRAINT ck_users_local_has_password "
        "CHECK (auth_source != 'local' OR password_hash IS NOT NULL), "
        "CONSTRAINT ck_users_role "
        "CHECK (role IN ('admin', 'manager', 'requester', 'viewer')), "
        "CONSTRAINT uq_users_name_key UNIQUE (name_key), "
        "CONSTRAINT ck_users_auth_source "
        "CHECK (auth_source IN ('local', 'jellyfin', 'oidc', 'silo')), "
        "CONSTRAINT uq_users_jellyfin_user_id UNIQUE (jellyfin_user_id), "
        "CONSTRAINT uq_users_silo_user_id UNIQUE (silo_user_id)"
        ")"
    )
    op.execute(
        f"INSERT INTO users_new ({_UPGRADE_COLUMNS}) "
        "SELECT id, name, name_key, role, auth_source, password_hash, "
        "created_at, jellyfin_user_id, ntfy_topic, jellyfin_token_encrypted, "
        "NULL, NULL FROM users"
    )
    op.execute("DROP TABLE users")
    op.execute("ALTER TABLE users_new RENAME TO users")


def downgrade() -> None:
    op.execute(
        "CREATE TABLE users_new ("
        "id INTEGER NOT NULL, "
        "name VARCHAR(100) NOT NULL, "
        "name_key VARCHAR(100) NOT NULL, "
        "role VARCHAR(20) NOT NULL, "
        "auth_source VARCHAR(20) NOT NULL, "
        "password_hash VARCHAR(255), "
        "created_at DATETIME NOT NULL, "
        "jellyfin_user_id VARCHAR(64), "
        "ntfy_topic VARCHAR(64), "
        "jellyfin_token_encrypted VARCHAR(2000), "
        "CONSTRAINT pk_users PRIMARY KEY (id), "
        "CONSTRAINT ck_users_local_has_password "
        "CHECK (auth_source != 'local' OR password_hash IS NOT NULL), "
        "CONSTRAINT ck_users_role "
        "CHECK (role IN ('admin', 'manager', 'requester', 'viewer')), "
        "CONSTRAINT uq_users_name_key UNIQUE (name_key), "
        "CONSTRAINT ck_users_auth_source "
        "CHECK (auth_source IN ('local', 'jellyfin', 'oidc')), "
        "CONSTRAINT uq_users_jellyfin_user_id UNIQUE (jellyfin_user_id)"
        ")"
    )
    op.execute(
        f"INSERT INTO users_new ({_DOWNGRADE_COLUMNS}) "
        "SELECT id, name, name_key, role, "
        "CASE "
        "WHEN auth_source = 'silo' AND password_hash IS NULL THEN 'jellyfin' "
        "WHEN auth_source = 'silo' AND password_hash IS NOT NULL THEN 'local' "
        "ELSE auth_source END, "
        "password_hash, created_at, jellyfin_user_id, ntfy_topic, "
        "jellyfin_token_encrypted FROM users"
    )
    op.execute("DROP TABLE users")
    op.execute("ALTER TABLE users_new RENAME TO users")
