"""Tests for migration 0046_user_jellyfin_token: users.jellyfin_token_encrypted."""

import sqlalchemy as sa
from alembic import command
from sqlalchemy import create_engine, inspect, text

from all_togetharr.platform.migrations import alembic_config


def _url(tmp_path):
    return f"sqlite:///{tmp_path / 't.db'}"


def _config(tmp_path, monkeypatch):
    url = _url(tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _engine(tmp_path):
    return create_engine(_url(tmp_path))


_INSERT_ROW = """
INSERT INTO users (name, name_key, role, auth_source, password_hash, created_at)
VALUES ('alice', 'alice', 'admin', 'local', 'x', '2026-01-01 00:00:00')
"""


def test_upgrade_adds_nullable_string_column(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0046_user_jellyfin_token")
    engine = _engine(tmp_path)
    columns = inspect(engine).get_columns("users")
    col = next(c for c in columns if c["name"] == "jellyfin_token_encrypted")
    assert col["nullable"] is True
    assert isinstance(col["type"], sa.String)
    assert col["type"].length == 2000


def test_existing_rows_keep_null(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0045_import_lists")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
    command.upgrade(cfg, "0046_user_jellyfin_token")
    with engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT jellyfin_token_encrypted, name FROM users "
                "WHERE name_key='alice'"
            )
        ).one()
    assert row == (None, "alice")


def test_column_stores_a_value(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0046_user_jellyfin_token")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(
            text("UPDATE users SET jellyfin_token_encrypted='cipher' "
                 "WHERE name_key='alice'")
        )
        value = conn.execute(
            text("SELECT jellyfin_token_encrypted FROM users "
                 "WHERE name_key='alice'")
        ).scalar()
    assert value == "cipher"


def test_downgrade_drops_column_and_keeps_rows(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0046_user_jellyfin_token")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(
            text("UPDATE users SET jellyfin_token_encrypted='cipher' "
                 "WHERE name_key='alice'")
        )
    command.downgrade(cfg, "0045_import_lists")
    columns = inspect(engine).get_columns("users")
    assert "jellyfin_token_encrypted" not in [c["name"] for c in columns]
    with engine.begin() as conn:
        name = conn.execute(
            text("SELECT name FROM users WHERE name_key='alice'")
        ).scalar()
    assert name == "alice"
