"""User creation, validation and authentication."""

import functools

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.passwords import hash_password, needs_rehash, verify_password
from all_togetharr.platform.auth.sessions import delete_user_sessions

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 1024
MAX_NAME_LENGTH = 100


class UserExistsError(ValueError):
    pass


@functools.cache
def _dummy_hash() -> str:
    return hash_password("this is not a real password used for timing only")


def authenticate(session: Session, name: str, password: str) -> User | None:
    name_key = name.strip().casefold()

    user = session.scalar(select(User).where(User.name_key == name_key))

    if user is None or user.auth_source != AuthSource.LOCAL:
        verify_password(password, _dummy_hash())
        return None

    if not verify_password(password, user.password_hash):
        return None

    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
        session.flush()

    return user


def create_user(
    session: Session,
    name: str,
    role: Role,
    *,
    password: str | None = None,
    auth_source: AuthSource = AuthSource.LOCAL,
    jellyfin_user_id: str | None = None,
    silo_user_id: str | None = None,
) -> User:
    trimmed = name.strip()
    if not trimmed:
        raise ValueError("name must not be blank")
    if len(trimmed) > MAX_NAME_LENGTH:
        raise ValueError("name exceeds maximum length")

    name_key = trimmed.casefold()
    if len(name_key) > MAX_NAME_LENGTH:
        raise ValueError("name_key exceeds maximum length")

    if auth_source == AuthSource.LOCAL and password is None:
        raise ValueError("local user must have a password")
    if auth_source != AuthSource.LOCAL and password is not None:
        raise ValueError("non-local user must not have a password")

    if password is not None:
        if len(password) < MIN_PASSWORD_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
            raise ValueError(
                f"password must be between "
                f"{MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters"
            )

    existing = session.scalar(
        select(User.id).where(User.name_key == name_key)
    )
    if existing is not None:
        raise UserExistsError(f"user '{name_key}' already exists")

    hashed = hash_password(password) if password is not None else None

    user = User(
        name=trimmed,
        name_key=name_key,
        role=role,
        auth_source=auth_source,
        password_hash=hashed,
        jellyfin_user_id=jellyfin_user_id,
        silo_user_id=silo_user_id,
    )
    session.add(user)
    session.flush()
    return user


class LastAdminError(ValueError):
    pass


def _non_local_password_message(source: AuthSource) -> str:
    display = source.value.capitalize()
    if display == "Oidc":
        display = "OIDC"
    return f"This user signs in with {display} and has no password here."


def _admin_can_sign_in(session: Session, admin: User) -> bool:
    if admin.password_hash is not None:
        return True
    from all_togetharr.media_server.service import get_media_server_config

    server = get_media_server_config(session)
    if server is None or not server.enabled:
        return False
    if server.kind == "silo":
        return admin.silo_user_id is not None
    if server.kind == "jellyfin":
        return admin.jellyfin_user_id is not None
    return False


def _require_not_last_admin(session: Session, user: User, new_role: Role | None = None) -> None:
    if new_role is Role.ADMIN:
        return
    if user.role != Role.ADMIN:
        return
    other_admins = session.scalars(
        select(User).where(User.role == Role.ADMIN).where(User.id != user.id)
    ).all()
    if not other_admins:
        raise LastAdminError("There must be at least one admin.")
    if not any(_admin_can_sign_in(session, admin) for admin in other_admins):
        raise LastAdminError("At least one admin must be able to sign in.")


def list_users(session: Session) -> list[User]:
    return session.scalars(
        select(User).order_by(User.name_key)
    ).all()


def change_role(session: Session, user: User, role: Role) -> User:
    _require_not_last_admin(session, user, role)
    user.role = role
    session.flush()
    return user


def set_password(session: Session, user: User, password: str) -> User:
    if user.auth_source != AuthSource.LOCAL:
        raise ValueError(_non_local_password_message(user.auth_source))
    if len(password) < MIN_PASSWORD_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"password must be between "
            f"{MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters"
        )
    user.password_hash = hash_password(password)
    session.flush()
    return user


def delete_user(session: Session, user: User) -> None:
    _require_not_last_admin(session, user)
    delete_user_sessions(session, user.id)
    session.delete(user)
    session.flush()
