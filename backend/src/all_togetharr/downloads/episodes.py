"""Episode label helpers for series downloads."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, NamedTuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode
from all_togetharr.downloads.models import Download, DownloadEpisode


class _Ep(NamedTuple):
    season_number: int
    episode_number: int


def _pad_num(n: int) -> str:
    """Zero-pad a number to 2 digits; keep longer numbers as-is."""
    s = str(n)
    if len(s) < 2:
        return s.zfill(2)
    return s


def episode_label(episodes: Sequence[Any], season_pack: bool | None) -> str | None:
    """Compute a human-readable episode label from a list of episode objects.

    Each episode object must have ``season_number`` and ``episode_number``
    attributes (or ``__getitem__`` / ``[]`` access).

    Rules
    -----
    * No episodes        -> ``None``
    * ``season_pack`` is True  -> ``"Season N"`` (season 0 → ``"Specials"``)
    * Single episode       -> ``"S01E02"``
    * Multiple, same season -> ``"S01E01-E03"`` (sorted by episode number)
    * Multiple seasons     -> ``"S01E05-S02E01"`` (sorted by (season, episode))
    """
    if not episodes:
        return None

    if season_pack:
        lowest_season = min(ep.season_number for ep in episodes)
        if lowest_season == 0:
            return "Specials"
        return f"Season {lowest_season}"

    sorted_eps = sorted(episodes, key=lambda ep: (ep.season_number, ep.episode_number))
    first = sorted_eps[0]
    last = sorted_eps[-1]

    s1, e1 = _pad_num(first.season_number), _pad_num(first.episode_number)
    s2, e2 = _pad_num(last.season_number), _pad_num(last.episode_number)

    if s1 == s2 and e1 == e2:
        # Single episode
        return f"S{s1}E{e1}"
    if s1 == s2:
        # Same season, range
        return f"S{s1}E{e1}-E{e2}"
    # Multiple seasons
    return f"S{s1}E{e1}-S{s2}E{e2}"


def labels_for_downloads(
    db: Session, download_ids: list[int]
) -> dict[int, str]:
    """Return ``{download_id: label}`` for every download that has episodes.

    A single query joins ``DownloadEpisode -> Episode`` for the given ids
    and groups by ``download_id``.  Downloads without episode links are
    omitted.
    """
    if not download_ids:
        return {}

    subq = (
        select(
            DownloadEpisode.download_id,
            Episode.season_number,
            Episode.episode_number,
        )
        .join(Episode, DownloadEpisode.episode_id == Episode.id)
        .where(DownloadEpisode.download_id.in_(download_ids))
        .order_by(DownloadEpisode.download_id, Episode.season_number, Episode.episode_number)
    )
    rows = db.execute(subq).all()

    # Group by download_id
    groups: dict[int, list[tuple[int, int]]] = {}
    for download_id, season_no, ep_no in rows:
        groups.setdefault(download_id, []).append((season_no, ep_no))

    # Fetch season_pack flag for downloads that have episodes
    ids_with_episodes = sorted(groups.keys())
    season_packs: dict[int, bool | None] = {}
    if ids_with_episodes:
        for dp in db.execute(
            select(Download.id, Download.season_pack)
            .where(Download.id.in_(ids_with_episodes))
        ).all():
            season_packs[dp.id] = dp.season_pack

    result: dict[int, str] = {}
    for download_id, ep_tuples in groups.items():
        sp = season_packs.get(download_id)
        eps = [_Ep(s, e) for s, e in ep_tuples]
        label = episode_label(eps, sp)
        if label is not None:
            result[download_id] = label

    return result
