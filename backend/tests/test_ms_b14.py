"""Stage 3 B14: create_user stores silo_user_id and Silo password message."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.users import (
    UserExistsError,
    create_user,
    set_password,
)
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations


@pytest.fixture()
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture()
def session(engine):
    with sessionmaker(bind=engine)() as db_session:
        yield db_session


def test_silo_user_is_created_without_password(session):
    user = create_user(
        session,
        "Silo Person",
        Role.REQUESTER,
        auth_source=AuthSource.SILO,
        silo_user_id="silo-user-1",
    )
    session.commit()

    assert user.auth_source is AuthSource.SILO
    assert user.password_hash is None
    assert user.jellyfin_user_id is None
    assert user.silo_user_id == "silo-user-1"


def test_silo_user_with_password_is_refused(session):
    with pytest.raises(ValueError, match="non-local user must not have a password"):
        create_user(
            session,
            "Silo Person",
            Role.REQUESTER,
            password="correct horse battery",
            auth_source=AuthSource.SILO,
            silo_user_id="silo-user-1",
        )

    assert session.scalar(select(func.count()).select_from(User)) == 0


def test_existing_name_refuses_silo_creation_and_stays_untouched(session):
    existing = create_user(
        session,
        "Existing",
        Role.MANAGER,
        auth_source=AuthSource.SILO,
        silo_user_id="silo-old",
    )
    existing_id = existing.id
    session.commit()

    with pytest.raises(UserExistsError):
        create_user(
            session,
            "  existing  ",
            Role.REQUESTER,
            auth_source=AuthSource.SILO,
            silo_user_id="silo-new",
        )

    session.expire_all()
    rows = session.scalars(select(User)).all()
    assert len(rows) == 1
    kept = rows[0]
    assert kept.id == existing_id
    assert kept.name == "Existing"
    assert kept.role is Role.MANAGER
    assert kept.silo_user_id == "silo-old"
    assert kept.password_hash is None


def test_same_id_string_can_be_jellyfin_and_silo_ids(session):
    jellyfin_user = create_user(
        session,
        "Jellyfin Person",
        Role.REQUESTER,
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id="shared-id-1",
    )
    silo_user = create_user(
        session,
        "Silo Person",
        Role.REQUESTER,
        auth_source=AuthSource.SILO,
        silo_user_id="shared-id-1",
    )
    session.commit()

    assert jellyfin_user.jellyfin_user_id == "shared-id-1"
    assert jellyfin_user.silo_user_id is None
    assert silo_user.silo_user_id == "shared-id-1"
    assert silo_user.jellyfin_user_id is None


def test_non_local_password_message_names_silo(session):
    user = create_user(
        session,
        "Silo Person",
        Role.REQUESTER,
        auth_source=AuthSource.SILO,
        silo_user_id="silo-user-1",
    )

    with pytest.raises(ValueError) as excinfo:
        set_password(session, user, "correct horse battery")

    assert str(excinfo.value) == "This user signs in with Silo and has no password here."
