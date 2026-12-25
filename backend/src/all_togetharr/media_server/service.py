"""Media server service functions."""

from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, MediaFile, Title
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.db import acquire_sqlite_write_lock
from all_togetharr.platform.jobs.queue import enqueue


class MediaServerActivationError(ValueError):
    """activate() refused to switch; nothing was changed."""


class MediaServerNotSavedError(MediaServerActivationError):
    """No server of the requested kind is saved."""


class NoAdminLeftError(MediaServerActivationError):
    """Switching would leave no admin able to sign in."""


class NoAdminPasswordError(MediaServerActivationError):
    """Removing or disabling the active server would leave no admin able to sign in."""


NO_ADMIN_PASSWORD_MESSAGE = (
    "No admin would be able to sign in. Add an admin with a password first."
)


class LockedOutAccountsChangedError(MediaServerActivationError):
    """The confirmed locked-out account ids are out of date."""

    def __init__(self, locked_out_ids: list[int]):
        self.locked_out_ids = list(locked_out_ids)
        super().__init__(
            "The accounts that would be locked out have changed: "
            + ", ".join(str(user_id) for user_id in self.locked_out_ids)
        )


def get_media_server_config(db: Session) -> MediaServerModel | None:
    """Return the active media server config, or None."""
    return db.scalar(select(MediaServerModel).where(MediaServerModel.is_active.is_(True)))


def get_media_server(db: Session, kind: str) -> MediaServerModel | None:
    """Return the saved server of ``kind``, active or not, or None."""
    return db.scalar(select(MediaServerModel).where(MediaServerModel.kind == kind))


def list_media_servers(db: Session) -> list[MediaServerModel]:
    """Return every saved server row in a stable order."""
    return list(db.scalars(select(MediaServerModel).order_by(MediaServerModel.id)).all())


def reload_user(db: Session, user: User) -> User | None:
    """Re-read the signed-in user row from the database.

    The fresh select uses ``populate_existing`` so the cached instance's
    columns (including its personal server tokens) are replaced with the
    stored values. Call it after reading the active server and before any
    network request, so a token cleared with an address change is never sent
    to the new address.
    """
    return db.scalar(
        select(User)
        .where(User.id == user.id)
        .execution_options(populate_existing=True)
    )


def _kind_user_id_column(kind: str):
    if kind == "jellyfin":
        return User.jellyfin_user_id
    if kind == "silo":
        return User.silo_user_id
    raise ValueError(f"unknown media server kind: {kind!r}")


def require_admin_with_password(db: Session) -> None:
    """Refuse unless at least one admin has a password to sign in with here."""
    admin_id = db.scalar(
        select(User.id)
        .where(User.role == Role.ADMIN)
        .where(User.password_hash.is_not(None))
        .limit(1)
    )
    if admin_id is None:
        raise NoAdminPasswordError(NO_ADMIN_PASSWORD_MESSAGE)


def accounts_locked_out(db: Session, kind: str) -> list[User]:
    """Return users, ordered by name, who could not sign in if ``kind`` were active.

    A user is locked out when they have no password here and no link to
    ``kind``.  Only those two columns decide it: ``auth_source`` is ignored,
    and a link to the other server does not count.
    """
    id_column = _kind_user_id_column(kind)
    return list(
        db.scalars(
            select(User)
            .where(User.password_hash.is_(None))
            .where(id_column.is_(None))
            .order_by(User.name_key)
        ).all()
    )


