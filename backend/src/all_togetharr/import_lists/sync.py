"""Sync an import list's items into the library."""

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import (
    MonitorOption,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.service import (
    AddTitleValidationError,
    TitleExistsError,
    add_title,
)
from all_togetharr.import_lists.models import ImportList, ImportListItem
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.metadata.tmdb import TmdbError
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.service import RequestDefaults, load_defaults

MAX_ADDS_PER_SYNC = 100

logger = logging.getLogger("all_togetharr.import_lists")

_TMDB_LIST_ID = re.compile(r"[0-9]{1,12}")


class _ListError(Exception):
    """A list configuration problem; .kind names the error stored on the list."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _root_folder_for(
    db: Session,
    lst: ImportList,
    title_type: TitleType,
    defaults: RequestDefaults | None,
) -> int | None:
    """Resolve the root folder for a title type, or None when there are none."""
    if title_type is TitleType.MOVIE:
        own_id = lst.movie_root_folder_id
        default_id = defaults.movie_root_folder_id if defaults is not None else None
    else:
        own_id = lst.series_root_folder_id
        default_id = defaults.series_root_folder_id if defaults is not None else None

    if own_id is not None:
        if db.get(RootFolder, own_id) is None:
            raise _ListError("invalid_settings")
        return own_id

    ids = db.scalars(select(RootFolder.id).order_by(RootFolder.id)).all()
    if len(ids) == 1:
        return ids[0]
    if not ids:
        return None
    if default_id is not None and db.get(RootFolder, default_id) is not None:
        return default_id
    raise _ListError("no_root_folder")


def sync_list(
    db: Session,
    lst: ImportList,
    items: list[tuple[int, TitleType]],
    *,
    tmdb,
    defaults: RequestDefaults | None = None,
    now: datetime | None = None,
) -> int:
    """Add the list's new items to the library; return how many titles were added."""
    now = now or datetime.now(UTC)
    list_id = lst.id

    seen = {
        (tmdb_id, type_)
        for tmdb_id, type_ in db.execute(
            select(ImportListItem.tmdb_id, ImportListItem.type).where(
                ImportListItem.list_id == list_id
            )
        ).all()
    }
    library = {
        (tmdb_id, type_.value if isinstance(type_, TitleType) else type_)
        for tmdb_id, type_ in db.execute(select(Title.tmdb_id, Title.type)).all()
    }

    added = 0
    error_kind: str | None = None

    for tmdb_id, title_type in items:
        key = (tmdb_id, title_type.value)
        if key in seen:
            continue
        seen.add(key)

        if key in library:
            db.add(
                ImportListItem(
                    list_id=list_id, tmdb_id=tmdb_id, type=title_type.value
                )
            )
            db.commit()
            continue

        if added == MAX_ADDS_PER_SYNC:
            break

        try:
            root_folder_id = _root_folder_for(db, lst, title_type, defaults)
            title = add_title(
                db,
                tmdb,
                tmdb_id,
                title_type,
                quality_profile_id=lst.quality_profile_id,
                root_folder_id=root_folder_id,
                status=TitleStatus.APPROVED,
                minimum_availability=lst.minimum_availability,
                monitor=MonitorOption(lst.monitor),
            )
            db.add(
                ImportListItem(
                    list_id=list_id, tmdb_id=tmdb_id, type=title_type.value
                )
            )
            db.commit()
            added += 1
            if lst.search_on_add and title.monitored:
                job_name = (
                    "auto_search_title"
                    if title_type is TitleType.MOVIE
                    else "auto_search_series"
                )
                enqueue(db, job_name, {"title_id": title.id}, max_attempts=3)
                db.commit()
        except TitleExistsError:
            db.rollback()
            db.add(
                ImportListItem(
                    list_id=list_id, tmdb_id=tmdb_id, type=title_type.value
                )
            )
            db.commit()
        except (AddTitleValidationError, _ListError) as exc:
            db.rollback()
            error_kind = getattr(exc, "kind", "invalid_settings")
            break
        except TmdbError as exc:
            db.rollback()
            error_kind = exc.kind.value
            break

    lst = db.get(ImportList, list_id)
    lst.last_synced_at = now
    lst.last_added = added
    lst.last_error = error_kind
    db.commit()
    return added


def fetch_items(
    db: Session,
    lst: ImportList,
    *,
    tmdb,
    secret_box,
    jellyfin_factory=JellyfinClient,
) -> list[tuple[int, TitleType]]:
    """Fetch the list's ``(tmdb_id, title_type)`` items from its source."""
    if lst.kind == "tmdb_list":
        source = lst.source.strip()
        if _TMDB_LIST_ID.fullmatch(source) is None:
            raise _ListError("invalid_source")
        return tmdb.list_items(int(source))

    if lst.kind == "jellyfin_favorites":
        config = get_media_server_config(db)
        if config is None:
            raise _ListError("jellyfin_not_configured")
        if config.kind != "jellyfin":
            raise _ListError("jellyfin_not_active")
        if not config.enabled:
            raise _ListError("jellyfin_not_configured")
        try:
            key = secret_box.decrypt(config.api_key_encrypted)
        except SecretDecryptError:
            raise _ListError("jellyfin_unauthorized") from None
        with jellyfin_factory(config.base_url, key) as client:
            return client.favorite_tmdb_ids(lst.source.strip())

    raise _ListError("invalid_settings")


def run_list(
    db: Session,
    lst: ImportList,
    *,
    tmdb,
    secret_box,
    jellyfin_factory=JellyfinClient,
    defaults: RequestDefaults | None = None,
    now: datetime | None = None,
) -> int:
    """Fetch one list and sync it; record the error kind and return 0 on failure."""
    now = now or datetime.now(UTC)
    try:
        items = fetch_items(
            db,
            lst,
            tmdb=tmdb,
            secret_box=secret_box,
            jellyfin_factory=jellyfin_factory,
        )
    except _ListError as exc:
        kind = exc.kind
    except TmdbError as exc:
        kind = exc.kind.value
    except JellyfinError as exc:
        kind = f"jellyfin_{exc.kind}"
    except ValueError:
        kind = "invalid_source"
    else:
        kind = None

    if kind == "jellyfin_not_active":
        # Paused, not broken: keep the list due so it resumes as soon as
        # Jellyfin is active again.
        lst.last_error = kind
        db.commit()
        return 0

    if kind is not None:
        lst.last_synced_at = now
        lst.last_added = 0
        lst.last_error = kind
        db.commit()
        return 0

    return sync_list(db, lst, items, tmdb=tmdb, defaults=defaults, now=now)


def sync_due_lists(
    db: Session,
    *,
    secret_box,
    tmdb_factory,
    jellyfin_factory=JellyfinClient,
    now: datetime | None = None,
) -> dict:
    """Sync every enabled list that is due; return due/synced/added counts."""
    now = now or datetime.now(UTC)
    enabled = list(
        db.scalars(
            select(ImportList)
            .where(ImportList.enabled.is_(True))
            .order_by(ImportList.id)
        ).all()
    )
    due = [
        lst
        for lst in enabled
        if lst.last_synced_at is None
        or now - lst.last_synced_at
        >= timedelta(hours=lst.sync_interval_hours)
    ]
    if not due:
        return {"due": 0, "synced": 0, "added": 0}

    try:
        tmdb = tmdb_factory()
    except TmdbError as exc:
        for lst in due:
            lst.last_error = exc.kind.value
        db.commit()
        return {"due": len(due), "synced": 0, "added": 0}

    defaults = load_defaults(SettingsStore(db, secret_box))
    synced = 0
    added = 0
    with tmdb:
        for lst in due:
            list_id = lst.id
            try:
                added += run_list(
                    db,
                    lst,
                    tmdb=tmdb,
                    secret_box=secret_box,
                    jellyfin_factory=jellyfin_factory,
                    defaults=defaults,
                    now=now,
                )
                synced += 1
            except Exception:
                db.rollback()
                lst = db.get(ImportList, list_id)
                lst.last_error = "internal"
                lst.last_synced_at = now
                db.commit()
                logger.exception("Import list %s sync failed", list_id)
    return {"due": len(due), "synced": synced, "added": added}