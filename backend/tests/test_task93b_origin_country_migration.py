"""Tests for migration 0048_title_origin_country: titles.origin_country."""

import importlib

import sqlalchemy as sa
from alembic import command
from sqlalchemy import create_engine, inspect, text

from all_togetharr.platform.migrations import alembic_config

PREVIOUS = "0047_downloads_seeding_snapshot"
TARGET = "0048_title_origin_country"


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
    command.upgrade(cfg, TARGET)
    engine = _engine(tmp_path)
    columns = inspect(engine).get_columns("titles")
    col = next(c for c in columns if c["name"] == "origin_country")
    assert col["nullable"] is True
    assert isinstance(col["type"], sa.String)
    assert col["type"].length == 2


def test_existing_rows_keep_null(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, PREVIOUS)
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
    command.upgrade(cfg, TARGET)
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT origin_country, name FROM titles WHERE tmdb_id=1396")
        ).one()
    assert row == (None, "Breaking Bad")


def test_column_stores_a_value(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, TARGET)
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE titles SET origin_country='US' WHERE tmdb_id=1396"))
        value = conn.execute(
            text("SELECT origin_country FROM titles WHERE tmdb_id=1396")
        ).scalar()
    assert value == "US"


def test_downgrade_drops_column_and_keeps_rows(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, TARGET)
    with engine.begin() as conn:
        conn.execute(text(_INSERT_ROW))
        conn.execute(text("UPDATE titles SET origin_country='US' WHERE tmdb_id=1396"))
    command.downgrade(cfg, PREVIOUS)
    columns = inspect(engine).get_columns("titles")
    assert "origin_country" not in [c["name"] for c in columns]
    with engine.begin() as conn:
        name = conn.execute(text("SELECT name FROM titles WHERE tmdb_id=1396")).scalar()
    assert name == "Breaking Bad"


def test_revision_chain():
    module = importlib.import_module(
        "all_togetharr.migrations.versions.0048_title_origin_country"
    )
    assert module.revision == TARGET
    assert module.down_revision == PREVIOUS


def test_model_has_origin_country():
    from all_togetharr.catalog.models import Title

    col = Title.__table__.c.origin_country
    assert col.nullable is True
    assert isinstance(col.type, sa.String)
    assert col.type.length == 2


def test_model_matches_migration(tmp_path, monkeypatch):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import all_togetharr.models  # noqa: F401  (registers every model)
    from all_togetharr.platform.db import Base

    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    with _engine(tmp_path).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert not [d for d in diff if "origin_country" in repr(d)]
