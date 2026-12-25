"""Stage 3 B7: media server activation service."""

import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server import service
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.service import (
    LockedOutAccountsChangedError,
    MediaServerNotSavedError,
    NoAdminLeftError,
    accounts_locked_out,
    activate,
    get_media_server,
    get_media_server_config,
    list_media_servers,
)
from all_togetharr.platform.auth.models import AuthSession, AuthSource, Role, User
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.migrations import run_migrations

DIRECTIONS = [("jellyfin", "silo"), ("silo", "jellyfin")]


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine)


def _add_server(session, kind, *, active, base_url=None):
    server = MediaServer(
        kind=kind,
        base_url=base_url or f"http://{kind}.local",
        api_key_encrypted=f"enc-key-{kind}",
        enabled=True,
        path_mappings=[],
        public_url=None,
        is_active=active,
        native_url="http://silo.local:8090" if kind == "silo" else None,
    )
    session.add(server)
    session.flush()
    return server


def _add_user(
    session,
    name,
    *,
    role=Role.REQUESTER,
    auth_source=AuthSource.LOCAL,
    password_hash=None,
    jellyfin_user_id=None,
    silo_user_id=None,
    jellyfin_token=None,
    silo_token=None,
):
    user = User(
        name=name,
        name_key=name.strip().casefold(),
        role=role,
        auth_source=auth_source,
        password_hash=password_hash,
        jellyfin_user_id=jellyfin_user_id,
        jellyfin_token_encrypted=jellyfin_token,
        silo_user_id=silo_user_id,
        silo_token_encrypted=silo_token,
        ntfy_topic=None,
    )
    session.add(user)
    session.flush()
    return user


def _add_session(session, user, token_hash):
    now = datetime.now(UTC)
    row = AuthSession(
        user_id=user.id,
        token_hash=token_hash,
        created_at=now,
        expires_at=now + timedelta(days=30),
    )
    session.add(row)
    session.flush()
    return row


def _seed_content(session_factory):
    with session_factory() as session:
        movie = Title(
            type=TitleType.MOVIE,
            tmdb_id=901,
            name="Movie",
            status=TitleStatus.AVAILABLE,
            monitored=True,
            tags=[],
            watched_by=["Alice"],
            jellyfin_item_id="movie-item",
        )
        session.add(movie)
        session.flush()
        session.add(
            MediaFile(
                title_id=movie.id,
                path="/movies/movie.mkv",
                size=100,
                custom_format_score=0,
                jellyfin_item_id="movie-file",
            )
        )

        series = Title(
            type=TitleType.SERIES,
            tmdb_id=902,
            name="Series",
            status=TitleStatus.AVAILABLE,
            monitored=True,
            tags=[],
            watched_by=["Bob"],
            jellyfin_item_id="series-item",
        )
        session.add(series)
        session.flush()
        episode_file = MediaFile(
            title_id=series.id,
            path="/tv/episode.mkv",
            size=200,
            custom_format_score=0,
            jellyfin_item_id="episode-file",
        )
        session.add(episode_file)
        session.flush()
        session.add(Season(title_id=series.id, season_number=1, monitored=True))
        session.flush()
        session.add(
            Episode(
                title_id=series.id,
                season_number=1,
                episode_number=1,
                name="Episode",
                monitored=True,
                file_id=episode_file.id,
                watched_by=["Bob"],
            )
        )
        session.commit()


def _seed_users(session_factory):
    with session_factory() as session:
        admin = _add_user(
            session,
            "Admin",
            role=Role.ADMIN,
            password_hash="hash-admin",
        )
        jelly = _add_user(
            session,
            "Jelly User",
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id="jf-user-1",
            jellyfin_token="enc-jf-1",
        )
        _add_user(
            session,
            "Silo User",
            auth_source=AuthSource.SILO,
            silo_user_id="silo-user-1",
            silo_token="enc-silo-1",
        )
        both = _add_user(
            session,
            "Both User",
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id="jf-both",
            jellyfin_token="enc-jf-both",
            silo_user_id="silo-both",
            silo_token="enc-silo-both",
        )
        _add_session(session, admin, "token-admin")
        _add_session(session, jelly, "token-jelly")
        _add_session(session, both, "token-both")
        session.commit()


