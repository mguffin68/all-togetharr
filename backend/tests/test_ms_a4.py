"""Stage 3 A4: users gains Silo linking (silo_user_id, silo_token_encrypted)."""

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

import all_togetharr.models  # noqa: F401  (registers every model on Base.metadata)
from all_togetharr.platform.db import Base, create_db_engine
from all_togetharr.platform.migrations import (
    alembic_config,
    protected_migration,
    run_migrations,
)

OLD_REVISION = "0051_media_server_silo"
NEW_REVISION = "0052_users_silo"


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    yield db_engine
    db_engine.dispose()


def _migrate(engine, target, func):
    config = alembic_config()
    with protected_migration(engine) as connection:
        config.attributes["connection"] = connection
        func(config, target)


def _upgrade(engine, target):
    _migrate(engine, target, command.upgrade)


def _downgrade(engine, target):
    _migrate(engine, target, command.downgrade)


def current_revision(engine):
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


def column_names(engine, table):
    return [column["name"] for column in inspect(engine).get_columns(table)]


def insert_user(engine, **values):
    columns = ", ".join(values)
    placeholders = ", ".join(f":{key}" for key in values)
    with engine.begin() as connection:
        connection.execute(text(f"INSERT INTO users ({columns}) VALUES ({placeholders})"), values)


def insert_session(engine, session_id, user_id, token_hash):
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO sessions (id, user_id, token_hash, created_at, expires_at) "
                "VALUES (:id, :user_id, :token_hash, '2026-01-01 00:00:00', "
                "'2027-01-01 00:00:00')"
            ),
            {"id": session_id, "user_id": user_id, "token_hash": token_hash},
        )


def insert_title(engine, title_id=1):
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO titles (id, type, tmdb_id, name, status, monitored, "
                "tags, added_at, watched_by) VALUES "
                "(:id, 'movie', 1, 'Title', 'requested', 1, '[]', "
                "'2026-01-01 00:00:00', '[]')"
            ),
            {"id": title_id},
        )


def insert_request(engine, request_id, user_id, title_id=1):
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO requests (id, user_id, title_id, status, created_at) "
                "VALUES (:id, :user_id, :title_id, 'requested', '2026-01-01 00:00:00')"
            ),
            {"id": request_id, "user_id": user_id, "title_id": title_id},
        )


def fetch_all(engine, table):
    with engine.connect() as connection:
        return connection.execute(text(f"SELECT * FROM {table} ORDER BY id")).mappings().all()


def test_upgrade_from_0051_preserves_users_sessions_and_requests(engine):
    _upgrade(engine, OLD_REVISION)
    insert_user(
        engine,
        id=1,
        name="Admin",
        name_key="admin",
        role="admin",
        auth_source="local",
        password_hash="hash-admin",
        created_at="2026-01-01 00:00:00",
        jellyfin_user_id=None,
        ntfy_topic="topic-1",
        jellyfin_token_encrypted=None,
    )
    insert_user(
        engine,
        id=2,
        name="Jelly",
        name_key="jelly",
        role="requester",
        auth_source="jellyfin",
        password_hash=None,
        created_at="2026-01-02 00:00:00",
        jellyfin_user_id="jelly-1",
        ntfy_topic=None,
        jellyfin_token_encrypted="enc-jelly",
    )
    insert_title(engine)
    insert_session(engine, 1, 1, "hash-session-1")
    insert_session(engine, 2, 2, "hash-session-2")
    insert_request(engine, 1, 1)
    insert_request(engine, 2, 2)

    users_before = [dict(row) for row in fetch_all(engine, "users")]
    sessions_before = [dict(row) for row in fetch_all(engine, "sessions")]
    requests_before = [dict(row) for row in fetch_all(engine, "requests")]

    _upgrade(engine, "head")

    assert current_revision(engine) == NEW_REVISION
    users_after = [dict(row) for row in fetch_all(engine, "users")]
    assert len(users_after) == 2
    for before, after in zip(users_before, users_after, strict=True):
        assert after["silo_user_id"] is None
        assert after["silo_token_encrypted"] is None
        for key, value in before.items():
            assert after[key] == value
    assert [dict(row) for row in fetch_all(engine, "sessions")] == sessions_before
    assert [dict(row) for row in fetch_all(engine, "requests")] == requests_before


def test_upgrade_empty_table(engine):
    _upgrade(engine, OLD_REVISION)
    _upgrade(engine, "head")

    assert current_revision(engine) == NEW_REVISION
    assert "silo_user_id" in column_names(engine, "users")
    assert "silo_token_encrypted" in column_names(engine, "users")
    with engine.connect() as connection:
        assert connection.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 0


