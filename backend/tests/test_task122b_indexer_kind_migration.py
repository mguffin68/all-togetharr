"""Task 122b: 0042_indexer_kind migration."""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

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


def _torznab_insert(name, base_url="http://t", api_key="k"):
    return (
        "INSERT INTO indexers (name, kind, base_url, api_key_encrypted, categories, "
        "priority, enabled, consecutive_failures, created_at) "
        f"VALUES ('{name}', 'torznab', {base_url!r}, {api_key!r}, '[2000]', 25, 1, 0, "
        "'2026-01-01 00:00:00')"
    )


def _cardigann_insert(name, definition_file="1337x", settings="x", url="https://1337x.to/"):
    return (
        "INSERT INTO indexers (name, kind, definition_file, settings_encrypted, url, categories, "
        "priority, enabled, consecutive_failures, created_at) "
        f"VALUES ('{name}', 'cardigann', {definition_file!r}, {settings!r}, {url!r}, '[2000]', "
        "25, 1, 0, '2026-01-01 00:00:00')"
    )


def test_upgrade_backfills_torznab_defaults(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0041_title_artwork")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO indexers (name, base_url, api_key_encrypted, categories, priority, "
            "enabled, consecutive_failures, created_at) "
            "VALUES ('old', 'http://t', 'k', '[2000]', 25, 1, 0, '2026-01-01 00:00:00')"
        ))

    command.upgrade(cfg, "0042_indexer_kind")

    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT kind, protocol, supports_search, supports_rss, request_delay_seconds "
            "FROM indexers WHERE name = 'old'"
        )).one()
    assert row.kind == "torznab"
    assert row.protocol == "torrent"
    assert row.supports_search == 1
    assert row.supports_rss == 1
    assert row.request_delay_seconds == 0


def test_cardigann_row_inserts_at_0042(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0042_indexer_kind")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(_cardigann_insert("1337x")))

    with engine.connect() as conn:
        row = conn.execute(text("SELECT name FROM indexers WHERE name = '1337x'")).one()
    assert row.name == "1337x"


@pytest.mark.parametrize("sql", [
    # torznab row with base_url NULL
    "INSERT INTO indexers (name, kind, base_url, api_key_encrypted, categories, priority, "
    "enabled, consecutive_failures, created_at) "
    "VALUES ('bad1', 'torznab', NULL, 'k', '[2000]', 25, 1, 0, '2026-01-01 00:00:00')",
    # cardigann row with definition_file NULL
    "INSERT INTO indexers (name, kind, definition_file, settings_encrypted, url, categories, "
    "priority, enabled, consecutive_failures, created_at) "
    "VALUES ('bad2', 'cardigann', NULL, 'x', 'https://1337x.to/', '[2000]', 25, 1, 0, "
    "'2026-01-01 00:00:00')",
    # kind='other'
    "INSERT INTO indexers (name, kind, base_url, api_key_encrypted, categories, priority, "
    "enabled, consecutive_failures, created_at) "
    "VALUES ('bad3', 'other', 'http://t', 'k', '[2000]', 25, 1, 0, '2026-01-01 00:00:00')",
    # privacy='secret'
    "INSERT INTO indexers (name, kind, privacy, base_url, api_key_encrypted, categories, priority, "
    "enabled, consecutive_failures, created_at) "
    "VALUES ('bad4', 'torznab', 'secret', 'http://t', 'k', '[2000]', 25, 1, 0, "
    "'2026-01-01 00:00:00')",
])
def test_invalid_inserts_raise_integrity_error(tmp_path, monkeypatch, sql):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0042_indexer_kind")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        with pytest.raises(IntegrityError):
            conn.execute(text(sql))


def test_duplicate_cardigann_definition_url_raises_integrity_error(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0042_indexer_kind")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(_cardigann_insert("first")))
        with pytest.raises(IntegrityError):
            conn.execute(text(_cardigann_insert("second")))


def test_torznab_rows_with_null_definition_file_do_not_collide(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0042_indexer_kind")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(_torznab_insert("a", "http://a")))
        conn.execute(text(_torznab_insert("b", "http://b")))

    with engine.connect() as conn:
        count = conn.execute(text("SELECT count(*) FROM indexers WHERE kind = 'torznab'")).scalar()
    assert count == 2


def test_downgrade_drops_cardigann_rows_and_kind_column(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0042_indexer_kind")
    engine = _engine(tmp_path)
    with engine.begin() as conn:
        conn.execute(text(_torznab_insert("t")))
        conn.execute(text(_cardigann_insert("c")))

    command.downgrade(cfg, "0041_title_artwork")

    with engine.connect() as conn:
        names = [row[0] for row in conn.execute(text("SELECT name FROM indexers"))]
        columns = {item["name"] for item in inspect(engine).get_columns("indexers")}
    assert names == ["t"]
    assert "kind" not in columns

    command.upgrade(cfg, "head")