def _snapshot(session_factory):
    with session_factory() as session:
        return {
            "servers": [
                (
                    row.id,
                    row.kind,
                    row.is_active,
                    row.base_url,
                    row.api_key_encrypted,
                    row.enabled,
                    row.path_mappings,
                    row.public_url,
                    row.native_url,
                    row.updated_at,
                )
                for row in session.scalars(select(MediaServer).order_by(MediaServer.id))
            ],
            "titles": [
                (row.id, row.jellyfin_item_id, list(row.watched_by or []))
                for row in session.scalars(select(Title).order_by(Title.id))
            ],
            "episodes": [
                (row.id, list(row.watched_by or []))
                for row in session.scalars(select(Episode).order_by(Episode.id))
            ],
            "files": [
                (row.id, row.jellyfin_item_id)
                for row in session.scalars(select(MediaFile).order_by(MediaFile.id))
            ],
            "jobs": [
                (
                    row.id,
                    row.name,
                    row.payload,
                    row.status.value,
                    row.attempts,
                    row.max_attempts,
                    row.run_at,
                    row.created_at,
                    row.started_at,
                    row.finished_at,
                    row.last_error,
                )
                for row in session.scalars(select(Job).order_by(Job.id))
            ],
            "users": [
                (
                    row.id,
                    row.name,
                    row.name_key,
                    row.role.value,
                    row.auth_source.value,
                    row.password_hash,
                    row.jellyfin_user_id,
                    row.jellyfin_token_encrypted,
                    row.silo_user_id,
                    row.silo_token_encrypted,
                    row.ntfy_topic,
                    row.created_at,
                )
                for row in session.scalars(select(User).order_by(User.id))
            ],
            "sessions": [
                (row.id, row.user_id, row.token_hash, row.created_at, row.expires_at)
                for row in session.scalars(select(AuthSession).order_by(AuthSession.id))
            ],
        }


@pytest.mark.parametrize("active_kind,inactive_kind", DIRECTIONS)
def test_active_row_wins_over_lower_inactive_id(session_factory, active_kind, inactive_kind):
    with session_factory() as session:
        assert get_media_server_config(session) is None
        assert get_media_server(session, "jellyfin") is None
        assert get_media_server(session, "silo") is None
        assert list_media_servers(session) == []

        inactive = _add_server(session, inactive_kind, active=False)
        active = _add_server(session, active_kind, active=True)
        session.commit()
        assert inactive.id < active.id

        config = get_media_server_config(session)
        assert config is not None
        assert config.id == active.id
        assert config.kind == active_kind

        assert get_media_server(session, active_kind).id == active.id
        assert get_media_server(session, inactive_kind).id == inactive.id
        assert get_media_server(session, "other") is None
        assert [row.id for row in list_media_servers(session)] == [
            inactive.id,
            active.id,
        ]
        assert [row.id for row in list_media_servers(session)] == [
            inactive.id,
            active.id,
        ]


def test_accounts_locked_out_uses_only_password_and_kind_link(session_factory):
    with session_factory() as session:
        _add_user(
            session,
            "Zed Admin",
            role=Role.ADMIN,
            password_hash="hash-admin",
        )
        _add_user(session, "Local Person", password_hash="hash-local")
        _add_user(
            session,
            "Jelly Only",
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id="shared-id",
        )
        _add_user(
            session,
            "Silo Only",
            auth_source=AuthSource.SILO,
            silo_user_id="shared-id",
        )
        _add_user(
            session,
            "Both Links",
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id="both-jf",
            silo_user_id="both-silo",
        )
        _add_user(session, "Neither Linked", auth_source=AuthSource.OIDC)
        _add_user(
            session,
            "Oidc Linked",
            auth_source=AuthSource.OIDC,
            jellyfin_user_id="oidc-jf",
        )
        session.commit()

        jellyfin_locked = [user.name for user in accounts_locked_out(session, "jellyfin")]
        silo_locked = [user.name for user in accounts_locked_out(session, "silo")]

    assert jellyfin_locked == ["Neither Linked", "Silo Only"]
    assert silo_locked == ["Jelly Only", "Neither Linked", "Oidc Linked"]