def activate(
    db: Session,
    kind: str,
    confirmed_ids: Iterable[int] | None = None,
) -> MediaServerModel:
    """Make the saved server of ``kind`` the only active one.

    The caller commits.  Refuses without changing anything when no such
    server is saved, no admin could sign in afterwards, or the current
    locked-out account ids differ from ``confirmed_ids``.  When ``kind`` is
    already active nothing is cleared and no sync is queued.
    """
    acquire_sqlite_write_lock(db)

    server = get_media_server(db, kind)
    if server is None:
        raise MediaServerNotSavedError(f"No {kind!r} media server is saved.")

    id_column = _kind_user_id_column(kind)
    able_admin = db.scalar(
        select(User.id)
        .where(User.role == Role.ADMIN)
        .where(or_(User.password_hash.is_not(None), id_column.is_not(None)))
        .limit(1)
    )
    if able_admin is None:
        raise NoAdminLeftError(f"Switching to {kind} would leave no admin able to sign in.")

    locked_out_ids = [user.id for user in accounts_locked_out(db, kind)]
    if set(confirmed_ids or ()) != set(locked_out_ids):
        raise LockedOutAccountsChangedError(locked_out_ids)

    if server.is_active:
        return server

    try:
        previous = get_media_server_config(db)
        if previous is not None:
            previous.is_active = False
            db.flush()

        server.is_active = True
        db.flush()

        clear_server_item_data(db)

        enqueue(db, "jellyfin_sync", {}, max_attempts=1)
    except Exception:
        db.rollback()
        raise

    return server


def clear_server_item_data(db: Session) -> None:
    """Clear item ids and watched marks that belonged to the active server."""
    db.execute(update(Title).values(jellyfin_item_id=None, watched_by=[]))
    db.execute(update(Episode).values(watched_by=[]))
    db.execute(update(MediaFile).values(jellyfin_item_id=None))


def get_live_server(
    db: Session, server: MediaServerModel
) -> MediaServerModel | None:
    """Return the saved server row by id, or None if it was deleted.

    The row is matched by id, kind and created_at so a replacement row
    that reuses the id (for example, a Jellyfin saved after the Silo row
    was deleted) is not mistaken for the original server. The query
    refreshes the identity-mapped object so health updates build on the
    latest stored consecutive_failures.
    """
    server_id = server.id
    server_kind = server.kind
    server_created_at = server.created_at
    return db.scalar(
        select(MediaServerModel)
        .where(
            MediaServerModel.id == server_id,
            MediaServerModel.kind == server_kind,
            MediaServerModel.created_at == server_created_at,
        )
        .execution_options(populate_existing=True)
    )


def record_server_success(db: Session, config: MediaServerModel) -> None:
    """Mark the media server config as healthy and flush."""
    config.last_success_at = datetime.now(UTC)
    config.last_error_kind = None
    config.consecutive_failures = 0
    db.flush()


def record_server_failure(db: Session, config: MediaServerModel, kind: str) -> None:
    """Mark the media server config as unhealthy and flush."""
    config.last_error_kind = kind
    config.consecutive_failures += 1
    db.flush()


def _match_prefix(path: str, prefix: str) -> bool:
    prefix = prefix.rstrip("/")
    if path == prefix:
        return True
    return path.startswith(prefix + "/")


def _longest_match(path: str, mappings: list[dict], prefix_key: str) -> dict | None:
    best = None
    best_len = -1
    for m in mappings or []:
        prefix = (m or {}).get(prefix_key)
        if not prefix:
            continue
        if _match_prefix(path, prefix):
            length = len(prefix.rstrip("/"))
            if length > best_len:
                best = m
                best_len = length
    return best


def to_jellyfin_path(path: str, mappings: list[dict]) -> str:
    """Map an app path to a Jellyfin path using the longest matching prefix."""
    m = _longest_match(path, mappings, "app_path")
    if m is None:
        return path
    prefix = m["app_path"].rstrip("/")
    suffix = path[len(prefix):]
    return m["jellyfin_path"].rstrip("/") + suffix


def to_app_path(path: str, mappings: list[dict]) -> str:
    """Map a Jellyfin path back to an app path using the longest matching prefix."""
    m = _longest_match(path, mappings, "jellyfin_path")
    if m is None:
        return path
    prefix = m["jellyfin_path"].rstrip("/")
    suffix = path[len(prefix):]
    return m["app_path"].rstrip("/") + suffix
