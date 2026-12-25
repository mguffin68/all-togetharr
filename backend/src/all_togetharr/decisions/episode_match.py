"""Match a parsed release to the episodes of a series title.

Pure function — no I/O, no database access. Returns an :class:`EpisodeMatch`
with the covered DB episodes and every applicable :class:`Rejection`.
"""

from __future__ import annotations

import dataclasses
from datetime import date

from all_togetharr.decisions.engine import Rejection
from all_togetharr.decisions.parser import ParsedRelease


@dataclasses.dataclass(frozen=True, slots=True)
class SearchScope:
    """Which season / episode the caller is searching for."""

    season: int
    episode: int | None = None  # None = whole-season search


@dataclasses.dataclass(frozen=True, slots=True)
class EpisodeMatch:
    """Result of matching a parsed release against a series' episode list."""

    episodes: list  # Covered DB episodes sorted by (season, episode_number)
    rejections: list[Rejection]
    is_season_pack: bool


def match_episodes(
    parsed: ParsedRelease,
    episodes: list,
    scope: SearchScope,
    *,
    series_type: str = "standard",
    today: date,
) -> EpisodeMatch:
    """Match *parsed* against *episodes* and collect every rejection.

    Parameters
    ----------
    parsed:
        The parsed release (from :func:`all_togetharr.decisions.parser.parse_release`).
    episodes:
        Every episode of the title (objects with
        ``season_number``, ``episode_number``, ``air_date``, ``monitored``,
        ``file_id``).
    scope:
        Which season / episode the caller is searching for.
    series_type:
        ``"standard"`` or ``"daily"``.
    today:
        Today's date, used for aired checks.

    Returns
    -------
    EpisodeMatch
        The covered episodes and all rejections collected.
    """
    rejections: list[Rejection] = []

    # 1. Not a TV episode at all
    if (
        parsed.season is None
        and parsed.episodes == []
        and parsed.air_date is None
        and not parsed.full_series
    ):
        rejections.append(
            Rejection(
                code="not_an_episode",
                message="Release is not a TV episode or season",
            )
        )

    # 2. Multi-season packs
    if parsed.full_series or len(parsed.seasons) > 1:
        rejections.append(
            Rejection(
                code="multi_season_pack",
                message="Multi-season packs are not supported yet",
            )
        )

    # 3. Daily series vs standard S/E
    if series_type == "daily" and parsed.air_date is not None:
        covered = [
            ep
            for ep in episodes
            if ep.air_date is not None and ep.air_date == parsed.air_date
        ]
        if not covered:
            rejections.append(
                Rejection(
                    code="unknown_episode",
                    message=f"No episode aired on {parsed.air_date}",
                )
            )
        else:
            # Daily scope: check season and episode
            for ep in covered:
                if ep.season_number != scope.season:
                    rejections.append(
                        Rejection(
                            code="wrong_season",
                            message=(
                                f"Release is season {ep.season_number}, "
                                f"searching season {scope.season}"
                            ),
                        )
                    )
                    break
            if scope.episode is not None and not any(
                ep.episode_number == scope.episode for ep in covered
            ):
                first_ep = covered[0]
                from_pad = f"S{first_ep.season_number:02d}E{first_ep.episode_number:02d}"
                to_pad = f"S{scope.season:02d}E{scope.episode:02d}"
                rejections.append(
                    Rejection(
                        code="wrong_episode",
                        message=f"Release is {from_pad}, searching {to_pad}",
                    )
                )
        matched = covered
        is_season_pack = False
    else:
        # Standard: check season match
        if parsed.season is not None and parsed.season != scope.season:
            rejections.append(
                Rejection(
                    code="wrong_season",
                    message=f"Release is season {parsed.season}, searching season {scope.season}",
                )
            )

        if parsed.season_pack:
            # 4. Season pack
            covered = [
                ep
                for ep in episodes
                if ep.season_number == parsed.season
            ]
            if scope.episode is not None:
                rejections.append(
                    Rejection(
                        code="season_pack",
                        message="Season pack, searching for one episode",
                    )
                )
            matched = covered
            is_season_pack = True
            if not matched:
                rejections.append(
                    Rejection(
                        code="unknown_episode",
                        message=f"Season {parsed.season} is not in the episode list",
                    )
                )
        elif parsed.episodes:
            # 5. Episode release
            matched = [
                ep
                for ep in episodes
                if ep.season_number == parsed.season
                and ep.episode_number in parsed.episodes
            ]
            for ep_no in parsed.episodes:
                if not any(
                    ep.episode_number == ep_no and ep.season_number == parsed.season
                    for ep in episodes
                ):
                    padded = f"S{parsed.season:02d}E{ep_no:02d}"
                    rejections.append(
                        Rejection(
                            code="unknown_episode",
                            message=f"{padded} is not in the episode list",
                        )
                    )
            if scope.episode is not None and scope.episode not in parsed.episodes:
                first_ep = min(parsed.episodes)
                from_pad = f"S{parsed.season:02d}E{first_ep:02d}"
                to_pad = f"S{scope.season:02d}E{scope.episode:02d}"
                rejections.append(
                    Rejection(
                        code="wrong_episode",
                        message=f"Release is {from_pad}, searching {to_pad}",
                    )
                )
            matched = matched
            is_season_pack = False
        else:
            # No episodes or season_pack info — treat as episode release with nothing
            if parsed.air_date is not None:
                rejections.append(
                    Rejection(
                        code="not_an_episode",
                        message="Dated release for a standard series",
                    )
                )
            matched = []
            is_season_pack = False

    # Safety net: empty match with no rejections
    if not matched and not rejections:
        rejections.append(
            Rejection(
                code="unknown_episode",
                message="Release does not match any episode",
            )
        )

    # 6. Monitoring
    if is_season_pack:
        if not any(ep.monitored for ep in matched):
            rejections.append(
                Rejection(
                    code="not_monitored",
                    message=f"No monitored episodes in season {parsed.season}",
                )
            )
    else:
        for ep in matched:
            if not ep.monitored:
                padded = f"S{ep.season_number:02d}E{ep.episode_number:02d}"
                rejections.append(
                    Rejection(
                        code="not_monitored",
                        message=f"{padded} is not monitored",
                    )
                )
                break

    # 7. Aired
    if is_season_pack:
        for ep in matched:
            if ep.air_date is None or ep.air_date > today:
                rejections.append(
                    Rejection(
                        code="not_aired",
                        message=f"Season {parsed.season} has not finished airing",
                    )
                )
                break
    else:
        for ep in matched:
            if ep.air_date is None or ep.air_date > today:
                padded = f"S{ep.season_number:02d}E{ep.episode_number:02d}"
                rejections.append(
                    Rejection(
                        code="not_aired",
                        message=f"{padded} has not aired yet",
                    )
                )
                break

    return EpisodeMatch(
        episodes=sorted(matched, key=lambda e: (e.season_number, e.episode_number)),
        rejections=rejections,
        is_season_pack=is_season_pack,
    )
