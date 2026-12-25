from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class ReleaseItem:
    guid: str
    title: str
    size_bytes: int | None
    seeders: int | None
    peers: int | None
    download_url: str | None
    magnet_url: str | None
    published_at: datetime | None
    info_url: str | None
    flags: frozenset[str]
    imdb_id: str | None = None
    tmdb_id: int | None = None
    categories: tuple[int, ...] = ()
    tvdb_id: int | None = None
    description: str | None = None
    minimum_ratio: float | None = None
    minimum_seedtime_seconds: int | None = None
    files: int | None = None
    grabs: int | None = None
