"""Stage 3 A1: migrations run with foreign keys off, then checked."""

import shutil
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import StaticPool

from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import alembic_config, protected_migration, run_migrations


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    yield db_engine
    db_engine.dispose()


def head_revision():
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def current_revision(engine):
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def foreign_keys_value(engine):
    with engine.connect() as connection:
        return connection.execute(text("PRAGMA foreign_keys")).scalar_one()


def count_rows(engine, table):
    with engine.connect() as connection:
        return connection.execute(text(f"select count(*) from {table}")).scalar_one()


def seed_user_title_session_request(engine):
    with engine.begin() as connection:
        connection.execute(
            text(
                "insert into users (id, name, name_key, role, auth_source, "
                "password_hash, created_at) values "
                "(1, 'Alice', 'alice', 'admin', 'local', 'hash', "
                "'2026-01-01 00:00:00')"
            )
        )
        connection.execute(
            text(
                "insert into titles (id, type, tmdb_id, name, status, monitored, "
                "tags, added_at, watched_by) values "
                "(1, 'movie', 1, 'Title', 'requested', 1, '[]', "
                "'2026-01-01 00:00:00', '[]')"
            )
        )
        connection.execute(
            text(
                "insert into sessions (id, user_id, token_hash, created_at, "
                "expires_at) values (1, 1, 'token1', '2026-01-01 00:00:00', "
                "'2027-01-01 00:00:00')"
            )
        )
        connection.execute(
            text(
                "insert into requests (id, user_id, title_id, status, created_at) "
                "values (1, 1, 1, 'requested', '2026-01-01 00:00:00')"
            )
        )


def table_definition(engine, table):
    """Return (inner definition, column names) for a table's CREATE TABLE."""
    with engine.connect() as connection:
        sql = connection.execute(
            text("select sql from sqlite_master where type='table' and name=:name"),
            {"name": table},
        ).scalar_one()
        columns = [row[1] for row in connection.execute(text(f"PRAGMA table_info({table})"))]
    inner = sql[sql.index("(") + 1 : sql.rindex(")")]
    return inner, columns


