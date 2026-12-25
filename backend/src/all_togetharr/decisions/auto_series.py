"""Automatic episode search for series titles.

Functions:

- ``wanted_episodes`` / ``wanted_scopes`` – compute which episodes need
  searching and how to scope each search.
- ``auto_search_scope`` – search and greedily grab releases for a single
  episode or season scope.
- ``queue_series_searches`` – enqueue one job per wanted scope.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import (
    Episode,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.auto import (
    _ACTIVE_STATES,
    SEARCH_SPACING,
    _delay_blocks,
    _queue_delayed_recheck,
)
from all_togetharr.decisions.cutoff import meets_cutoff
from all_togetharr.decisions.episode_match import SearchScope
from all_togetharr.decisions.models import Release
from all_togetharr.decisions.search import (
    NoQualityProfileError,
    _get_profile,
    search_title,
)
from all_togetharr.downloads.fetch import FetchedRelease, ReleaseFetchError
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import TorznabClient
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretBox

logger = logging.getLogger(__name__)

AUTO_SEARCH_EPISODES_JOB = "auto_search_episodes"
AUTO_SEARCH_SERIES_JOB = "auto_search_series"


# ---------------------------------------------------------------------------
# Wanted episodes / scopes
# ---------------------------------------------------------------------------


def wanted_episodes(
    db: Session, title: Title, today: date | None = None
) -> list[Episode]:
    """Return monitored episodes that need searching.

    Only applies to SERIES.  Returns empty for movies, REQUESTED titles,
    or when the title is unmonitored.
    """
    if title.type is not TitleType.SERIES:
        return []
    if not title.monitored:
        return []
    if title.status == TitleStatus.REQUESTED:
        return []

    if today is None:
        today = datetime.now(UTC).date()

    # Load episodes and episode IDs linked to active downloads.
    episodes = db.scalars(
        select(Episode).where(Episode.title_id == title.id)
    ).all()

    active_ep_ids = {
        r[0]
        for r in db.execute(
            select(DownloadEpisode.episode_id)
            .join(Download, Download.id == DownloadEpisode.download_id)
            .where(
                Download.title_id == title.id,
                Download.state.in_(_ACTIVE_STATES),
            )
        ).all()
    }

    wanted: list[Episode] = []
    for ep in episodes:
        if not ep.monitored:
            continue
        if ep.air_date is None:
            continue
        if ep.air_date > today:
            continue
        if ep.file_id is not None:
            continue
        if ep.id in active_ep_ids:
            continue
        wanted.append(ep)

    wanted.sort(key=lambda e: (e.season_number, e.episode_number))
    return wanted


def upgradable_episodes(
    db: Session, title: Title, today: date | None = None
) -> list[Episode]:
    """Return monitored episodes with below-cutoff files.

    Same series rules as ``wanted_episodes`` (SERIES, monitored, not
    REQUESTED); episodes that are monitored, aired (air_date <= today),
    have a file with a non-null quality that does not meet cutoff for the
    series' profile, and have no active download.
    Sorted by (season, episode). Loads episodes with their file in one query.
    """
    if title.type is not TitleType.SERIES:
        return []
    if not title.monitored:
        return []
    if title.status == TitleStatus.REQUESTED:
        return []

    if today is None:
        today = datetime.now(UTC).date()

    try:
        profile = _get_profile(db, title)
    except NoQualityProfileError:
        return []

    episodes = db.scalars(
        select(Episode).where(Episode.title_id == title.id)
    ).all()

    active_ep_ids = {
        r[0]
        for r in db.execute(
            select(DownloadEpisode.episode_id)
            .join(Download, Download.id == DownloadEpisode.download_id)
            .where(
                Download.title_id == title.id,
                Download.state.in_(_ACTIVE_STATES),
            )
        ).all()
    }

    upgradable: list[Episode] = []
    for ep in episodes:
        if not ep.monitored:
            continue
        if ep.air_date is None:
            continue
        if ep.air_date > today:
            continue
        if ep.file_id is None:
            continue
        if ep.id in active_ep_ids:
            continue
        if ep.file is None or ep.file.quality is None:
            continue
        if meets_cutoff(ep.file.quality, ep.file.custom_format_score, profile):
            continue
        upgradable.append(ep)

    upgradable.sort(key=lambda e: (e.season_number, e.episode_number))
    return upgradable


def wanted_scopes(
    db: Session, title: Title, today: date | None = None
) -> list[SearchScope]:
    """Return search scopes for every wanted episode/season.

    For each season with wanted episodes:
    - One ``SearchScope(season, None)`` when the series is not daily, the
      season is not 0, and ALL monitored episodes of that season are wanted.
    - Otherwise one scope per wanted episode.
    """
    episodes = wanted_episodes(db, title, today)
    if not episodes:
        return []

    # Group episodes by season.
    seasons: dict[int, list[Episode]] = {}
    for ep in episodes:
        seasons.setdefault(ep.season_number, []).append(ep)

    all_title_episodes = db.scalars(
        select(Episode).where(
            Episode.title_id == title.id,
            Episode.monitored.is_(True),
        )
    ).all()

    # Build monitored-episodes-per-season for pack check.
    monitored_by_season: dict[int, list[Episode]] = {}
    for ep in all_title_episodes:
        monitored_by_season.setdefault(ep.season_number, []).append(ep)

    scopes: list[SearchScope] = []
    for season_num in sorted(seasons):
        season_wanted = seasons[season_num]
        monitored_eps = monitored_by_season.get(season_num, [])

        # Season pack scope: non-zero season, not daily, all monitored aired.
        if (
            season_num != 0
            and title.series_type != "daily"
            and len(season_wanted) == len(monitored_eps)
        ):
            # Verify all monitored episodes of this season are wanted
            # (i.e. they have air_date <= today and no file/active download).
            # Since wanted_episodes already filters these, if the count matches
            # they're all wanted.
            scopes.append(SearchScope(season_num, None))
        else:
            for ep in season_wanted:
                scopes.append(SearchScope(ep.season_number, ep.episode_number))

    return scopes


# ---------------------------------------------------------------------------
# auto_search_scope
# ---------------------------------------------------------------------------


def auto_search_scope(
    db: Session,
    title_id: int,
    season: int,
    episode: int | None,
    *,
    secret_box: SecretBox,
    torznab_factory: Callable[[str, str], TorznabClient],
    cardigann_factory: Callable | None = None,
    client_factory: Callable | None = None,
    fetcher: Callable[[str], FetchedRelease] | None = None,
    recheck: bool = False,
    upgrade: bool = False,
    now: datetime | None = None,
) -> str:
    """Search and grab for a single episode or season scope.

    Returns one of: ``"skipped"``, ``"no_results"``, ``"delayed"``,
    ``"grabbed"``, ``"fetch_failed"``.

    Commits before each network step (search, each grab attempt) and after
    each successful grab, so SQLite's write lock is never held across a
    network call.
    """
    if now is None:
        now = datetime.now(UTC)

    title = db.get(Title, title_id)
    if title is None:
        return "skipped"

    wanted = wanted_episodes(db, title, now.date())
    if upgrade:
        upgradable = upgradable_episodes(db, title, now.date())
        wanted_ids = {e.id for e in wanted}
        for ue in upgradable:
            if ue.id not in wanted_ids:
                wanted.append(ue)
    if not wanted:
        return "skipped"

    scope = SearchScope(season, episode)

    # Determine scope episodes.
    if scope.episode is not None:
        scope_ep_ids = {
            e.id for e in wanted
            if e.season_number == season and e.episode_number == episode
        }
    else:
        scope_ep_ids = {e.id for e in wanted if e.season_number == season}

    if not scope_ep_ids:
        return "skipped"

    # Commit before the search network call so the write lock is not held.
    db.commit()

    # Search unless recheck.
    if not recheck:
        search_title(
            db,
            title,
            secret_box=secret_box,
            torznab_factory=torznab_factory,
            cardigann_factory=cardigann_factory,
            refresh=True,
            scope=scope,
        )
        # Commit any writes from the search before the grab loop starts.
        db.commit()

    # Check indexers.
    if db.query(Indexer).filter(Indexer.enabled.is_(True)).first() is None:
        return "no_results"

    # Candidates: accepted releases whose episode_ids are non-empty,
    # all ids are wanted episodes, and at least one is a scope episode.
    all_accepted = (
        db.query(Release)
        .filter(Release.title_id == title.id, Release.accepted.is_(True))
        .all()
    )
    wanted_ids = {e.id for e in wanted}
    candidates = []
    for r in all_accepted:
        eids = r.episode_ids
        if not eids:
            continue
        if not all(eid in wanted_ids for eid in eids):
            continue
        if not any(eid in scope_ep_ids for eid in eids):
            continue
        candidates.append(r)

    if not candidates:
        return "no_results"

    # Order: score desc, format_score desc, seeders desc nulls last, id.
    candidates.sort(
        key=lambda r: (
            -r.score,
            -r.format_score,
            -(r.seeders if r.seeders is not None else 0),
            r.id,
        )
    )

    # Delay check on candidates.
    if _delay_blocks(db, title, candidates, now, age_pool=candidates):
        payload: dict = {
            "title_id": title_id,
            "season": season,
            "episode": episode,
            "recheck": True,
        }
        if upgrade:
            payload["upgrade"] = True
        return _queue_delayed_recheck(
            db,
            AUTO_SEARCH_EPISODES_JOB,
            payload,
            now,
        )

    # --- Grab loop ---
    grabbed: set[int] = set()  # episode IDs grabbed so far in this call
    grab_scope = scope.episode is not None
    fetch_failures = 0
    MAX_FETCH_FAILURES = 3

    for candidate in candidates:
        cand_ep_ids = set(candidate.episode_ids or [])

        # Skip if any episode ids overlap already grabbed in this call.
        if cand_ep_ids & grabbed:
            continue

        try:
            result = grab_release(
                db,
                candidate,
                user=None,
                override=False,
                secret_box=secret_box,
                client_factory=client_factory,
                fetcher=fetcher,
                cardigann_factory=cardigann_factory,
            )
        except ReleaseFetchError as exc:
            logger.error(
                "Auto series: could not fetch release %r for title %s: %s",
                candidate.name,
                title_id,
                exc,
            )
            fetch_failures += 1
            # Commit the failed-fetch IndexerEvent before the next attempt's
            # network call.
            db.commit()
            if fetch_failures >= MAX_FETCH_FAILURES:
                break
            continue
        except GrabConflict:
            # Skip this candidate, try next.
            continue

        # Record grabbed episode IDs.
        linked = db.scalars(
            select(DownloadEpisode).where(
                DownloadEpisode.download_id == result.id
            )
        ).all()
        for de in linked:
            grabbed.add(de.episode_id)

        # Commit this grab's writes before the next candidate's network call.
        db.commit()

        if grab_scope:
            # Episode scope: stop after first successful grab.
            return "grabbed"

    # Season scope: check if all scope episodes are covered.
    uncovered = scope_ep_ids - grabbed
    if uncovered:
        # Load existing pending jobs and filter in Python.
        pending_jobs = db.query(Job).filter(
            Job.name == AUTO_SEARCH_EPISODES_JOB,
            Job.status == JobStatus.PENDING,
        ).all()
        busy_keys = {
            (j.payload.get("title_id"), j.payload.get("season"), j.payload.get("episode"))
            for j in pending_jobs
        }
        # Queue fallback jobs for uncovered episodes, spaced by SEARCH_SPACING.
        for i, ep_id in enumerate(sorted(uncovered), 1):
            ep = db.get(Episode, ep_id)
            if ep is not None:
                run_at = now + (i * SEARCH_SPACING)
                if run_at.tzinfo is None:
                    run_at = run_at.replace(tzinfo=UTC)
                ep_key = (title_id, ep.season_number, ep.episode_number)
                if ep_key not in busy_keys:
                    enqueue(
                        db,
                        AUTO_SEARCH_EPISODES_JOB,
                        {
                            "title_id": title_id,
                            "season": ep.season_number,
                            "episode": ep.episode_number,
                        },
                        run_at=run_at,
                        max_attempts=3,
                    )

    if grabbed:
        return "grabbed"
    if fetch_failures > 0:
        return "fetch_failed"
    return "no_results"


# ---------------------------------------------------------------------------
# queue_series_searches
# ---------------------------------------------------------------------------


def queue_series_searches(
    db: Session,
    title: Title,
    *,
    now: datetime | None = None,
    spacing: timedelta = SEARCH_SPACING,
    start: int = 0,
) -> int:
    """Enqueue one ``auto_search_episodes`` job per wanted scope.

    Skips scopes that already have a PENDING or RUNNING job with the same
    ``(title_id, season, episode)``.  Returns the number queued.
    """
    if now is None:
        now = datetime.now(UTC)

    scopes = wanted_scopes(db, title, now.date())
    if not scopes:
        return 0

    # Check busy jobs.
    busy = (
        db.query(Job)
        .filter(
            Job.name == AUTO_SEARCH_EPISODES_JOB,
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    )
    busy_keys = {
        (j.payload.get("title_id"), j.payload.get("season"), j.payload.get("episode"))
        for j in busy
    }

    queued = 0
    for i, scope in enumerate(scopes):
        key = (title.id, scope.season, scope.episode)
        if key in busy_keys:
            continue
        run_at = now + (start + i) * spacing
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=UTC)
        enqueue(
            db,
            AUTO_SEARCH_EPISODES_JOB,
            {
                "title_id": title.id,
                "season": scope.season,
                "episode": scope.episode,
            },
            run_at=run_at,
            max_attempts=3,
        )
        queued += 1

    return queued



