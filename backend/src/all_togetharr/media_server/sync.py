"""Jellyfin item sync: match MediaFiles to Jellyfin items and track watched titles."""

import logging
from collections.abc import Callable

from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, MediaFile, Title, TitleType
from all_togetharr.media_server import silo_sync
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.servers import build_client, server_name
from all_togetharr.media_server.service import (
    get_live_server,
    get_media_server_config,
    record_server_failure,
    record_server_success,
    to_app_path,
)
from all_togetharr.platform.db import acquire_sqlite_write_lock
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

logger = logging.getLogger("all_togetharr.media_server.sync")


def apply_matches(
    db: Session,
    item_ids: dict[int, str | None],
    series_ids: dict[int, str | None],
    played: dict[str, set[str]],
    user_names: dict[str, str],
) -> dict:
    """Write matched item ids and watched marks from server data.

    ``item_ids`` maps MediaFile ids to server item ids; a file absent from it
    (or mapped to ``None``) has its id cleared and counts as unmatched.
    ``series_ids`` maps Title ids to server series ids. ``played`` maps server
    user ids to the set of item ids they played, and ``user_names`` maps those
    user ids to display names. Does not commit, record success or contact a
    server; the caller commits.
    """
    files = db.query(MediaFile).all()
    matched = 0
    unmatched = 0
    for file in files:
        item_id = item_ids.get(file.id)
        if item_id is not None:
            file.jellyfin_item_id = item_id
            matched += 1
        else:
            file.jellyfin_item_id = None
            unmatched += 1

    title_item_ids: dict[int, set[str]] = {}
    for file in files:
        if file.jellyfin_item_id:
            title_item_ids.setdefault(file.title_id, set()).add(file.jellyfin_item_id)

    all_episodes = db.query(Episode).all()

    # Episode-level: build title_id -> list of episode ORM objects
    episode_by_title: dict[int, list[Episode]] = {}
    for ep in all_episodes:
        episode_by_title.setdefault(ep.title_id, []).append(ep)

    # Count episodes with matched files per title
    episode_file_ids: set[int] = {f.id for f in files if f.jellyfin_item_id}
    episodes_matched: dict[int, int] = {}
    for title_id, eps in episode_by_title.items():
        count = sum(1 for ep in eps if ep.file_id in episode_file_ids)
        if count > 0:
            episodes_matched[title_id] = count

    for title in db.query(Title).all():
        if title.type is TitleType.SERIES:
            title.jellyfin_item_id = series_ids.get(title.id)
            # Series watched_by: users who played every episode with a matched file
            eps = episode_by_title.get(title.id, [])
            matched_eps = [ep for ep in eps if ep.file_id in episode_file_ids]
            if matched_eps:
                # Collect server item ids from matched episode files
                ep_item_ids: set[str] = set()
                for ep in matched_eps:
                    if ep.file and ep.file.jellyfin_item_id:
                        ep_item_ids.add(ep.file.jellyfin_item_id)
                # Users who played ALL matched episode files
                title.watched_by = sorted(
                    user_names[uid]
                    for uid, played_ids in played.items()
                    if ep_item_ids and ep_item_ids.issubset(played_ids)
                )
            else:
                title.watched_by = []
        else:
            # Movie (and other non-series) titles keep the old rule
            ids = title_item_ids.get(title.id, set())
            title.watched_by = sorted(
                user_names[uid] for uid, played_ids in played.items() if played_ids & ids
            )

    # Episode watched_by: per-episode file's server item id
    for ep in all_episodes:
        if ep.file and ep.file.jellyfin_item_id:
            item_id = ep.file.jellyfin_item_id
            ep.watched_by = sorted(
                user_names[uid] for uid, played_ids in played.items() if item_id in played_ids
            )
        else:
            ep.watched_by = []

    return {
        "matched": matched,
        "unmatched": unmatched,
        "users": len(played),
        "episodes": sum(episodes_matched.values()),
    }


