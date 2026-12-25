"""Service logic for deleting a download."""

from __future__ import annotations

import logging
from typing import Any

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.blocklist import add_to_blocklist
from all_togetharr.downloads.client import (
    DownloadClient,
    DownloadClientError,
)
from all_togetharr.downloads.models import Download

logger = logging.getLogger("all_togetharr.downloads.removal")


class DownloadNotFound(Exception):
    """The download row does not exist."""


class ClientError(Exception):
    """The download client returned an error (not "not found")."""

    def __init__(self, detail: str, kind: str) -> None:
        super().__init__(detail)
        self.detail = detail
        self.kind = kind


def remove_from_client(
    client: DownloadClient,
    download: Download,
    *,
    delete_files: bool = False,
) -> None:
    """Remove the torrent from the client.

    If the torrent is already gone from the client the call is a no-op
    (qBittorrent returns 200; the embedded engine returns 404 → already
    gone).  Any other error is re-raised as :class:`ClientError`.
    """
    try:
        client.remove(download.client_hash, delete_files=delete_files)
    except DownloadClientError as exc:
        # qBittorrent's delete endpoint does not return 404 for unknown
        # torrents – it returns 200 with an empty list.  If the embedded
        # engine returns 404 we already swallow it in its own remove().
        # Any DownloadClientError here means a real failure (unreachable,
        # auth, bad response), so we propagate it.
        raise ClientError(
            detail=exc.detail or f"Download client error: {exc.kind}",
            kind=f"client_{exc.kind}",
        ) from exc


def reset_title_status(db, download: Download) -> None:
    """Reset the title's status if it was DOWNLOADING or IMPORTING without files.

    - Movies: DOWNLOADING/IMPORTING → APPROVED; AVAILABLE is untouched.
    - Series: linked episodes go back to "not downloading" because
      ``_active_download_ep_ids`` no longer finds the deleted download.
    """
    title = db.get(Title, download.title_id)
    if title is None:
        return

    if title.type == TitleType.MOVIE:
        if title.status in (TitleStatus.DOWNLOADING, TitleStatus.IMPORTING):
            # Only reset if the title has no file yet (AVAILABLE = has file).
            if title.status != TitleStatus.AVAILABLE:
                title.status = TitleStatus.APPROVED
    # Series episodes are derived from download_episodes rows, so
    # deleting the Download (which cascades to DownloadEpisode) is
    # sufficient – no explicit status change needed.


def build_remove_payload(
    download: Download,
    blocklisted: bool,
    user_id: int | None,
    delete_files: bool,
) -> dict[str, Any]:
    """Build the history payload for a download removal."""
    return {
        "download_id": download.id,
        "release_name": download.release_name,
        "delete_files": delete_files,
        "blocklisted": blocklisted,
        "user_id": user_id,
    }


def delete_download(
    db,
    download: Download,
    client: DownloadClient | None,
    delete_files: bool,
    blocklist: bool,
    user_id: int | None,
) -> None:
    """Perform the full download removal in one transaction.

    Steps (all-or-nothing):
    1. Remove from the torrent client (if configured and hash set).
    2. Optionally add a blocklist entry.
    3. Reset the title status.
    4. Delete the download row (cascades to DownloadEpisode).
    5. Record a history event.
    """
    # Step 1: client removal
    if client is not None and download.client_hash:
        remove_from_client(client, download, delete_files=delete_files)

    # Step 2: blocklist
    blocklisted = False
    if blocklist:
        add_to_blocklist(db, download, "user_removed")
        blocklisted = True

    # Step 3: reset title status
    reset_title_status(db, download)

    # Step 4: delete the download row (cascades to DownloadEpisode)
    db.delete(download)

    # Step 5: history event
    payload = build_remove_payload(download, blocklisted, user_id, delete_files)
    record_event(
        db, download.title_id, HistoryEventType.DOWNLOAD_REMOVED, payload
    )

    # All changes are in the same session; the caller commits once.
