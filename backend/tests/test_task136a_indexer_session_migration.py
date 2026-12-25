"""Tests for migration 0043_indexer_session: indexers.session_encrypted."""

import importlib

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
INSERT INTO indexers (name, kind, definition_file, settings_encrypted, url, categories,
  priority, enabled, consecutive_failures, created_at)
VALUES ('c1', 'cardigann', '1337x', 'x', 'https://1337x.to/', '[2000]', 25, 1, 0,
        '2026-01-01 00:00:00')
"""


def test_upgrade_adds_nullable_text_column(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0043_indexer_session")
    engine = _engine(tmp_path)
    columns = inspect(engine).get_columns("indexers")
    col = next(c for c in columns if c["name"] == "session_encrypted")
    assert col["nullable"] is True
    assert isinstance(col["type"], sa.Text)


def test_existing_rows_keep_null(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0042_indexer_kind")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
    command.upgrade(cfg, "0043_indexer_session")
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT session_encrypted, settings_encrypted FROM indexers WHERE name='c1'")
        ).one()
    assert row[0] is None
    assert row[1] == "x"


def test_column_stores_a_value(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0043_indexer_session")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE indexers SET session_encrypted='blob' WHERE name='c1'"))
        value = conn.execute(
            text("SELECT session_encrypted FROM indexers WHERE name='c1'")
        ).scalar()
    assert value == "blob"


def test_downgrade_drops_column_and_keeps_rows(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0043_indexer_session")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE indexers SET session_encrypted='blob' WHERE name='c1'"))
    command.downgrade(cfg, "0042_indexer_kind")
    columns = inspect(engine).get_columns("indexers")
    assert "session_encrypted" not in [c["name"] for c in columns]
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT settings_encrypted FROM indexers WHERE name='c1'")
        ).one()
    assert row[0] == "x"


def test_revision_chain():
    module = importlib.import_module("all_togetharr.migrations.versions.0043_indexer_session")
    assert module.revision == "0043_indexer_session"
    assert module.down_revision == "0042_indexer_kind"


def test_model_has_session_encrypted():
    from all_togetharr.indexers.models import Indexer

    col = Indexer.__table__.c.session_encrypted
    assert col.nullable is True
    assert isinstance(col.type, sa.Text)


def test_model_matches_migration(tmp_path, monkeypatch):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import all_togetharr.models  # noqa: F401  (registers every model)
    from all_togetharr.platform.db import Base

    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    with _engine(tmp_path).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert not [d for d in diff if "session_encrypted" in repr(d)]
