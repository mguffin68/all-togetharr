"""Blocklist helpers for rejecting previously-failed releases."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.downloads.models import BlocklistEntry, Download


def add_to_blocklist(db: Session, download: Download, reason: str) -> BlocklistEntry:
    """Add a blocklist entry derived from *download* and flush.

    Does **not** commit.
    """
    entry = BlocklistEntry(
        title_id=download.title_id,
        indexer_id=download.indexer_id,
        release_guid=download.release_guid,
        release_name=download.release_name,
        reason=reason,
        download_id=download.id,
        created_at=datetime.now(UTC),
    )
    db.add(entry)
    db.flush()
    return entry


def list_for_title(db: Session, title_id: int) -> list[BlocklistEntry]:
    """Return all blocklist entries for a title, newest first."""
    rows = db.scalars(
        select(BlocklistEntry)
        .where(BlocklistEntry.title_id == title_id)
        .order_by(BlocklistEntry.created_at.desc())
    ).all()
    return list(rows)


def is_blocklisted(
    entries: list[BlocklistEntry],
    *,
    indexer_id: int,
    guid: str | None,
    name: str,
) -> bool:
    """Return ``True`` when *entries* contain a matching blocklisted release.

    A match requires the same ``indexer_id``, then either:
    - both guids are non-null and equal, or
    - the names are equal.
    """
    for entry in entries:
        if entry.indexer_id != indexer_id:
            continue
        # Guid match: both non-null and equal
        if entry.release_guid is not None and guid is not None:
            if entry.release_guid == guid:
                return True
        # Name match (covers both guids being null, or one being null)
        if entry.release_name == name:
            return True
    return False
