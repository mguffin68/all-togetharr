"""Tests for migration 0045_import_lists: import_lists and import_list_items."""

import pytest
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


_IMPORT_LIST_COLUMNS = {
    "id": False,
    "name": False,
    "kind": False,
    "enabled": False,
    "source": False,
    "quality_profile_id": True,
    "movie_root_folder_id": True,
    "series_root_folder_id": True,
    "monitor": False,
    "minimum_availability": False,
    "search_on_add": False,
    "sync_interval_hours": False,
    "last_synced_at": True,
    "last_error": True,
    "last_added": False,
    "created_at": False,
}

_INSERT_MINIMAL = """
INSERT INTO import_lists (name, kind, source, created_at)
VALUES ('Favorites', 'jellyfin_favorites', 'jellyfin', '2026-01-01 00:00:00')
"""


def test_upgrade_creates_both_tables(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    tables = inspect(engine).get_table_names()
    assert "import_lists" in tables
    assert "import_list_items" in tables


def test_import_lists_columns_and_nullability(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    columns = {c["name"]: c for c in inspect(engine).get_columns("import_lists")}
    assert set(columns) == set(_IMPORT_LIST_COLUMNS)
    for name, nullable in _IMPORT_LIST_COLUMNS.items():
        assert columns[name]["nullable"] is nullable, name
    assert isinstance(columns["name"]["type"], sa.String)
    assert columns["name"]["type"].length == 100
    assert isinstance(columns["source"]["type"], sa.String)
    assert columns["source"]["type"].length == 200
    assert isinstance(columns["last_error"]["type"], sa.String)
    assert columns["last_error"]["type"].length == 50


def test_import_lists_constraints(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    uniques = inspect(engine).get_unique_constraints("import_lists")
    assert any(u["column_names"] == ["name"] for u in uniques)
    checks = inspect(engine).get_check_constraints("import_lists")
    # SQLite prefixes constraint names with the table name.
    by_sql = {c["sqltext"]: c["name"] for c in checks}
    kind_name = next(
        n for sql, n in by_sql.items() if "jellyfin_favorites" in sql
    )
    interval_name = next(
        n for sql, n in by_sql.items() if "BETWEEN 1 AND 168" in sql
    )
    assert kind_name.endswith("ck_import_lists_kind")
    assert interval_name.endswith("ck_import_lists_interval")


def test_import_list_items_fk_and_index(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    fks = inspect(engine).get_foreign_keys("import_list_items")
    assert len(fks) == 1
    assert fks[0]["referred_table"] == "import_lists"
    assert fks[0]["referred_columns"] == ["id"]
    assert fks[0]["constrained_columns"] == ["list_id"]
    indexes = inspect(engine).get_indexes("import_list_items")
    assert any(i["name"] == "ix_import_list_items_list_id" for i in indexes)
    item_uniques = inspect(engine).get_unique_constraints("import_list_items")
    assert any(
        u["column_names"] == ["list_id", "tmdb_id", "type"] for u in item_uniques
    )


def test_server_defaults(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(_INSERT_MINIMAL))
        row = conn.execute(
            text(
                "SELECT enabled, monitor, minimum_availability, search_on_add,"
                " sync_interval_hours, last_added FROM import_lists"
            )
        ).one()
    assert row == (1, "all", "released", 0, 12, 0)


def test_kind_check_rejects_trakt(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    engine = _engine(tmp_path)
    with pytest.raises(sa.exc.IntegrityError):
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO import_lists (name, kind, source, created_at)"
                    " VALUES ('Trending', 'trakt', 'trakt', '2026-01-01 00:00:00')"
                )
            )


def test_downgrade_drops_both_tables_and_upgrade_again_works(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0045_import_lists")
    command.downgrade(cfg, "0044_title_series_status")
    engine = _engine(tmp_path)
    tables = inspect(engine).get_table_names()
    assert "import_lists" not in tables
    assert "import_list_items" not in tables
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    tables = inspect(engine).get_table_names()
    assert "import_lists" in tables
    assert "import_list_items" in tables