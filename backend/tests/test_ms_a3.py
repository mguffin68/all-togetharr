"""Stage 3 A3: media_servers gains a Silo row and a single active row."""

import pytest
from alembic import command
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from all_togetharr.platform.migrations import alembic_config

OLD_REVISION = "0050_title_jellyfin_item_id"
NEW_REVISION = "0052_users_silo"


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


def current_revision(engine):
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def column_names(engine, table):
    return [column["name"] for column in inspect(engine).get_columns(table)]


def insert_media_server_0050(engine, row_id=1, kind="jellyfin", enabled=1, **overrides):
    values = {
        "kind": kind,
        "base_url": "http://jellyfin.local",
        "api_key_encrypted": "enc-key",
        "enabled": enabled,
        "last_success_at": "2026-01-02 03:04:05",
        "last_error_kind": "timeout",
        "consecutive_failures": 3,
        "created_at": "2026-01-01 00:00:00",
        "updated_at": "2026-01-03 00:00:00",
        "path_mappings": '[{"source": "/data", "target": "/jellyfin"}]',
        "public_url": "https://public.example",
    }
    values.update(overrides)
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO media_servers (id, kind, base_url, api_key_encrypted, "
                "enabled, last_success_at, last_error_kind, consecutive_failures, "
                "created_at, updated_at, path_mappings, public_url) "
                "VALUES (:id, :kind, :base_url, :api_key_encrypted, :enabled, "
                ":last_success_at, :last_error_kind, :consecutive_failures, "
                ":created_at, :updated_at, :path_mappings, :public_url)"
            ),
            {"id": row_id, **values},
        )


def insert_media_server_0051(
    engine, row_id=1, kind="jellyfin", enabled=1, is_active=1, native_url=None
):
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO media_servers (id, kind, base_url, api_key_encrypted, "
                "enabled, last_success_at, last_error_kind, consecutive_failures, "
                "created_at, updated_at, path_mappings, public_url, is_active, "
                "native_url) VALUES (:id, :kind, :base_url, :api_key_encrypted, "
                ":enabled, :last_success_at, :last_error_kind, "
                ":consecutive_failures, :created_at, :updated_at, :path_mappings, "
                ":public_url, :is_active, :native_url)"
            ),
            {
                "id": row_id,
                "kind": kind,
                "base_url": f"http://{kind}.local",
                "api_key_encrypted": f"enc-{kind}",
                "enabled": enabled,
                "last_success_at": "2026-01-02 03:04:05",
                "last_error_kind": "timeout",
                "consecutive_failures": 3,
                "created_at": "2026-01-01 00:00:00",
                "updated_at": "2026-01-03 00:00:00",
                "path_mappings": "[]",
                "public_url": None,
                "is_active": is_active,
                "native_url": native_url,
            },
        )


def fetch_media_server(engine, row_id=1):
    with engine.connect() as connection:
        return (
            connection.execute(text("SELECT * FROM media_servers WHERE id = :id"), {"id": row_id})
            .mappings()
            .one()
        )


def insert_title_with_jellyfin_item_id(engine):
    with engine.begin() as connection:
        connection.execute(
            text("INSERT INTO seasons (id, title_id, season_number, monitored) VALUES (1, 1, 1, 1)")
        )
        connection.execute(
            text(
                "INSERT INTO titles (id, type, tmdb_id, name, status, monitored, "
                "tags, added_at, watched_by, jellyfin_item_id) VALUES "
                "(1, 'movie', 1, 'Title', 'requested', 1, '[]', "
                "'2026-01-01 00:00:00', '[\"user-1\"]', 'jellyfin-item-1')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO media_files (id, title_id, path, size, "
                "custom_format_score, jellyfin_item_id) VALUES "
                "(1, 1, '/data/movie.mkv', 12345, 0, 'jellyfin-file-1')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO episodes (id, title_id, season_number, episode_number, "
                "monitored, file_id, watched_by) VALUES "
                "(1, 1, 1, 1, 1, 1, '[\"user-1\"]')"
            )
        )


@pytest.mark.parametrize("enabled", [0, 1])
def test_upgrade_existing_row_keeps_values_and_becomes_active(tmp_path, monkeypatch, enabled):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, OLD_REVISION)
    engine = _engine(tmp_path)
    insert_media_server_0050(engine, enabled=enabled)

    command.upgrade(cfg, "head")

    assert current_revision(engine) == NEW_REVISION
    row = fetch_media_server(engine)
    assert row["kind"] == "jellyfin"
    assert row["base_url"] == "http://jellyfin.local"
    assert row["api_key_encrypted"] == "enc-key"
    assert row["enabled"] == enabled
    assert row["last_success_at"] == "2026-01-02 03:04:05"
    assert row["last_error_kind"] == "timeout"
    assert row["consecutive_failures"] == 3
    assert row["created_at"] == "2026-01-01 00:00:00"
    assert row["updated_at"] == "2026-01-03 00:00:00"
    assert row["path_mappings"] == '[{"source": "/data", "target": "/jellyfin"}]'
    assert row["public_url"] == "https://public.example"
    assert row["is_active"] == 1
    assert row["native_url"] is None