@pytest.mark.parametrize("old_kind,new_kind", DIRECTIONS)
def test_activate_refuses_when_target_server_not_saved(session_factory, old_kind, new_kind):
    with session_factory() as session:
        _add_server(session, old_kind, active=True)
        _add_user(session, "Admin", role=Role.ADMIN, password_hash="hash-admin")
        session.commit()
    _seed_content(session_factory)
    before = _snapshot(session_factory)

    with session_factory() as session:
        with pytest.raises(MediaServerNotSavedError):
            activate(session, new_kind, [])
        session.rollback()

    assert _snapshot(session_factory) == before


@pytest.mark.parametrize("old_kind,new_kind", DIRECTIONS)
def test_activate_refuses_when_no_admin_can_sign_in(session_factory, old_kind, new_kind):
    old_id = "admin-jf" if old_kind == "jellyfin" else "admin-silo"
    new_id = "person-jf" if new_kind == "jellyfin" else "person-silo"
    with session_factory() as session:
        _add_server(session, old_kind, active=True)
        _add_server(session, new_kind, active=False)
        if old_kind == "jellyfin":
            _add_user(
                session,
                "Only Admin",
                role=Role.ADMIN,
                auth_source=AuthSource.JELLYFIN,
                jellyfin_user_id=old_id,
            )
        else:
            _add_user(
                session,
                "Only Admin",
                role=Role.ADMIN,
                auth_source=AuthSource.SILO,
                silo_user_id=old_id,
            )
        if new_kind == "jellyfin":
            _add_user(
                session,
                "New Person",
                auth_source=AuthSource.JELLYFIN,
                jellyfin_user_id=new_id,
            )
        else:
            _add_user(
                session,
                "New Person",
                auth_source=AuthSource.SILO,
                silo_user_id=new_id,
            )
        session.commit()
    _seed_content(session_factory)
    with session_factory() as session:
        confirmed = [user.id for user in accounts_locked_out(session, new_kind)]
    before = _snapshot(session_factory)

    with session_factory() as session:
        with pytest.raises(NoAdminLeftError):
            activate(session, new_kind, confirmed)
        session.rollback()

    assert _snapshot(session_factory) == before


@pytest.mark.parametrize("old_kind,new_kind", DIRECTIONS)
def test_activate_refuses_outdated_locked_out_list_with_current_ids(
    session_factory, old_kind, new_kind
):
    with session_factory() as session:
        _add_server(session, old_kind, active=True)
        _add_server(session, new_kind, active=False)
        _add_user(session, "Admin", role=Role.ADMIN, password_hash="hash-admin")
        if old_kind == "jellyfin":
            _add_user(
                session,
                "Aaa Old Link",
                auth_source=AuthSource.JELLYFIN,
                jellyfin_user_id="old-link-id",
            )
        else:
            _add_user(
                session,
                "Aaa Old Link",
                auth_source=AuthSource.SILO,
                silo_user_id="old-link-id",
            )
        session.commit()
        old_confirmed = [user.id for user in accounts_locked_out(session, new_kind)]

        _add_user(session, "Bbb Later Locked", auth_source=AuthSource.OIDC)
        session.commit()
        current = accounts_locked_out(session, new_kind)
        expected_ids = [user.id for user in current]
        assert expected_ids != old_confirmed
    _seed_content(session_factory)
    before = _snapshot(session_factory)

    with session_factory() as session:
        with pytest.raises(LockedOutAccountsChangedError) as excinfo:
            activate(session, new_kind, old_confirmed)
        session.rollback()

    assert excinfo.value.locked_out_ids == [user.id for user in current]
    assert excinfo.value.locked_out_ids == expected_ids
    assert _snapshot(session_factory) == before


@pytest.mark.parametrize("old_kind,new_kind", DIRECTIONS)
def test_activate_switches_clears_ids_and_marks_and_queues_one_sync(
    session_factory, old_kind, new_kind
):
    with session_factory() as session:
        _add_server(session, old_kind, active=True)
        _add_server(session, new_kind, active=False)
        session.commit()
    _seed_users(session_factory)
    _seed_content(session_factory)
    before = _snapshot(session_factory)

    with session_factory() as session:
        confirmed = [user.id for user in accounts_locked_out(session, new_kind)]
        started = datetime.now(UTC)
        result = activate(session, new_kind, confirmed)
        session.commit()
        finished = datetime.now(UTC)
        assert result.kind == new_kind

    after = _snapshot(session_factory)

    assert [row[1:3] for row in after["servers"]] == [
        (old_kind, False),
        (new_kind, True),
    ]
    assert after["titles"] == [(row[0], None, []) for row in before["titles"]]
    assert after["episodes"] == [(row[0], []) for row in before["episodes"]]
    assert after["files"] == [(row[0], None) for row in before["files"]]
    assert after["users"] == before["users"]
    assert after["sessions"] == before["sessions"]
    assert before["jobs"] == []
    assert len(after["jobs"]) == 1
    job = after["jobs"][0]
    assert job[1] == "jellyfin_sync"
    assert job[2] == {}
    assert job[3] == JobStatus.PENDING.value
    assert job[5] == 1
    assert started <= job[6] <= finished

    with session_factory() as session:
        config = get_media_server_config(session)
        assert config.kind == new_kind
        assert sum(1 for _ in session.scalars(select(Job))) == 1