def _server_still_matches(started: dict, current) -> bool:
    if current is None:
        return False
    if current.kind != started["kind"]:
        return False
    if current.base_url != started["base_url"]:
        return False
    if bool(current.enabled) != bool(started["enabled"]):
        return False
    if started["kind"] == "silo" and current.native_url != started["native_url"]:
        return False
    return True


def sync_media_server(
    db: Session,
    *,
    secret_box: SecretBox,
    client_factory: Callable | None = None,
    jellyfin_factory: Callable | None = None,
) -> dict:
    """Sync MediaFiles and Titles with the active media server.

    No server or disabled server -> {"skipped": True}. A decrypt failure
    records ``unauthorized`` and returns {"skipped": True}. All server
    requests happen before any DB mutation so a failure leaves files and
    titles unchanged; the failure is recorded against the server the sync
    started with and the error re-raised. Before writing, the SQLite write
    lock is taken and the active server is re-read; if its kind, address or
    enabled state changed meanwhile, nothing is written and the sync returns
    {"skipped": True}. ``jellyfin_factory`` is used only when the active
    server is Jellyfin; a Silo sync uses ``client_factory`` (or build_client).
    """
    config = get_media_server_config(db)
    if config is None or not config.enabled:
        return {"skipped": True}
    started = {
        "kind": config.kind,
        "base_url": config.base_url,
        "native_url": config.native_url,
        "enabled": config.enabled,
    }
    kind = started["kind"]

    name = server_name(kind)
    try:
        api_key = secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_failure(db, live, "unauthorized")
            db.commit()
        logger.warning("%s sync: decrypt failed", name)
        return {"skipped": True}

    try:
        if kind == "silo":
            if client_factory is None:
                client = build_client(config, api_key)
            else:
                client = client_factory(config.base_url, api_key)
            with client as client:
                item_ids, series_ids, played, user_names = silo_sync.collect_matches(
                    db,
                    config,
                    secret_box=secret_box,
                    admin_client=client,
                    client_factory=client_factory,
                )
            user_count = len(played)
        else:
            factory = jellyfin_factory or client_factory
            if factory is None:
                client = build_client(config, api_key)
            else:
                client = factory(config.base_url, api_key)
            with client as client:
                movies = client.list_movies()
                episodes = client.list_episodes()
                users = client.list_users()
                played = {
                    user["id"]: client.played_item_ids(user["id"]) for user in users
                }
            user_names = {user["id"]: user["name"] for user in users}
            user_count = len(users)
    except silo_sync.ServerChangedError:
        db.rollback()
        logger.info("%s sync skipped: active server changed", name)
        return {"skipped": True}
    except JellyfinError as exc:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
            logger.warning("%s sync skipped: server deleted", name)
            return {"skipped": True}
        record_server_failure(db, live, exc.kind)
        db.commit()
        logger.warning("%s sync failed: %s", name, exc.kind)
        raise

    acquire_sqlite_write_lock(db)
    current = get_media_server_config(db)
    if not _server_still_matches(started, current):
        db.rollback()
        logger.info("%s sync skipped: active server changed", name)
        return {"skipped": True}

    if kind == "jellyfin":
        mappings = current.path_mappings or []
        app_path_to_id: dict[str, str] = {}
        app_path_to_series_id: dict[str, str] = {}
        for movie in movies:
            app_path_to_id[to_app_path(movie["path"], mappings)] = movie["id"]
        for episode in episodes:
            app_path = to_app_path(episode["path"], mappings)
            app_path_to_id[app_path] = episode["id"]
            series_id = episode.get("series_id")
            if series_id:
                app_path_to_series_id[app_path] = series_id

        files = db.query(MediaFile).all()
        item_ids = {file.id: app_path_to_id.get(file.path) for file in files}

        series_ids: dict[int, str] = {}
        for file in sorted(files, key=lambda f: f.id):
            if item_ids[file.id] and file.title_id not in series_ids:
                sid = app_path_to_series_id.get(file.path)
                if sid:
                    series_ids[file.title_id] = sid

    counts = apply_matches(db, item_ids, series_ids, played, user_names)
    record_server_success(db, current)
    db.commit()
    counts["users"] = user_count
    return counts