def test_upgrade_empty_table(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, OLD_REVISION)
    engine = _engine(tmp_path)

    command.upgrade(cfg, "head")

    assert current_revision(engine) == NEW_REVISION
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM media_servers")).scalar_one() == 0
    assert "is_active" in column_names(engine, "media_servers")
    assert "native_url" in column_names(engine, "media_servers")


def test_upgrade_two_rows_fails_and_leaves_0050(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, OLD_REVISION)
    engine = _engine(tmp_path)
    insert_media_server_0050(engine, row_id=1)
    insert_media_server_0050(engine, row_id=2, base_url="http://second.local")

    with pytest.raises(RuntimeError, match="more than one row"):
        command.upgrade(cfg, "head")

    assert current_revision(engine) == OLD_REVISION
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM media_servers")).scalar_one() == 2
    assert fetch_media_server(engine, 1)["base_url"] == "http://jellyfin.local"
    assert fetch_media_server(engine, 2)["base_url"] == "http://second.local"
    assert "is_active" not in column_names(engine, "media_servers")


def test_silo_row_can_be_added_inactive(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=1)
    insert_media_server_0051(
        engine, row_id=2, kind="silo", is_active=0, native_url="http://silo.local"
    )

    assert fetch_media_server(engine, 1)["is_active"] == 1
    silo = fetch_media_server(engine, 2)
    assert silo["kind"] == "silo"
    assert silo["is_active"] == 0
    assert silo["native_url"] == "http://silo.local"


def test_second_active_row_refused(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=1)

    with pytest.raises(IntegrityError):
        insert_media_server_0051(engine, row_id=2, kind="silo", is_active=1)


def test_second_row_of_same_kind_refused(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=0)

    with pytest.raises(IntegrityError):
        insert_media_server_0051(engine, row_id=2, kind="jellyfin", is_active=0)


def test_unknown_kind_refused(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)

    with pytest.raises(IntegrityError):
        insert_media_server_0051(engine, row_id=1, kind="plex", is_active=0)


def test_downgrade_with_silo_active_clears_ids_and_removes_silo(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=0)
    insert_media_server_0051(engine, row_id=2, kind="silo", is_active=1)
    insert_title_with_jellyfin_item_id(engine)

    command.downgrade(cfg, OLD_REVISION)

    assert current_revision(engine) == OLD_REVISION
    with engine.connect() as connection:
        title = connection.execute(text("SELECT * FROM titles WHERE id = 1")).mappings().one()
        media_file = (
            connection.execute(text("SELECT * FROM media_files WHERE id = 1")).mappings().one()
        )
        episode = connection.execute(text("SELECT * FROM episodes WHERE id = 1")).mappings().one()
        rows = connection.execute(text("SELECT * FROM media_servers")).mappings().all()
    assert title["jellyfin_item_id"] is None
    assert title["watched_by"] == "[]"
    assert media_file["jellyfin_item_id"] is None
    assert episode["watched_by"] == "[]"
    assert [row["kind"] for row in rows] == ["jellyfin"]
    assert rows[0]["base_url"] == "http://jellyfin.local"
    assert "is_active" not in column_names(engine, "media_servers")
    assert "native_url" not in column_names(engine, "media_servers")


def test_downgrade_with_jellyfin_active_keeps_ids(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=1)
    insert_media_server_0051(engine, row_id=2, kind="silo", is_active=0)
    insert_title_with_jellyfin_item_id(engine)

    command.downgrade(cfg, OLD_REVISION)

    assert current_revision(engine) == OLD_REVISION
    with engine.connect() as connection:
        title = connection.execute(text("SELECT * FROM titles WHERE id = 1")).mappings().one()
        media_file = (
            connection.execute(text("SELECT * FROM media_files WHERE id = 1")).mappings().one()
        )
        episode = connection.execute(text("SELECT * FROM episodes WHERE id = 1")).mappings().one()
        rows = connection.execute(text("SELECT * FROM media_servers")).mappings().all()
    assert title["jellyfin_item_id"] == "jellyfin-item-1"
    assert title["watched_by"] == '["user-1"]'
    assert media_file["jellyfin_item_id"] == "jellyfin-file-1"
    assert episode["watched_by"] == '["user-1"]'
    assert [row["kind"] for row in rows] == ["jellyfin"]


def test_downgrade_only_jellyfin_then_upgrade_again(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    engine = _engine(tmp_path)
    insert_media_server_0051(engine, row_id=1, kind="jellyfin", is_active=1)

    command.downgrade(cfg, OLD_REVISION)
    assert current_revision(engine) == OLD_REVISION
    with engine.connect() as connection:
        table_sql = connection.execute(
            text("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'media_servers'")
        ).scalar_one()
    assert "CHECK (kind IN ('jellyfin'))" in table_sql
    assert "silo" not in table_sql
    with pytest.raises(IntegrityError):
        insert_media_server_0050(engine, row_id=2, kind="silo")

    command.upgrade(cfg, "head")
    assert current_revision(engine) == NEW_REVISION
    row = fetch_media_server(engine, 1)
    assert row["kind"] == "jellyfin"
    assert row["is_active"] == 1
    assert row["native_url"] is None