def test_silo_user_id_is_unique_and_nulls_are_fine(engine):
    _upgrade(engine, "head")
    insert_user(
        engine,
        id=1,
        name="One",
        name_key="one",
        role="viewer",
        auth_source="silo",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        silo_user_id="silo-1",
        silo_token_encrypted="enc-1",
    )
    insert_user(
        engine,
        id=2,
        name="Two",
        name_key="two",
        role="viewer",
        auth_source="local",
        password_hash="hash-2",
        created_at="2026-01-01 00:00:00",
        silo_user_id=None,
    )
    insert_user(
        engine,
        id=3,
        name="Three",
        name_key="three",
        role="viewer",
        auth_source="local",
        password_hash="hash-3",
        created_at="2026-01-01 00:00:00",
        silo_user_id=None,
    )

    with pytest.raises(IntegrityError):
        insert_user(
            engine,
            id=4,
            name="Four",
            name_key="four",
            role="viewer",
            auth_source="silo",
            password_hash=None,
            created_at="2026-01-01 00:00:00",
            silo_user_id="silo-1",
        )


def test_same_value_may_be_jellyfin_for_one_and_silo_for_another(engine):
    _upgrade(engine, "head")
    insert_user(
        engine,
        id=1,
        name="Jelly",
        name_key="jelly",
        role="viewer",
        auth_source="jellyfin",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        jellyfin_user_id="shared",
    )
    insert_user(
        engine,
        id=2,
        name="Silo",
        name_key="silo",
        role="viewer",
        auth_source="silo",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        silo_user_id="shared",
    )

    assert len(fetch_all(engine, "users")) == 2


def test_auth_source_silo_accepted_unknown_refused_local_needs_password(engine):
    _upgrade(engine, "head")
    insert_user(
        engine,
        id=1,
        name="Silo",
        name_key="silo",
        role="viewer",
        auth_source="silo",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        silo_user_id="silo-1",
    )

    with pytest.raises(IntegrityError):
        insert_user(
            engine,
            id=2,
            name="Plex",
            name_key="plex",
            role="viewer",
            auth_source="plex",
            password_hash=None,
            created_at="2026-01-01 00:00:00",
        )

    with pytest.raises(IntegrityError):
        insert_user(
            engine,
            id=3,
            name="NoPassword",
            name_key="nopassword",
            role="viewer",
            auth_source="local",
            password_hash=None,
            created_at="2026-01-01 00:00:00",
        )


def test_downgrade_maps_silo_users_and_keeps_rows_then_upgrade_again(engine):
    _upgrade(engine, "head")
    insert_user(
        engine,
        id=1,
        name="SiloNoPassword",
        name_key="silono",
        role="viewer",
        auth_source="silo",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        silo_user_id="silo-1",
        silo_token_encrypted="enc-1",
    )
    insert_user(
        engine,
        id=2,
        name="SiloWithPassword",
        name_key="silowith",
        role="viewer",
        auth_source="silo",
        password_hash="hash-2",
        created_at="2026-01-01 00:00:00",
        silo_user_id="silo-2",
        silo_token_encrypted="enc-2",
    )
    insert_user(
        engine,
        id=3,
        name="JellyLinkedToSilo",
        name_key="jellylinked",
        role="viewer",
        auth_source="jellyfin",
        password_hash=None,
        created_at="2026-01-01 00:00:00",
        jellyfin_user_id="jelly-1",
        jellyfin_token_encrypted="enc-jelly",
        silo_user_id="silo-3",
        silo_token_encrypted="enc-3",
    )
    insert_title(engine)
    for user_id in (1, 2, 3):
        insert_session(engine, user_id, user_id, f"hash-session-{user_id}")
        insert_request(engine, user_id, user_id)

    _downgrade(engine, OLD_REVISION)

    assert current_revision(engine) == OLD_REVISION
    assert "silo_user_id" not in column_names(engine, "users")
    assert "silo_token_encrypted" not in column_names(engine, "users")
    users = {row["id"]: dict(row) for row in fetch_all(engine, "users")}
    assert len(users) == 3
    assert users[1]["auth_source"] == "jellyfin"
    assert users[1]["password_hash"] is None
    assert users[2]["auth_source"] == "local"
    assert users[2]["password_hash"] == "hash-2"
    assert users[3]["auth_source"] == "jellyfin"
    assert users[3]["jellyfin_user_id"] == "jelly-1"
    assert users[3]["jellyfin_token_encrypted"] == "enc-jelly"
    assert len(fetch_all(engine, "sessions")) == 3
    assert len(fetch_all(engine, "requests")) == 3

    _upgrade(engine, "head")

    assert current_revision(engine) == NEW_REVISION
    assert "silo_user_id" in column_names(engine, "users")
    users = {row["id"]: dict(row) for row in fetch_all(engine, "users")}
    assert len(users) == 3
    assert users[1]["auth_source"] == "jellyfin"
    assert users[2]["auth_source"] == "local"
    assert users[3]["auth_source"] == "jellyfin"
    assert len(fetch_all(engine, "sessions")) == 3
    assert len(fetch_all(engine, "requests")) == 3


def test_models_and_migrations_match(engine):
    run_migrations(engine)

    with engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), Base.metadata) == []
