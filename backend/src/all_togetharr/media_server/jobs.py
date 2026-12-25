"""Jellyfin refresh job handler."""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.servers import build_client, server_name
from all_togetharr.media_server.service import (
    get_live_server,
    get_media_server_config,
    record_server_failure,
    record_server_success,
    to_jellyfin_path,
)
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

logger = logging.getLogger("all_togetharr.jobs.jellyfin_refresh")


def refresh_media_server(
    db: Session,
    payload: dict,
    *,
    secret_box: SecretBox,
    client_factory: Callable | None = None,
) -> None:
    """Refresh Jellyfin after a new import.

    If no media server is configured or it is disabled, return without
    doing anything. A decrypt failure records ``unauthorized`` and returns
    without retry. On a JellyfinError the failure is recorded and the
    exception is re-raised so the runner retries.
    """
    config = get_media_server_config(db)
    if config is None or not config.enabled:
        return

    name = server_name(config.kind)
    try:
        api_key = secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_failure(db, live, "unauthorized")
            db.commit()
        logger.warning("%s: decrypt failed, not retrying", name)
        return

    path = to_jellyfin_path(payload["path"], config.path_mappings or [])

    try:
        if client_factory is None:
            client = build_client(config, api_key)
        else:
            client = client_factory(config.base_url, api_key)
        with client:
            client.refresh_path(path)
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_success(db, live)
            enqueue(
                db,
                "jellyfin_sync",
                {},
                run_at=datetime.now(UTC) + timedelta(minutes=2),
                max_attempts=1,
            )
            db.commit()
    except JellyfinError as exc:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_failure(db, live, exc.kind)
            db.commit()
        logger.warning("%s refresh failed: %s", name, exc.kind)
        raise
