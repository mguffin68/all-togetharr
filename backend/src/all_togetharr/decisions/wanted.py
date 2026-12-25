"""Wanted episodes logic for listing and searching missing episodes.

Functions:

- ``list_wanted_episodes`` – SQL query that lists missing episodes
  across all series with a downloading flag.
- ``queue_episode_searches`` – enqueue ``auto_search_episodes`` jobs
  for a set of episode ids, grouping by series and respecting the
  same scope rules as ``wanted_scopes``.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, MediaFile, Title, TitleStatus, TitleType
from all_togetharr.decisions.auto import _ACTIVE_STATES, SEARCH_SPACING, _is_eligible
from all_togetharr.decisions.auto_series import (
    AUTO_SEARCH_EPISODES_JOB,
    wanted_episodes,
    wanted_scopes,
)
from all_togetharr.decisions.cutoff import meets_cutoff
from all_togetharr.decisions.search import NoQualityProfileError, _get_existing_file, _get_profile
from all_togetharr.downloads.episodes import episode_label
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue

if TYPE_CHECKING:
    from collections.abc import Sequence

logger = logging.getLogger(__name__)


def _active_download_ep_ids(
    db: Session, episode_ids: Sequence[int]
) -> set[int]:
    """Return episode ids that have an active download for the given ids."""
    if not episode_ids:
        return set()
    rows = db.execute(
        select(DownloadEpisode.episode_id)
        .join(Download, Download.id == DownloadEpisode.download_id)
        .where(
            DownloadEpisode.episode_id.in_(episode_ids),
            Download.state.in_(_ACTIVE_STATES),
        )
    ).all()
    return {r[0] for r in rows}


def _active_download_title_ids(
    db: Session, title_ids: Sequence[int]
) -> set[int]:
    """Return title ids that have an active download for the given ids."""
    if not title_ids:
        return set()
    rows = db.execute(
        select(Download.title_id)
        .where(
            Download.title_id.in_(title_ids),
            Download.state.in_(_ACTIVE_STATES),
        )
    ).all()
    return {r[0] for r in rows}


# Reusable subquery for eligible series.
_eligible_series_q = (
    select(Title.id)
    .where(
        Title.type == TitleType.SERIES,
        Title.monitored.is_(True),
        Title.status != TitleStatus.REQUESTED,
    )
)


def list_wanted_episodes(
    db: Session,
    page: int = 1,
    page_size: int = 50,
    *,
    now: datetime | None = None,
) -> tuple[list[dict], int]:
    """List missing episodes across all series in one SQL query.

    An episode is listed when:
    - its series is a SERIES, is monitored and is not REQUESTED,
    - the episode is monitored, has an air_date <= today (UTC),
      and has file_id None.

    Episodes with an active download ARE listed, with ``downloading: true``.

    Returns ``(items, total)`` where each item has the required fields.
    """
    if now is None:
        now = datetime.now(UTC)
    today = now.date()

    eligible_series = _eligible_series_q.scalar_subquery()

    # Main query: episodes matching the wanted criteria.
    stmt = (
        select(
            Episode.id,
            Episode.title_id,
            Title.name.label("series_name"),
            Episode.season_number,
            Episode.episode_number,
            Episode.name.label("ep_name"),
            Episode.air_date,
        )
        .join(Title, Title.id == Episode.title_id)
        .where(
            Episode.title_id.in_(eligible_series),
            Episode.monitored.is_(True),
            Episode.air_date <= today,
            Episode.file_id.is_(None),
        )
        .order_by(
            Episode.air_date.desc(),
            func.lower(Title.name),
            Episode.season_number,
            Episode.episode_number,
            Episode.id,
        )
        .limit(page_size)
        .offset((page - 1) * page_size)
    )

    rows = db.execute(stmt).mappings().all()

    # Count query.
    count_stmt = (
        select(func.count())
        .select_from(Episode)
        .where(
            Episode.title_id.in_(_eligible_series_q),
            Episode.monitored.is_(True),
            Episode.air_date <= today,
            Episode.file_id.is_(None),
        )
    )
    total = db.scalar(count_stmt) or 0

    # Downloading flag: one extra query for page's episode ids.
    ep_ids = [r["id"] for r in rows]
    active_ep_ids = _active_download_ep_ids(db, ep_ids)

    items = []
    for r in rows:
        label = episode_label([r], False)
        items.append({
            "episode_id": r["id"],
            "title_id": r["title_id"],
            "series_name": r["series_name"],
            "season_number": r["season_number"],
            "episode_number": r["episode_number"],
            "label": label,
            "name": r["ep_name"],
            "air_date": r["air_date"].isoformat() if r["air_date"] else None,
            "downloading": r["id"] in active_ep_ids,
        })

    return items, total


def queue_episode_searches(
    db: Session,
    episode_ids: list[int],
    *,
    now: datetime | None = None,
    start: int = 0,
) -> int:
    """Enqueue ``auto_search_episodes`` jobs for a set of episode ids.

    Groups episodes by series, then for each series iterates over
    ``wanted_scopes(db, title, today)``:

    - season scope ``(s, None)``: queue it when every wanted episode of
      season s is selected; otherwise queue ``(s, e)`` for each selected
      wanted episode of season s.
    - episode scope ``(s, e)``: queue it when that episode is selected.

    Dedupes against PENDING/RUNNING ``auto_search_episodes`` jobs on
    ``(title_id, season, episode)``.

    Returns the number of jobs queued.
    """
    if now is None:
        now = datetime.now(UTC)

    if not episode_ids:
        return 0

    # Get episodes to find their title_id.
    episodes = db.scalars(
        select(Episode).where(Episode.id.in_(episode_ids))
    ).all()

    # Group by title_id.
    eps_by_title: dict[int, list[Episode]] = defaultdict(list)
    for ep in episodes:
        eps_by_title[ep.title_id].append(ep)

    # Active download ids for filtering.
    active_ep_ids = _active_download_ep_ids(db, episode_ids)
    selected_ids = set(episode_ids)

    # Dedupe against existing busy jobs.
    busy = (
        db.query(Job)
        .filter(
            Job.name == AUTO_SEARCH_EPISODES_JOB,
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    )
    busy_keys: set[tuple[int, int | None, int | None]] = set()
    for j in busy:
        busy_keys.add((
            j.payload.get("title_id"),
            j.payload.get("season"),
            j.payload.get("episode"),
        ))

    queued = 0
    for title_id in sorted(eps_by_title):
        title = db.get(Title, title_id)
        if title is None or title.type != TitleType.SERIES:
            continue

        # Get all wanted episodes for this series.
        all_wanted = wanted_episodes(db, title, now.date())
        wanted_ids = {e.id for e in all_wanted}

        # Build wanted episodes by season.
        wanted_by_season: dict[int, set[int]] = defaultdict(set)
        for ep in all_wanted:
            wanted_by_season[ep.season_number].add(ep.id)

        # Iterate over wanted_scopes to determine what to queue.
        scopes = wanted_scopes(db, title, now.date())
        for scope in scopes:
            if scope.episode is None:
                # Season scope (s, None): queue when every wanted episode
                # of season s is selected AND none have a file/download.
                wanted_ep_ids = wanted_by_season.get(scope.season, set())
                if wanted_ep_ids and wanted_ep_ids.issubset(selected_ids):
                    key = (title_id, scope.season, None)
                    if key not in busy_keys:
                        busy_keys.add(key)
                        run_at = now + (start + queued) * SEARCH_SPACING
                        if run_at.tzinfo is None:
                            run_at = run_at.replace(tzinfo=UTC)
                        enqueue(
                            db,
                            AUTO_SEARCH_EPISODES_JOB,
                            {
                                "title_id": title_id,
                                "season": scope.season,
                                "episode": None,
                            },
                            run_at=run_at,
                            max_attempts=3,
                        )
                        queued += 1
                else:
                    # Not all wanted episodes selected -> queue individual
                    # episode scopes for selected ones.
                    for ep in eps_by_title.get(title_id, []):
                        if (ep.season_number == scope.season
                                and ep.id in selected_ids
                                and ep.id in wanted_ids
                                and ep.id not in active_ep_ids):
                            key = (title_id, scope.season, ep.episode_number)
                            if key not in busy_keys:
                                busy_keys.add(key)
                                run_at = now + (start + queued) * SEARCH_SPACING
                                if run_at.tzinfo is None:
                                    run_at = run_at.replace(tzinfo=UTC)
                                enqueue(
                                    db,
                                    AUTO_SEARCH_EPISODES_JOB,
                                    {
                                        "title_id": title_id,
                                        "season": scope.season,
                                        "episode": ep.episode_number,
                                    },
                                    run_at=run_at,
                                    max_attempts=3,
                                )
                                queued += 1
            else:
                # Episode scope (s, e): queue when that episode is selected.
                ep_id = None
                for ep in eps_by_title.get(title_id, []):
                    if ep.season_number == scope.season and ep.episode_number == scope.episode:
                        ep_id = ep.id
                        break
                if ep_id is not None and ep_id in selected_ids:
                    if ep_id not in wanted_ids:
                        continue
                    if ep_id in active_ep_ids:
                        continue
                    key = (title_id, scope.season, scope.episode)
                    if key not in busy_keys:
                        busy_keys.add(key)
                        run_at = now + (start + queued) * SEARCH_SPACING
                        if run_at.tzinfo is None:
                            run_at = run_at.replace(tzinfo=UTC)
                        enqueue(
                            db,
                            AUTO_SEARCH_EPISODES_JOB,
                            {
                                "title_id": title_id,
                                "season": scope.season,
                                "episode": scope.episode,
                            },
                            run_at=run_at,
                            max_attempts=3,
                        )
                        queued += 1

    return queued


def queue_upgrade_searches(
    db: Session,
    episode_ids: list[int],
    *,
    now: datetime | None = None,
    start: int = 0,
) -> int:
    """Enqueue ``auto_search_episodes`` upgrade jobs for below-cutoff episodes.

    Only queues jobs for episodes that are in ``upgradable_episodes``.
    One job per episode (no season-pack jobs for upgrades).

    Dedupes against PENDING/RUNNING ``auto_search_episodes`` jobs on
    ``(title_id, season, episode)``.

    Returns the number of jobs queued.
    """
    from all_togetharr.decisions.auto_series import upgradable_episodes

    if now is None:
        now = datetime.now(UTC)

    if not episode_ids:
        return 0

    # Get episodes to find their title_id.
    episodes = db.scalars(
        select(Episode).where(Episode.id.in_(episode_ids))
    ).all()

    # Group by title_id.
    eps_by_title: dict[int, list[Episode]] = defaultdict(list)
    for ep in episodes:
        eps_by_title[ep.title_id].append(ep)

    # Dedupe against existing busy jobs.
    busy = (
        db.query(Job)
        .filter(
            Job.name == AUTO_SEARCH_EPISODES_JOB,
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    )
    busy_keys: set[tuple[int, int | None, int | None]] = set()
    for j in busy:
        busy_keys.add((
            j.payload.get("title_id"),
            j.payload.get("season"),
            j.payload.get("episode"),
        ))

    queued = 0
    for title_id in sorted(eps_by_title):
        title = db.get(Title, title_id)
        if title is None or title.type != TitleType.SERIES:
            continue

        # Get upgradable episodes for this series.
        upgradable = upgradable_episodes(db, title, now.date())
        upgradable_ids = {e.id for e in upgradable}

        for ep in eps_by_title.get(title_id, []):
            if ep.id not in upgradable_ids:
                continue
            key = (title_id, ep.season_number, ep.episode_number)
            if key not in busy_keys:
                busy_keys.add(key)
                run_at = now + (start + queued) * SEARCH_SPACING
                if run_at.tzinfo is None:
                    run_at = run_at.replace(tzinfo=UTC)
                enqueue(
                    db,
                    AUTO_SEARCH_EPISODES_JOB,
                    {
                        "title_id": title_id,
                        "season": ep.season_number,
                        "episode": ep.episode_number,
                        "upgrade": True,
                    },
                    run_at=run_at,
                    max_attempts=3,
                )
                queued += 1

    return queued


def queue_movie_searches(
    db: Session,
    movie_ids: list[int],
    *,
    now: datetime | None = None,
    start: int = 0,
    upgrade: bool = False,
) -> int:
    """Enqueue ``auto_search_title`` jobs for a set of movie ids.

    Dedupes against PENDING/RUNNING ``auto_search_title`` jobs by title_id.
    Uses ``_is_eligible(..., upgrade=upgrade)`` to filter.
    Payload gets ``"upgrade": True`` only when upgrade is True.

    Returns the number of jobs queued.
    """
    if now is None:
        now = datetime.now(UTC)

    if not movie_ids:
        return 0

    # Dedupe against existing busy jobs.
    busy = (
        db.query(Job)
        .filter(
            Job.name == "auto_search_title",
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    )
    busy_ids: set[int] = set()
    for j in busy:
        busy_ids.add(j.payload.get("title_id"))

    queued = 0
    for movie_id in movie_ids:
        if movie_id in busy_ids:
            continue
        title = db.get(Title, movie_id)
        if title is None or title.type != TitleType.MOVIE:
            continue
        if not _is_eligible(db, title, now.date(), upgrade=upgrade):
            continue
        run_at = now + (start + queued) * SEARCH_SPACING
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=UTC)
        payload: dict = {"title_id": title.id}
        if upgrade:
            payload["upgrade"] = True
        enqueue(
            db,
            "auto_search_title",
            payload,
            run_at=run_at,
            max_attempts=3,
        )
        busy_ids.add(title.id)
        queued += 1

    return queued


def cutoff_unmet_items(
    db: Session,
    type: str,
    *,
    now: datetime | None = None,
) -> list[dict]:
    """Return the full filtered list of cutoff-unmet items.

    For *type* ``"movie"``, returns monitored, non-REQUESTED movies that
    have a media file but do not meet the quality-profile cutoff.

    For *type* ``"episode"``, returns episodes that have a file but the
    file does not meet the series' quality-profile cutoff.

    Returns the full list (no pagination).
    """
    if now is None:
        now = datetime.now(UTC)
    today = now.date()

    if type == "movie":
        return _cutoff_unmet_movies(db, today)

    if type == "episode":
        return _cutoff_unmet_episodes(db, today)

    raise ValueError(f"Unknown type: {type!r}")


def _cutoff_unmet_movies(db: Session, today) -> list[dict]:
    """Movie variant of cutoff_unmet_items."""
    stmt = (
        select(
            Title.id,
            Title.name,
            Title.year,
            Title.quality_profile_id,
            MediaFile.quality,
            MediaFile.custom_format_score,
        )
        .join(MediaFile, Title.id == MediaFile.title_id)
        .where(
            Title.type == TitleType.MOVIE,
            Title.monitored.is_(True),
            Title.status != TitleStatus.REQUESTED,
            MediaFile.quality.isnot(None),
        )
        .order_by(func.lower(Title.name), Title.id)
    )

    rows = db.execute(stmt).mappings().all()

    # Collect unique title ids and load all Title objects in one query.
    title_ids = sorted({r["id"] for r in rows})
    titles_map = {
        t.id: t
        for t in db.scalars(
            select(Title).where(Title.id.in_(title_ids))
        ).all()
    }

    # Active downloads for all movie title ids.
    active_movie_ids = _active_download_title_ids(db, title_ids)

    # Filter in Python, caching profiles by quality_profile_id.
    profile_cache: dict[int | None, object] = {}
    unmet: list[dict] = []

    # Group rows by title to pick the best file.
    title_best: dict[int, object] = {}
    for r in rows:
        tid = r["id"]
        if tid not in title_best:
            title_best[tid] = r

    for title_id, r in title_best.items():
        title = titles_map.get(title_id)
        if title is None:
            continue

        profile_key = title.quality_profile_id
        if profile_key not in profile_cache:
            try:
                profile_cache[profile_key] = _get_profile(db, title)
            except NoQualityProfileError:
                continue
        profile = profile_cache[profile_key]

        # Use the best file for this title.
        existing_file = _get_existing_file(db, titles_map[title_id])
        if existing_file is None or existing_file.quality is None:
            continue

        if meets_cutoff(existing_file.quality, existing_file.custom_format_score, profile):
            continue

        unmet.append({
            "title_id": title_id,
            "name": r["name"],
            "year": r["year"],
            "quality": existing_file.quality,
            "format_score": existing_file.custom_format_score,
            "cutoff": profile.cutoff,
            "downloading": title_id in active_movie_ids,
        })

    return unmet


def _cutoff_unmet_episodes(db: Session, today) -> list[dict]:
    """Episode variant of cutoff_unmet_items."""
    eligible_series_subq = _eligible_series_q.scalar_subquery()

    # Load all candidate rows (no limit/offset) so pagination works on
    # the filtered result set.
    stmt = (
        select(
            Episode.id,
            Episode.title_id,
            Title.name.label("series_name"),
            Episode.season_number,
            Episode.episode_number,
            Episode.name.label("ep_name"),
            Episode.air_date,
            MediaFile.quality,
            MediaFile.custom_format_score,
        )
        .join(Title, Title.id == Episode.title_id)
        .join(MediaFile, MediaFile.id == Episode.file_id)
        .where(
            Episode.title_id.in_(eligible_series_subq),
            Episode.monitored.is_(True),
            Episode.air_date <= today,
            Episode.file_id.isnot(None),
            MediaFile.quality.isnot(None),
        )
        .order_by(
            Episode.air_date.desc(),
            func.lower(Title.name),
            Episode.season_number,
            Episode.episode_number,
            Episode.id,
        )
    )

    rows = db.execute(stmt).mappings().all()

    # Collect unique series ids and load all Title objects in one query.
    series_ids = sorted({r["title_id"] for r in rows})
    series_map = {
        t.id: t
        for t in db.scalars(select(Title).where(Title.id.in_(series_ids))).all()
    }

    # Active downloads for all episode ids.
    ep_ids = [r["id"] for r in rows]
    active_ep_ids = _active_download_ep_ids(db, ep_ids)

    # Filter in Python, caching profiles by quality_profile_id.
    profile_cache: dict[int | None, object] = {}
    unmet: list[dict] = []

    for r in rows:
        title_id = r["title_id"]
        series = series_map.get(title_id)
        if series is None:
            continue

        profile_key = series.quality_profile_id
        if profile_key not in profile_cache:
            try:
                profile_cache[profile_key] = _get_profile(db, series)
            except NoQualityProfileError:
                continue
        profile = profile_cache[profile_key]

        quality = r["quality"]
        format_score = r["custom_format_score"]

        if meets_cutoff(quality, format_score, profile):
            continue

        label = episode_label([r], False)
        unmet.append({
            "episode_id": r["id"],
            "title_id": title_id,
            "series_name": r["series_name"],
            "season_number": r["season_number"],
            "episode_number": r["episode_number"],
            "label": label,
            "name": r["ep_name"],
            "air_date": r["air_date"].isoformat() if r["air_date"] else None,
            "downloading": r["id"] in active_ep_ids,
            "quality": quality,
            "format_score": format_score,
            "cutoff": profile.cutoff,
        })

    return unmet


def list_cutoff_unmet(
    db: Session,
    type: str,
    page: int = 1,
    page_size: int = 50,
    *,
    now: datetime | None = None,
) -> tuple[list[dict], int]:
    """List titles/episodes whose existing files do not meet cutoff.

    For *type* ``"movie"``, returns monitored, non-REQUESTED movies that
    have a media file but do not meet the quality-profile cutoff.

    For *type* ``"episode"``, returns episodes that have a file but the
    file does not meet the series' quality-profile cutoff.

    Returns ``(items, total)`` where *total* is the count of filtered
    (pre-paginated) items.
    """
    if now is None:
        now = datetime.now(UTC)
    today = now.date()

    if type == "movie":
        return _list_cutoff_unmet_movies(db, page, page_size, today)

    if type == "episode":
        return _list_cutoff_unmet_episodes(db, page, page_size, today)

    raise ValueError(f"Unknown type: {type!r}")


def _list_cutoff_unmet_movies(
    db: Session,
    page: int,
    page_size: int,
    today,
) -> tuple[list[dict], int]:
    """Movie variant of list_cutoff_unmet."""
    unmet = _cutoff_unmet_movies(db, today)
    total_unmet = len(unmet)
    start = (page - 1) * page_size
    end = start + page_size
    return unmet[start:end], total_unmet


def _list_cutoff_unmet_episodes(
    db: Session,
    page: int,
    page_size: int,
    today,
) -> tuple[list[dict], int]:
    """Episode variant of list_cutoff_unmet."""
    unmet = _cutoff_unmet_episodes(db, today)
    total_unmet = len(unmet)
    start = (page - 1) * page_size
    end = start + page_size
    return unmet[start:end], total_unmet
