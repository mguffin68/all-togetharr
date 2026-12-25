"""Calendar query logic for upcoming releases.

Functions:

- ``calendar_items`` – return a flat list of calendar items (episodes and
  movies) whose dates fall within the requested range.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import _jellyfin_url
from all_togetharr.decisions.wanted import (
    _active_download_ep_ids,
    _active_download_title_ids,
)
from all_togetharr.downloads.episodes import episode_label
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.servers import item_url

_KIND_ORDER = {"cinemas": 0, "digital": 1, "physical": 2}


def _ep_monitored(title: Title, episode: Episode) -> bool:
    """Return True when the episode is considered monitored."""
    return title.monitored and episode.monitored


def _movie_monitored(title: Title) -> bool:
    """Return True when the title is considered monitored."""
    return title.monitored


def _ep_status(
    episode: Episode,
    title: Title,
    active_ep_ids: set[int],
    today: date,
    include_unmonitored: bool,
) -> str | None:
    """Determine the status of an episode calendar item.

    Returns ``None`` to signal the item should be skipped (unmonitored
    and not requested).
    """
    # Monitor check first: skip entirely when not monitored and
    # ``include_unmonitored`` is False.
    if not _ep_monitored(title, episode):
        if not include_unmonitored:
            return None  # skip entirely
        # Unmonitored but included: check downloaded/downloading first,
        # then report "unmonitored".
        if episode.file_id is not None:
            return "downloaded"
        if episode.id in active_ep_ids:
            return "downloading"
        return "unmonitored"

    # Item is monitored – apply the normal status order.
    if episode.file_id is not None:
        return "downloaded"
    if episode.id in active_ep_ids:
        return "downloading"
    if episode.air_date > today:
        return "unaired"
    return "missing"


def _movie_status(
    title: Title,
    active_title_ids: set[int],
    item_date: date,
    today: date,
    include_unmonitored: bool,
) -> str | None:
    """Determine the status of a movie calendar item.

    *item_date* is the individual release date for this item, used to
    decide ``"unaired"`` per-item.

    Returns ``None`` to signal the item should be skipped.
    """
    # Monitor check first.
    if not _movie_monitored(title):
        if not include_unmonitored:
            return None  # skip entirely
        # Unmonitored but included: check downloaded/downloading first.
        if title.files:
            return "downloaded"
        if title.id in active_title_ids:
            return "downloading"
        return "unmonitored"

    # Movie is monitored – apply the normal status order.
    if title.files:
        return "downloaded"
    if title.id in active_title_ids:
        return "downloading"
    if item_date > today:
        return "unaired"
    return "missing"


def calendar_items(
    db: Session,
    start: date,
    end: date,
    *,
    include_unmonitored: bool = False,
    today: date | None = None,
    media_server: MediaServerModel | None = None,
) -> list[dict[str, Any]]:
    """Return calendar items for the date range ``[start, end]``.

    Parameters
    ----------
    db:
        SQLAlchemy session.
    start, end:
        Inclusive date bounds.
    include_unmonitored:
        When ``True``, include items whose title or episode is not monitored
        (status ``"unmonitored"``).  When ``False`` (default), skip them.
    today:
        Used to decide ``"unaired"``.  Defaults to UTC today.
    media_server:
        Optional media-server config for building ``jellyfin_url``.
    """
    today = today or datetime.now(UTC).date()

    # ---- Episodes (series titles) ----
    # No Season join needed – Episode has title_id directly.
    ep_stmt = (
        select(Episode, Title, MediaFile)
        .join(Title, Episode.title_id == Title.id)
        .outerjoin(MediaFile, Episode.file_id == MediaFile.id)
        .where(
            Title.status != TitleStatus.REQUESTED,
            Episode.air_date >= start,
            Episode.air_date <= end,
        )
    )
    ep_rows = db.execute(ep_stmt).all()

    # Collect episode ids for active-download lookup.
    ep_ids_in_range = [row[0].id for row in ep_rows]
    active_ep_ids = _active_download_ep_ids(db, ep_ids_in_range)

    items: list[dict[str, Any]] = []

    for episode, title, media_file in ep_rows:
        status = _ep_status(episode, title, active_ep_ids, today, include_unmonitored)
        if status is None:
            continue

        jellyfin_url = (
            item_url(media_server, media_file.jellyfin_item_id)
            if media_file is not None
            else None
        )

        items.append({
            "type": "episode",
            "date": episode.air_date.isoformat(),
            "title_id": title.id,
            "title_name": title.name,
            "year": title.year,
            "episode_id": episode.id,
            "season_number": episode.season_number,
            "episode_number": episode.episode_number,
            "label": episode_label([episode], False),
            "episode_name": episode.name,
            "kind": None,
            "status": status,
            "jellyfin_url": jellyfin_url,
        })

    # ---- Movies ----
    movie_stmt = (
        select(Title)
        .where(
            Title.type == TitleType.MOVIE,
            Title.status != TitleStatus.REQUESTED,
            or_(
                (Title.in_cinemas_at >= start) & (Title.in_cinemas_at <= end),
                (Title.digital_release_at >= start) & (Title.digital_release_at <= end),
                (Title.physical_release_at >= start) & (Title.physical_release_at <= end),
            ),
        )
        .options(selectinload(Title.files))
        .order_by(Title.name)
    )
    movies = db.execute(movie_stmt).scalars().all()

    movie_ids = [m.id for m in movies]
    active_title_ids = _active_download_title_ids(db, movie_ids)

    for title in movies:
        # Build one item per non-null date column in range.
        date_columns = [
            ("cinemas", title.in_cinemas_at),
            ("digital", title.digital_release_at),
            ("physical", title.physical_release_at),
        ]
        for kind, release_date in date_columns:
            if release_date is None:
                continue
            if release_date < start or release_date > end:
                continue

            status = _movie_status(
                title, active_title_ids, release_date, today,
                include_unmonitored,
            )
            if status is None:
                continue

            jellyfin_url = _jellyfin_url(title, media_server)

            items.append({
                "type": "movie",
                "date": release_date.isoformat(),
                "title_id": title.id,
                "title_name": title.name,
                "year": title.year,
                "episode_id": None,
                "season_number": None,
                "episode_number": None,
                "label": None,
                "episode_name": None,
                "kind": kind,
                "status": status,
                "jellyfin_url": jellyfin_url,
            })

    # ---- Sort ----
    def _sort_key(item: dict) -> tuple:
        date_str = item["date"]
        name = item["title_name"].casefold()
        sn = item["season_number"] if item["season_number"] is not None else 0
        en = item["episode_number"] if item["episode_number"] is not None else 0
        kind_ord = _KIND_ORDER.get(item["kind"], 99) if item["kind"] else 99
        return (date_str, name, sn, en, kind_ord)

    items.sort(key=_sort_key)

    return items
