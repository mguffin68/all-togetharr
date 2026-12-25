"""Tests for migration 0044_title_series_status: titles.series_status."""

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
INSERT INTO titles (type, tmdb_id, name, status, monitored, tags, watched_by,
  minimum_availability, added_at)
VALUES ('series', 1396, 'Breaking Bad', 'available', 1, '[]', '[]', 'released',
        '2026-01-01 00:00:00')
"""


def test_upgrade_adds_nullable_string_column(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0044_title_series_status")
    engine = _engine(tmp_path)
    columns = inspect(engine).get_columns("titles")
    col = next(c for c in columns if c["name"] == "series_status")
    assert col["nullable"] is True
    assert isinstance(col["type"], sa.String)
    assert col["type"].length == 20


def test_existing_rows_keep_null(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0043_indexer_session")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
    command.upgrade(cfg, "0044_title_series_status")
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT series_status, name FROM titles WHERE tmdb_id=1396")
        ).one()
    assert row == (None, "Breaking Bad")


def test_column_stores_a_value(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0044_title_series_status")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE titles SET series_status='ended' WHERE tmdb_id=1396"))
        value = conn.execute(
            text("SELECT series_status FROM titles WHERE tmdb_id=1396")
        ).scalar()
    assert value == "ended"


def test_downgrade_drops_column_and_keeps_rows(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0044_title_series_status")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE titles SET series_status='ended' WHERE tmdb_id=1396"))
    command.downgrade(cfg, "0043_indexer_session")
    columns = inspect(engine).get_columns("titles")
    assert "series_status" not in [c["name"] for c in columns]
    with engine.begin() as conn:
        name = conn.execute(text("SELECT name FROM titles WHERE tmdb_id=1396")).scalar()
    assert name == "Breaking Bad"


def test_revision_chain():
    module = importlib.import_module("all_togetharr.migrations.versions.0044_title_series_status")
    assert module.revision == "0044_title_series_status"
    assert module.down_revision == "0043_indexer_session"


def test_model_has_series_status():
    from all_togetharr.catalog.models import Title

    col = Title.__table__.c.series_status
    assert col.nullable is True
    assert isinstance(col.type, sa.String)
    assert col.type.length == 20


def test_model_matches_migration(tmp_path, monkeypatch):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import all_togetharr.models  # noqa: F401  (registers every model)
    from all_togetharr.platform.db import Base

    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    with _engine(tmp_path).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert not [d for d in diff if "series_status" in repr(d)]