@pytest.mark.parametrize("active_kind", ["jellyfin", "silo"])
def test_activate_active_server_does_nothing(session_factory, active_kind):
    other_kind = "silo" if active_kind == "jellyfin" else "jellyfin"
    with session_factory() as session:
        _add_server(session, other_kind, active=False)
        _add_server(session, active_kind, active=True)
        session.commit()
    _seed_users(session_factory)
    _seed_content(session_factory)
    before = _snapshot(session_factory)

    with session_factory() as session:
        confirmed = [user.id for user in accounts_locked_out(session, active_kind)]
        result = activate(session, active_kind, confirmed)
        session.commit()
        assert result.kind == active_kind

    assert _snapshot(session_factory) == before


@pytest.mark.parametrize("old_kind,new_kind", DIRECTIONS)
def test_activate_error_part_way_rolls_back(session_factory, monkeypatch, old_kind, new_kind):
    with session_factory() as session:
        _add_server(session, old_kind, active=True)
        _add_server(session, new_kind, active=False)
        session.commit()
    _seed_users(session_factory)
    _seed_content(session_factory)
    with session_factory() as session:
        confirmed = [user.id for user in accounts_locked_out(session, new_kind)]
    before = _snapshot(session_factory)

    def boom(*args, **kwargs):
        raise RuntimeError("enqueue failed part way")

    monkeypatch.setattr(service, "enqueue", boom)
    with session_factory() as session:
        with pytest.raises(RuntimeError, match="enqueue failed part way"):
            activate(session, new_kind, confirmed)
        session.commit()

    assert _snapshot(session_factory) == before


def test_activate_takes_write_lock_before_checks(session_factory, engine):
    with session_factory() as session:
        _add_server(session, "jellyfin", active=True)
        _add_server(session, "silo", active=False)
        _add_user(session, "Admin", role=Role.ADMIN, password_hash="hash-admin")
        session.commit()

    locked = threading.Event()
    release = threading.Event()
    db_path = engine.url.database

    def writer():
        connection = sqlite3.connect(db_path, timeout=0, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO users (name, name_key, role, auth_source, "
                "password_hash, created_at, jellyfin_user_id, ntfy_topic, "
                "jellyfin_token_encrypted, silo_user_id, silo_token_encrypted) "
                "VALUES ('Late Locked', 'late locked', 'requester', 'oidc', "
                "NULL, '2026-01-01 00:00:00', NULL, NULL, NULL, NULL, NULL)"
            )
            locked.set()
            release.wait(timeout=10)
            connection.execute("COMMIT")
        finally:
            connection.close()

    writer_thread = threading.Thread(target=writer)
    writer_thread.start()
    assert locked.wait(timeout=5)

    outcome = {}

    def activator():
        try:
            with session_factory() as session:
                activate(session, "silo", [])
                session.commit()
            outcome["ok"] = True
        except Exception as exc:  # noqa: BLE001
            outcome["error"] = exc

    activate_thread = threading.Thread(target=activator)
    activate_thread.start()
    time.sleep(0.2)
    release.set()
    writer_thread.join(timeout=10)
    activate_thread.join(timeout=10)

    assert not writer_thread.is_alive()
    assert not activate_thread.is_alive()
    assert isinstance(outcome.get("error"), LockedOutAccountsChangedError)
    with session_factory() as session:
        late = session.scalar(select(User).where(User.name == "Late Locked"))
        assert outcome["error"].locked_out_ids == [late.id]
        config = get_media_server_config(session)
        assert config.kind == "jellyfin"
