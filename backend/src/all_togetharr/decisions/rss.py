"""RSS sync: fetch RSS feeds from enabled indexers and match releases to titles."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, Title, TitleStatus, TitleType
from all_togetharr.decisions.auto import _is_eligible, auto_search_title
from all_togetharr.decisions.auto_series import auto_search_scope, wanted_episodes
from all_togetharr.decisions.engine import normalise_title
from all_togetharr.decisions.episode_match import SearchScope, match_episodes
from all_togetharr.decisions.models import Release
from all_togetharr.decisions.parser import parse_release
from all_togetharr.decisions.search import (
    _build_release_row,
    _clean_secrets,
    _get_definitions,
    _get_existing_file,
    _get_formats,
    _get_profile,
    _get_release_profiles,
)
from all_togetharr.downloads.blocklist import list_for_title
from all_togetharr.downloads.client import DownloadClientError
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.service import check_usable, record_failure, record_success
from all_togetharr.indexers.torznab import (
    TorznabClient,
    TorznabError,
    TorznabErrorKind,
)
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger(__name__)


def rss_due(
    db: Session,
    settings_store: SettingsStore,
    now: datetime | None = None,
) -> bool:
    """Return True when an RSS sync should run.

    Not due when there are no enabled indexers that are not in backoff.
    Due when any enabled indexer that is not in backoff has
    ``last_rss_at`` set to *None* or when the oldest
    ``last_rss_at`` is at least *interval* minutes before *now* (naive
    datetimes are treated as UTC).
    """
    if now is None:
        now = datetime.now(UTC)

    # No enabled indexers not in backoff? Nothing to do.
    count = db.scalar(
        select(func.count())
        .where(Indexer.enabled.is_(True))
        .where(
            (Indexer.disabled_until.is_(None))
            | (Indexer.disabled_until <= now)
        )
    )
    if count == 0:
        return False

    # Any enabled indexer not in backoff with last_rss_at IS NULL? -> due immediately.
    null_count = db.scalar(
        select(func.count())
        .where(Indexer.enabled.is_(True))
        .where(
            (Indexer.disabled_until.is_(None))
            | (Indexer.disabled_until <= now)
        )
        .where(Indexer.last_rss_at.is_(None))
    )
    if null_count > 0:
        return True

    interval = max(settings_store.get("indexers.rss_interval_minutes"), 10)
    oldest = db.scalar(
        select(Indexer.last_rss_at)
        .where(Indexer.enabled.is_(True))
        .where(
            (Indexer.disabled_until.is_(None))
            | (Indexer.disabled_until <= now)
        )
        .where(Indexer.last_rss_at.isnot(None))
        .order_by(Indexer.last_rss_at.asc())
        .limit(1)
    )
    if oldest is None:
        return False
    if oldest.tzinfo is None:
        oldest = oldest.replace(tzinfo=UTC)
    return (now - oldest) >= timedelta(minutes=interval)


def rss_sync(
    db: Session,
    *,
    secret_box: SecretBox,
    torznab_factory: Callable[[str, str], TorznabClient],
    cardigann_factory: Callable[[Indexer], Any] | None = None,
    client_factory: Callable | None = None,
    fetcher: Callable[[str], object] | None = None,
    now: datetime | None = None,
) -> dict:
    """Sync RSS feeds from enabled indexers and match releases to titles.

    Returns a summary dict with keys:
    ``indexers``, ``failed``, ``skipped``, ``items``, ``matched``, ``grabbed``.
    """
    if now is None:
        now = datetime.now(UTC)

    # Get all approved movie titles then filter with _is_eligible.
    movie_titles = (
        db.query(Title)
        .filter(
            Title.type == TitleType.MOVIE,
            Title.monitored.is_(True),
            Title.status == TitleStatus.APPROVED,
        )
        .order_by(Title.id)
        .all()
    )

    wanted_movies: list[Title] = [t for t in movie_titles if _is_eligible(db, t)]

    # Gather series with wanted episodes
    series_titles = (
        db.query(Title)
        .filter(
            Title.type == TitleType.SERIES,
            Title.monitored.is_(True),
            Title.status != TitleStatus.REQUESTED,
        )
        .order_by(Title.id)
        .all()
    )

    wanted_series: list[Title] = []
    series_lookup: dict[str, list[Title]] = {}
    series_wanted_ids: dict[int, set[int]] = {}

    for t in series_titles:
        eps = wanted_episodes(db, t, now.date())
        if eps:
            wanted_series.append(t)
            norm = normalise_title(t.name)
            series_lookup.setdefault(norm, []).append(t)
            series_wanted_ids[t.id] = {ep.id for ep in eps}

    if not wanted_movies and not wanted_series:
        return {
            "indexers": 0, "failed": 0, "skipped": 0,
            "items": 0, "matched": 0, "grabbed": 0,
        }

    # Build lookups
    imdb_lookup: dict[str, Title] = {}
    tmdb_lookup: dict[int, Title] = {}
    name_year_lookup: dict[tuple[str, int | None], list[Title]] = {}

    for t in wanted_movies:
        if t.imdb_id:
            imdb_lookup[t.imdb_id] = t
        if t.tmdb_id is not None:
            tmdb_lookup[t.tmdb_id] = t
        key = (normalise_title(t.name), t.year)
        if key not in name_year_lookup:
            name_year_lookup[key] = []
        name_year_lookup[key].append(t)

    # Get enabled indexers ordered by priority then name
    kind_filter = (
        (Indexer.kind == "torznab")
        | ((Indexer.kind == "cardigann") & Indexer.supports_rss.is_(True))
        if cardigann_factory is not None
        else Indexer.kind == "torznab"
    )
    indexers = (
        db.query(Indexer)
        .filter(Indexer.enabled.is_(True))
        .filter(kind_filter)
        .order_by(Indexer.priority, Indexer.name)
        .all()
    )

    # Load shared data once
    definitions = _get_definitions(db)
    formats = _get_formats(db)
    release_profiles = _get_release_profiles(db)

    # Cache per-title profile, existing_file, blocklist_entries
    profile_cache: dict[int, object] = {}
    existing_file_cache: dict[int, object] = {}
    blocklist_cache: dict[int, list] = {}

    # Cache per-series data
    series_all_episodes_cache: dict[int, list] = {}
    series_profile_cache: dict[int, object] = {}

    # Counters
    n_ok = 0
    n_failed = 0
    n_skipped = 0
    total_items = 0
    n_new_rows = 0
    n_grabbed = 0

    # Track titles with new accepted rows (for movie auto-search)
    title_new_accepted: dict[int, bool] = {}

    # Track series scope keys that were accepted (for auto_search_scope)
    # Key: (title_id, season, episode)
    series_scope_keys: list[tuple[int, int, int | None]] = []

    # Fetch phase: all network calls happen before any write, so SQLite's
    # write lock is never held across a slow indexer call.
    fetched: list[tuple] = []
    with db.no_autoflush:
        for idx in indexers:
            # Check backoff and daily limits
            reason = check_usable(db, idx, kind="rss", now=now)
            if reason is not None:
                n_skipped += 1
                continue

            # Decrypt key
            plain_key: str | list[str] = []
            if idx.kind == "torznab":
                try:
                    plain_key = secret_box.decrypt(idx.api_key_encrypted)
                except SecretDecryptError:
                    fetched.append(("unauthorized", idx, None, None, None))
                    continue

            # Fetch RSS (no DB writes here)
            try:
                t0 = time.monotonic()
                opener = (
                    torznab_factory(idx.base_url, plain_key)
                    if idx.kind == "torznab"
                    else cardigann_factory(idx)
                )
                with opener as client:
                    if idx.kind != "torznab":
                        plain_key = list(client.secrets)
                    releases = client.rss(idx.categories)
            except TorznabError as exc:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                fetched.append(
                    ("failed", idx, exc.kind, elapsed_ms, exc.detail or str(exc))
                )
                continue

            elapsed_ms = int((time.monotonic() - t0) * 1000)
            fetched.append(("ok", idx, elapsed_ms, plain_key, releases))

    # Write phase: record outcomes and build release rows.
    for kind, idx, a, b, c in fetched:
        if kind == "unauthorized":
            record_failure(
                db,
                idx,
                TorznabErrorKind.UNAUTHORIZED,
                now=now,
                error_message="Stored API key could not be decrypted",
            )
            db.flush()
            n_failed += 1
            continue

        if kind == "failed":
            record_failure(
                db, idx, a, event_kind="rss", elapsed_ms=b, now=now, error_message=c
            )
            db.flush()
            n_failed += 1
            continue

        elapsed_ms, plain_key, releases = a, b, c
        record_success(db, idx, event_kind="rss", elapsed_ms=elapsed_ms, now=now)
        idx.last_rss_at = now
        db.flush()
        n_ok += 1

        # Process each release
        for rel in releases:
            total_items += 1
            cleaned_guid = _clean_secrets(rel.guid, plain_key)
            parsed = parse_release(rel.title)

            # Try to match: imdb_id first, then tmdb_id, then name+year
            matched_title: Title | None = None

            if rel.imdb_id and rel.imdb_id in imdb_lookup:
                matched_title = imdb_lookup[rel.imdb_id]
            elif rel.tmdb_id is not None and rel.tmdb_id in tmdb_lookup:
                matched_title = tmdb_lookup[rel.tmdb_id]
            elif rel.imdb_id is None and rel.tmdb_id is None:
                # Fall back to name+year matching
                if parsed.year is not None:
                    name_key = (normalise_title(parsed.title), parsed.year)
                    if name_key in name_year_lookup:
                        matched_title = name_year_lookup[name_key][0]

            if matched_title is None:
                # Series matching
                if parsed.full_series or len(parsed.seasons) > 1:
                    continue

                # Lookup candidates by normalised title
                norm_title = normalise_title(parsed.title)
                candidates = series_lookup.get(norm_title, [])

                # Filter by year if release has a year and some candidates have year
                if parsed.year is not None and candidates:
                    year_filtered = [
                        c for c in candidates if c.year == parsed.year
                    ]
                    if year_filtered:
                        candidates = year_filtered

                # Must be exactly one candidate
                if len(candidates) != 1:
                    continue

                series_title = candidates[0]
                series_id = series_title.id
                series_type = series_title.series_type or "standard"

                if series_id not in series_all_episodes_cache:
                    series_all_episodes_cache[series_id] = db.scalars(
                        select(Episode).where(Episode.title_id == series_id)
                    ).all()
                all_eps = series_all_episodes_cache[series_id]

                # Determine scope
                scope: SearchScope | None = None
                if series_type == "daily" and parsed.air_date is not None:
                    # Daily series: check if an episode aired on that date
                    aired = [
                        ep for ep in all_eps
                        if ep.air_date is not None and ep.air_date == parsed.air_date
                    ]
                    if not aired:
                        continue
                    scope = SearchScope(aired[0].season_number, aired[0].episode_number)
                elif parsed.season_pack:
                    if parsed.season is not None:
                        scope = SearchScope(parsed.season, None)
                elif parsed.season is not None and parsed.episodes:
                    scope = SearchScope(parsed.season, min(parsed.episodes))

                if scope is None:
                    continue

                wanted_ids = series_wanted_ids[series_id]

                # Match episodes
                match = match_episodes(
                    parsed, all_eps, scope,
                    series_type=series_type,
                    today=now.date(),
                )

                # Skip unless intersection with wanted ids
                if not ({ep.id for ep in match.episodes} & wanted_ids):
                    continue

                # Check for duplicate release
                existing = (
                    db.query(Release)
                    .filter(
                        Release.title_id == series_id,
                        Release.indexer_id == idx.id,
                        Release.guid == cleaned_guid,
                    )
                    .first()
                )
                if existing is not None:
                    continue

                # Use cached per-series profile and blocklist
                if series_id not in series_profile_cache:
                    series_profile_cache[series_id] = _get_profile(db, series_title)
                if series_id not in blocklist_cache:
                    blocklist_cache[series_id] = list_for_title(db, series_id)

                profile = series_profile_cache[series_id]
                blocklist_entries = blocklist_cache[series_id]

                # Build the release row for series
                row = _build_release_row(
                    db,
                    title=series_title,
                    indexer=idx,
                    rel=rel,
                    plain_key=plain_key,
                    now=now,
                    first_seen_at=now,
                    profile=profile,
                    definitions=definitions,
                    formats=formats,
                    release_profiles=release_profiles,
                    existing_file=None,
                    blocklist_entries=blocklist_entries,
                    secret_box=secret_box,
                    episode_match=match,
                    scope=scope,
                    title_episodes=all_eps,
                    today=now.date(),
                )
                n_new_rows += 1

                if row.accepted:
                    series_scope_keys.append(
                        (series_id, scope.season, scope.episode)
                    )
                continue

            # Check if a release with the same (title_id, indexer_id, guid) already exists
            existing = (
                db.query(Release)
                .filter(
                    Release.title_id == matched_title.id,
                    Release.indexer_id == idx.id,
                    Release.guid == cleaned_guid,
                )
                .first()
            )
            if existing is not None:
                continue

            # Use cached per-title data
            tid = matched_title.id
            if tid not in profile_cache:
                profile_cache[tid] = _get_profile(db, matched_title)
            if tid not in existing_file_cache:
                existing_file_cache[tid] = _get_existing_file(db, matched_title)
            if tid not in blocklist_cache:
                blocklist_cache[tid] = list_for_title(db, tid)

            profile = profile_cache[tid]
            existing_file = existing_file_cache[tid]
            blocklist_entries = blocklist_cache[tid]

            # Build the release row
            row = _build_release_row(
                db,
                title=matched_title,
                indexer=idx,
                rel=rel,
                plain_key=plain_key,
                now=now,
                first_seen_at=now,
                profile=profile,
                definitions=definitions,
                formats=formats,
                release_profiles=release_profiles,
                existing_file=existing_file,
                blocklist_entries=blocklist_entries,
                secret_box=secret_box,
            )
            n_new_rows += 1

            if row.accepted:
                title_new_accepted[matched_title.id] = True

    # After all indexers, call auto_search_title for titles with new accepted rows
    for title_id in title_new_accepted:
        try:
            outcome = auto_search_title(
                db,
                title_id,
                secret_box=secret_box,
                torznab_factory=torznab_factory,
                cardigann_factory=cardigann_factory,
                client_factory=client_factory,
                fetcher=fetcher,
                recheck=True,
                now=now,
            )
            if outcome == "grabbed":
                n_grabbed += 1
        except DownloadClientError as exc:
            logger.error(
                "RSS sync: DownloadClientError for title %d: %s",
                title_id, exc,
            )

    # Series auto-search, deduplicating scope keys while preserving order
    seen_keys: set[tuple[int, int, int | None]] = set()
    for key in series_scope_keys:
        if key in seen_keys:
            continue
        seen_keys.add(key)
        title_id, season, episode = key
        try:
            outcome = auto_search_scope(
                db,
                title_id,
                season,
                episode,
                secret_box=secret_box,
                torznab_factory=torznab_factory,
                cardigann_factory=cardigann_factory,
                client_factory=client_factory,
                fetcher=fetcher,
                recheck=True,
                now=now,
            )
            if outcome == "grabbed":
                n_grabbed += 1
        except DownloadClientError as exc:
            logger.error(
                "RSS sync: DownloadClientError for series scope (%d, %s, %s): %s",
                title_id, season, episode, exc,
            )

    return {
        "indexers": n_ok,
        "failed": n_failed,
        "skipped": n_skipped,
        "items": total_items,
        "matched": n_new_rows,
        "grabbed": n_grabbed,
    }