def copy_migrations(tmp_path):
    source = Path(__file__).resolve().parents[1] / "src" / "all_togetharr" / "migrations"
    dest = tmp_path / "migrations"
    shutil.copytree(
        source / "versions",
        dest / "versions",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    shutil.copy2(source / "env.py", dest / "env.py")
    shutil.copy2(source / "script.py.mako", dest / "script.py.mako")
    return dest


def write_revision(dest, revision_id, down_revision, upgrade_lines):
    body = "\n".join(upgrade_lines)
    (dest / "versions" / f"{revision_id}.py").write_text(
        f'''"""Temporary A1 revision."""

from collections.abc import Sequence

from alembic import op

revision: str = "{revision_id}"
down_revision: str | None = "{down_revision}"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
{body}


def downgrade() -> None:
    pass
'''
    )


def config_for(dest):
    config = Config()
    config.set_main_option("script_location", str(dest))
    return config


def run_with_config(monkeypatch, engine, config):
    monkeypatch.setattr("all_togetharr.platform.migrations.alembic_config", lambda: config)
    run_migrations(engine)


def rebuild_upgrade_lines(engine, table, reverse_order=False):
    inner, columns = table_definition(engine, table)
    cols = ", ".join(columns)
    order = " ORDER BY id DESC" if reverse_order else ""
    # Create-new / copy / drop-old / rename-new: with foreign keys on, the
    # DROP cascades into child tables; with them off it does not.
    return [
        f'    op.execute("CREATE TABLE {table}_new (" + {inner!r} + ")")',
        f'    op.execute("INSERT INTO {table}_new ({cols}) SELECT {cols} FROM {table}{order}")',
        f'    op.execute("DROP TABLE {table}")',
        f'    op.execute("ALTER TABLE {table}_new RENAME TO {table}")',
    ]


def insert_session_with_fk_off(engine, session_id, user_id):
    with engine.connect() as connection:
        cursor = connection.connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=OFF")
            cursor.execute(
                "insert into sessions (id, user_id, token_hash, created_at, "
                "expires_at) values (?, ?, ?, ?, ?)",
                (
                    session_id,
                    user_id,
                    f"token{session_id}",
                    "2026-01-01 00:00:00",
                    "2027-01-01 00:00:00",
                ),
            )
            connection.connection.driver_connection.commit()
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def test_rebuild_users_keeps_sessions_and_requests(engine, tmp_path, monkeypatch):
    run_migrations(engine)
    seed_user_title_session_request(engine)

    dest = copy_migrations(tmp_path)
    write_revision(
        dest,
        "0099_ms_a1_rebuild_users",
        head_revision(),
        rebuild_upgrade_lines(engine, "users"),
    )
    run_with_config(monkeypatch, engine, config_for(dest))

    assert count_rows(engine, "users") == 1
    assert count_rows(engine, "sessions") == 1
    assert count_rows(engine, "requests") == 1


def test_foreign_keys_on_after_success(engine):
    run_migrations(engine)
    assert foreign_keys_value(engine) == 1


def test_plain_engine_foreign_keys_stay_off_after_success(settings):
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url

    Path(make_url(settings.database_url).database).parent.mkdir(parents=True, exist_ok=True)
    plain_engine = create_engine(
        settings.database_url,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    try:
        run_migrations(plain_engine)
        assert foreign_keys_value(plain_engine) == 0
    finally:
        plain_engine.dispose()


def test_foreign_keys_on_after_failed_migration(engine, tmp_path, monkeypatch):
    run_migrations(engine)
    dest = copy_migrations(tmp_path)
    write_revision(
        dest,
        "0099_ms_a1_failing",
        head_revision(),
        ['    op.execute("SELECT * FROM ms_a1_missing_table")'],
    )
    with pytest.raises(OperationalError):
        run_with_config(monkeypatch, engine, config_for(dest))
    assert foreign_keys_value(engine) == 1
    assert current_revision(engine) == head_revision()


def test_new_violation_raises_and_rolls_back(engine, tmp_path, monkeypatch):
    run_migrations(engine)
    dest = copy_migrations(tmp_path)
    write_revision(
        dest,
        "0099_ms_a1_new_violation",
        head_revision(),
        [
            '    op.execute("INSERT INTO sessions (id, user_id, token_hash, '
            "created_at, expires_at) VALUES (99, 999, 'badtoken', "
            "'2026-01-01 00:00:00', '2027-01-01 00:00:00')\")"
        ],
    )
    with pytest.raises(RuntimeError) as excinfo:
        run_with_config(monkeypatch, engine, config_for(dest))
    assert "sessions" in str(excinfo.value)
    assert count_rows(engine, "sessions") == 0
    assert current_revision(engine) == head_revision()
    assert foreign_keys_value(engine) == 1


def test_protected_migration_rolls_back_created_table_on_error(engine):
    def table_exists(name):
        with engine.connect() as connection:
            return (
                connection.execute(
                    text("select count(*) from sqlite_master where type='table' and name=:name"),
                    {"name": name},
                ).scalar_one()
                == 1
            )

    with pytest.raises(ValueError, match="boom"):
        with protected_migration(engine) as connection:
            connection.execute(
                text("CREATE TABLE ms_a1_rollback_probe (id INTEGER PRIMARY KEY)")
            )
            raise ValueError("boom")
    assert not table_exists("ms_a1_rollback_probe")

    with protected_migration(engine) as connection:
        connection.execute(text("CREATE TABLE ms_a1_rollback_probe (id INTEGER PRIMARY KEY)"))
    assert table_exists("ms_a1_rollback_probe")


def test_protected_migration_new_violation_rolls_back_created_tables(engine):
    with pytest.raises(RuntimeError) as excinfo:
        with protected_migration(engine) as connection:
            connection.execute(
                text("CREATE TABLE ms_a1_fk_parent (id INTEGER PRIMARY KEY)")
            )
            connection.execute(
                text(
                    "CREATE TABLE ms_a1_fk_child (id INTEGER PRIMARY KEY, "
                    "parent_id INTEGER REFERENCES ms_a1_fk_parent(id))"
                )
            )
            connection.execute(
                text("INSERT INTO ms_a1_fk_child (id, parent_id) VALUES (1, 999)")
            )
    assert "ms_a1_fk_child" in str(excinfo.value)
    with engine.connect() as connection:
        names = {
            row[0]
            for row in connection.execute(
                text("select name from sqlite_master where type='table'")
            ).fetchall()
        }
    assert "ms_a1_fk_parent" not in names
    assert "ms_a1_fk_child" not in names


def test_old_violation_does_not_block(engine, tmp_path, monkeypatch):
    run_migrations(engine)
    seed_user_title_session_request(engine)
    # Pre-existing violation: a session pointing at a user that does not exist.
    insert_session_with_fk_off(engine, 2, 999)
    with engine.connect() as connection:
        rows = connection.execute(text("PRAGMA foreign_key_check")).fetchall()
    assert any(row[0] == "sessions" for row in rows)

    dest = copy_migrations(tmp_path)
    # Rebuild sessions in reverse order so the bad row gets a new rowid.
    write_revision(
        dest,
        "0099_ms_a1_rebuild_sessions",
        head_revision(),
        rebuild_upgrade_lines(engine, "sessions", reverse_order=True),
    )
    run_with_config(monkeypatch, engine, config_for(dest))

    assert current_revision(engine) == "0099_ms_a1_rebuild_sessions"
    assert count_rows(engine, "sessions") == 2
    assert foreign_keys_value(engine) == 1


def test_second_violation_of_same_kind_raises_and_rolls_back(engine, tmp_path, monkeypatch):
    run_migrations(engine)
    seed_user_title_session_request(engine)
    # One pre-existing violation of this kind: a session for a missing user.
    insert_session_with_fk_off(engine, 2, 999)

    dest = copy_migrations(tmp_path)
    # The migration adds a second violation of the same kind (sessions -> users).
    write_revision(
        dest,
        "0099_ms_a1_second_violation",
        head_revision(),
        [
            '    op.execute("INSERT INTO sessions (id, user_id, token_hash, '
            "created_at, expires_at) VALUES (3, 998, 'badtoken2', "
            "'2026-01-01 00:00:00', '2027-01-01 00:00:00')\")"
        ],
    )
    with pytest.raises(RuntimeError) as excinfo:
        run_with_config(monkeypatch, engine, config_for(dest))
    assert "sessions" in str(excinfo.value)
    # Rolled back: only the seeded good session and the old bad one remain.
    assert count_rows(engine, "sessions") == 2
    assert current_revision(engine) == head_revision()
    assert foreign_keys_value(engine) == 1
