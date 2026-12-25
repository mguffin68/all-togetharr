"""Interactive search service for title releases."""

from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, Title, TitleType
from all_togetharr.decisions.engine import Rejection, ReleaseCandidate, evaluate
from all_togetharr.decisions.episode_match import SearchScope, match_episodes
from all_togetharr.decisions.formats import Format, spec_from_dict
from all_togetharr.decisions.models import (
    CustomFormat,
    QualityDefinition,
    QualityProfile,
    Release,
    ReleaseProfile,
)
from all_togetharr.decisions.parser import parse_release
from all_togetharr.decisions.service import get_default_profile_id, get_profile_by_id
from all_togetharr.downloads.blocklist import is_blocklisted, list_for_title
from all_togetharr.downloads.models import BlocklistEntry
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.service import check_usable, record_failure, record_success
from all_togetharr.indexers.torznab import (
    TorznabClient,
    TorznabError,
    TorznabErrorKind,
    TorznabRelease,
)
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

_CACHE_TTL = timedelta(minutes=30)


class NoQualityProfileError(Exception):
    """Raised when no quality profile is available for a title."""
    pass


def _release_order():
    """Return the ordering tuple for Release queries.

    Accepted first, then score desc, seeders desc (None last),
    name asc, id asc.  Used by both the cached and fresh paths.
    """
    return (
        Release.accepted.desc(),
        Release.score.desc(),
        Release.format_score.desc(),
        Release.seeders.desc().nulls_last(),
        Release.name.asc(),
        Release.id,
    )


def _clean_secrets(text: str | None, key: str | Sequence[str]) -> str | None:
    """Replace every occurrence of each non-empty key in *text* with ``***``."""
    if text is None:
        return None
    keys = [key] if isinstance(key, str) else list(key)
    for k in keys:
        if not k:
            continue
        text = text.replace(k, "***")
    return text


def _find_existing_file_for_episodes(
    episodes: list,
    profile: QualityProfile,
) -> object | None:
    """Find the best existing file for a set of episodes.

    If every covered episode has a file, return the one with the lowest
    quality in the profile (highest index in ``profile.qualities``); a
    quality not in the profile counts as lowest.  Otherwise return None.
    """
    if not episodes:
        return None
    covered_with_files = [ep for ep in episodes if getattr(ep, "file", None) is not None]
    if len(covered_with_files) != len(episodes):
        return None
    profile_qualities = list(profile.qualities)
    best_file = None
    best_rank = -1
    for ep in covered_with_files:
        file = ep.file
        if file is None or file.quality is None:
            return None
        qrank = (
            len(profile_qualities)
            if file.quality not in profile_qualities
            else profile_qualities.index(file.quality)
        )
        if qrank > best_rank:
            best_rank = qrank
            best_file = file
    return best_file


def _build_release_row(
    db: Session,
    *,
    title: Title,
    indexer: Indexer,
    rel: TorznabRelease,
    plain_key: str | Sequence[str],
    now: datetime,
    first_seen_at: datetime | None,
    profile: QualityProfile,
    definitions: dict[str, QualityDefinition],
    formats: dict[int, Format],
    release_profiles: list[ReleaseProfile],
    existing_file: object | None,
    blocklist_entries: list[BlocklistEntry],
    secret_box: SecretBox,
    episode_match: object | None = None,
    scope: object | None = None,
    title_episodes: list | None = None,
    today: date | None = None,
) -> Release:
    """Build and add a Release ORM row for a single TorznabRelease.

    Evaluates the release, checks blocklist, cleans secrets, and flushes.
    Used by both ``search_title`` and ``rss_sync``.
    """
    is_series = title.type == TitleType.SERIES
    covered_episodes: list = []
    season_pack: bool | None = None
    ep_ids: list | None = None
    ep_rejections: list[Rejection] = []

    if is_series and episode_match is None:
        parsed = parse_release(rel.title)
        if title_episodes is None:
            title_episodes = []
        if today is None:
            today = now.date()
        episode_match = match_episodes(
            parsed, title_episodes, scope,
            series_type=title.series_type or "standard",
            today=today,
        )

    if is_series and episode_match is not None:
        covered_episodes = episode_match.episodes
        ep_rejections = episode_match.rejections
        season_pack = episode_match.is_season_pack
        ep_ids = sorted(ep.id for ep in covered_episodes)

    # --- Standard (non-episode-rejection) path ---
    if is_series and covered_episodes:
        # existing_file: only if every covered episode has a file
        series_existing = _find_existing_file_for_episodes(covered_episodes, profile)
        if series_existing is not None:
            existing_file = series_existing
        else:
            existing_file = None
        # runtime_minutes: title.runtime_minutes * len(covered episodes)
        if title.runtime_minutes is not None and len(covered_episodes) > 0:
            runtime_minutes = title.runtime_minutes * len(covered_episodes)
        else:
            runtime_minutes = None
    else:
        runtime_minutes = title.runtime_minutes

    candidate = ReleaseCandidate(
        name=rel.title,
        size_bytes=rel.size_bytes or 0,
        seeders=rel.seeders,
        flags=tuple(sorted(rel.flags)),
    )
    decision = evaluate(
        candidate,
        title,
        profile,
        definitions,
        existing_file=existing_file,
        runtime_minutes=runtime_minutes,
        formats=formats,
        release_profiles=release_profiles,
    )

    # Add episode rejections before evaluate rejections
    if ep_rejections:
        decision = dataclasses.replace(
            decision,
            accepted=False,
            score=0,
            rejections=[
                *ep_rejections,
                *decision.rejections,
            ],
        )

    cleaned_guid = _clean_secrets(rel.guid, plain_key)
    cleaned_magnet = _clean_secrets(rel.magnet_url, plain_key)
    cleaned_info = _clean_secrets(rel.info_url, plain_key)
    cleaned_download = (
        rel.download_url
        if indexer.kind == "cardigann"
        else _clean_secrets(rel.download_url, plain_key)
    )

    if is_blocklisted(
        blocklist_entries,
        indexer_id=indexer.id,
        guid=cleaned_guid,
        name=rel.title,
    ):
        decision = dataclasses.replace(
            decision,
            accepted=False,
            score=0,
            rejections=[
                *decision.rejections,
                Rejection(code="blocklisted", message="Release is blocklisted"),
            ],
        )

    # Season-pack bonus for season searches
    if (
        is_series
        and season_pack is True
        and scope is not None
        and scope.episode is None
        and decision.accepted
    ):
        # Check if at least half of the season's monitored, aired episodes have no file
        aired_monitored = [
            ep for ep in title_episodes
            if ep.season_number == scope.season
            and ep.monitored
            and ep.air_date is not None
            and ep.air_date <= (today or now.date())
        ]
        if aired_monitored:
            no_file_count = sum(1 for ep in aired_monitored if ep.file_id is None)
            if no_file_count * 2 >= len(aired_monitored):
                decision = dataclasses.replace(
                    decision,
                    score=decision.score + 5,
                )

    row = Release(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name=indexer.name,
        guid=cleaned_guid,
        name=rel.title,
        size_bytes=rel.size_bytes or 0,
        seeders=rel.seeders,
        peers=rel.peers,
        download_url_encrypted=(
            secret_box.encrypt(cleaned_download)
            if cleaned_download
            else None
        ),
        magnet_url=cleaned_magnet,
        info_url=cleaned_info,
        published_at=rel.published_at,
        flags=sorted(rel.flags),
        quality=decision.parsed.quality if decision.parsed else None,
        accepted=decision.accepted,
        score=decision.score,
        format_score=decision.format_score,
        matched_formats=list(decision.matched_formats),
        rejections=[{"code": r.code, "message": r.message} for r in decision.rejections],
        first_seen_at=first_seen_at,
        searched_at=now,
        search_season=scope.season if scope else None,
        search_episode=scope.episode if scope else None,
        episode_ids=ep_ids,
        season_pack=season_pack,
    )
    db.add(row)
    db.flush()
    return row


def _tv_categories(indexer_categories: list[int]) -> list[int]:
    """Return TV categories (5000-5999) from an indexer's category list."""
    tv_cats = [c for c in indexer_categories if 5000 <= c <= 5999]
    return tv_cats if tv_cats else [5000]


def _scope_filter(title: Title, scope: SearchScope | None):
    """Return filter conditions for scope-scoped caching."""
    if title.type == TitleType.SERIES and scope is not None:
        conditions = [Release.search_season == scope.season]
        if scope.episode is not None:
            conditions.append(Release.search_episode == scope.episode)
        else:
            conditions.append(Release.search_episode.is_(None))
        return conditions
    return []


def search_title(
    db: Session,
    title: Title,
    *,
    secret_box: SecretBox,
    torznab_factory: Callable[[str, str], TorznabClient],
    cardigann_factory: Callable[[Indexer], Any] | None = None,
    refresh: bool = False,
    scope: SearchScope | None = None,
) -> dict:
    """Search all enabled indexers for releases matching a title.

    Returns a dict with keys ``cached``, ``title_id``, ``searched_at``,
    ``indexers``, and ``releases``.
    """
    # --- Scope validation ---
    is_series = title.type == TitleType.SERIES
    if is_series and scope is None:
        raise ValueError("scope is required for series")
    if not is_series and scope is not None:
        raise ValueError("scope must be None for movies")

    # --- Cache check ---
    if not refresh:
        cache_filter = [Release.title_id == title.id] + _scope_filter(title, scope)
        existing = (
            db.query(Release)
            .filter(*cache_filter)
            .order_by(Release.searched_at.desc())
            .limit(1)
            .first()
        )
        if existing is not None and (
            datetime.now(UTC) - existing.searched_at.replace(tzinfo=UTC)
        ) < _CACHE_TTL:
            rows = (
                db.query(Release)
                .filter(*cache_filter)
                .order_by(*_release_order())
                .all()
            )
            return _cached_response(title.id, rows)

    # --- Fresh search ---
    now = datetime.now(UTC)

    # Capture first_seen_at from old rows keyed by (indexer_id, guid)
    old_filter = [Release.title_id == title.id] + _scope_filter(title, scope)
    old_rows = (
        db.query(Release)
        .filter(*old_filter)
        .all()
    )
    seen_map: dict[tuple[int, str], datetime] = {}
    for r in old_rows:
        seen_map[(r.indexer_id, r.guid)] = r.first_seen_at or r.searched_at

    # Old-row delete is deferred to the write phase, after the indexer
    # loop, so SQLite never holds the write lock during network calls.

    # Get enabled indexers ordered by priority then name
    if cardigann_factory is not None:
        kind_filter = (Indexer.kind == "torznab") | (
            (Indexer.kind == "cardigann") & Indexer.supports_search.is_(True)
        )
    else:
        kind_filter = Indexer.kind == "torznab"
    indexers = (
        db.query(Indexer)
        .filter(Indexer.enabled.is_(True))
        .filter(kind_filter)
        .order_by(Indexer.priority, Indexer.name)
        .all()
    )

    # Get profile, definitions, formats, release profiles and existing file for evaluation
    profile = _get_profile(db, title)
    definitions = _get_definitions(db)
    formats = _get_formats(db)
    release_profiles = _get_release_profiles(db)
    existing_file = _get_existing_file(db, title)

    # Load blocklist entries once before the indexer loop
    blocklist_entries = list_for_title(db, title.id)

    # Load episodes once for series
    title_episodes: list = []
    if is_series:
        title_episodes = db.scalars(
            select(Episode).where(Episode.title_id == title.id)
        ).all()

    # Search each indexer.  The network phase writes nothing: outcomes are
    # collected locally and persisted after the loop, so SQLite never holds
    # the write lock while an indexer call is in flight.
    all_releases: list[Release] = []
    indexer_health: list[dict] = []
    outcomes: list[tuple] = []

    with db.no_autoflush:
        for idx in indexers:
            # Check backoff and daily limits
            reason = check_usable(db, idx, kind="query", now=now)
            if reason is not None:
                indexer_health.append({
                    "id": idx.id,
                    "name": idx.name,
                    "ok": False,
                    "error_kind": reason,
                    "result_count": 0,
                })
                continue

            plain_key: str | list[str] = []
            if idx.kind == "torznab":
                try:
                    plain_key = secret_box.decrypt(idx.api_key_encrypted)
                except SecretDecryptError:
                    outcomes.append(("unauthorized", idx))
                    indexer_health.append({
                        "id": idx.id,
                        "name": idx.name,
                        "ok": False,
                        "error_kind": "unauthorized",
                        "result_count": 0,
                    })
                    continue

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
                    caps = client.caps()
                    if is_series:
                        tv_cats = _tv_categories(idx.categories)
                        # Determine air_date for daily series
                        air_date = None
                        if title.series_type == "daily" and scope.episode is not None:
                            ep_matches = [
                                ep for ep in title_episodes
                                if ep.season_number == scope.season
                                and ep.episode_number == scope.episode
                            ]
                            if ep_matches:
                                air_date = ep_matches[0].air_date
                        results = client.search_tv(
                            caps,
                            query=title.name,
                            imdb_id=title.imdb_id,
                            tvdb_id=title.tvdb_id,
                            season=scope.season,
                            episode=scope.episode,
                            air_date=air_date,
                            categories=tv_cats,
                        )
                    else:
                        query = f"{title.name} {title.year}" if title.year else title.name
                        results = client.search_movie(
                            caps,
                            imdb_id=title.imdb_id,
                            tmdb_id=title.tmdb_id if title.type.value == "movie" else None,
                            query=query,
                            categories=idx.categories,
                        )
            except TorznabError as exc:
                elapsed_ms = int((time.monotonic() - t0) * 1000)
                outcomes.append(("failed", idx, exc.kind, elapsed_ms, exc.detail or str(exc)))
                indexer_health.append({
                    "id": idx.id,
                    "name": idx.name,
                    "ok": False,
                    "error_kind": exc.kind,
                    "result_count": 0,
                })
                continue

            elapsed_ms = int((time.monotonic() - t0) * 1000)

            # Deduplicate guids from the same indexer (keep first)
            seen_guids: set[str] = set()
            deduped: list[TorznabRelease] = []
            for r in results:
                if r.guid not in seen_guids:
                    seen_guids.add(r.guid)
                    deduped.append(r)

            indexer_health.append({
                "id": idx.id,
                "name": idx.name,
                "ok": True,
                "error_kind": None,
                "result_count": len(deduped),
            })
            outcomes.append(("ok", idx, elapsed_ms, deduped, plain_key))

    # --- Write phase: after every indexer network call has finished ---

    # Delete old rows
    db.query(Release).filter(*old_filter).delete()

    for outcome in outcomes:
        if outcome[0] == "unauthorized":
            _, idx = outcome
            record_failure(
                db,
                idx,
                TorznabErrorKind.UNAUTHORIZED,
                now=now,
                error_message="Stored API key could not be decrypted",
            )
        elif outcome[0] == "failed":
            _, idx, kind, elapsed_ms, message = outcome
            record_failure(
                db,
                idx,
                kind,
                event_kind="query",
                elapsed_ms=elapsed_ms,
                now=now,
                error_message=message,
            )
        else:
            _, idx, elapsed_ms, deduped, plain_key = outcome
            record_success(db, idx, event_kind="query", elapsed_ms=elapsed_ms, now=now)
            # Evaluate each release
            for rel in deduped:
                first_seen = seen_map.get(
                    (idx.id, _clean_secrets(rel.guid, plain_key)), now
                )
                row = _build_release_row(
                    db,
                    title=title,
                    indexer=idx,
                    rel=rel,
                    plain_key=plain_key,
                    now=now,
                    first_seen_at=first_seen,
                    profile=profile,
                    definitions=definitions,
                    formats=formats,
                    release_profiles=release_profiles,
                    existing_file=existing_file,
                    blocklist_entries=blocklist_entries,
                    secret_box=secret_box,
                    episode_match=None,
                    scope=scope if is_series else None,
                    title_episodes=title_episodes,
                    today=now.date(),
                )
                all_releases.append(row)

    db.flush()

    # Fetch the stored rows for response
    fetch_filter = [Release.title_id == title.id] + _scope_filter(title, scope)
    rows = (
        db.query(Release)
        .filter(*fetch_filter)
        .order_by(*_release_order())
        .all()
    )

    return _fresh_response(title.id, now, rows, indexer_health)


def _get_profile(db: Session, title: Title) -> QualityProfile:
    """Get the title's quality profile, or the default."""
    if title.quality_profile_id is not None:
        profile = get_profile_by_id(db, title.quality_profile_id)
        if profile is not None:
            return profile
    default_id = get_default_profile_id(db)
    if default_id is not None:
        return get_profile_by_id(db, default_id)
    # This should not happen in practice; the route handles 422
    raise NoQualityProfileError("No quality profile available")


def _get_definitions(db: Session) -> dict[str, QualityDefinition]:
    """Get all quality definitions as a name→definition map."""
    defs = db.scalars(select(QualityDefinition)).all()
    return {d.name: d for d in defs}


def _get_formats(db: Session) -> dict[int, Format]:
    """Get all custom formats as an id→Format map.

    Rows with malformed specifications are skipped so one bad format
    cannot break the whole search.
    """
    result: dict[int, Format] = {}
    rows = db.scalars(select(CustomFormat).order_by(CustomFormat.id)).all()
    for row in rows:
        try:
            fmt = Format(
                name=row.name,
                specifications=[spec_from_dict(d) for d in row.specifications or []],
            )
        except (KeyError, TypeError, ValueError):
            continue
        result[row.id] = fmt
    return result


def _get_release_profiles(db: Session) -> list[ReleaseProfile]:
    """Get all release profiles."""
    return list(
        db.scalars(
            select(ReleaseProfile).order_by(ReleaseProfile.name)
        ).all()
    )


def _get_existing_file(db: Session, title: Title):
    """Get the title's first media file with a non-null quality."""
    for f in title.files:
        if f.quality is not None:
            return f
    return None


def _cached_response(title_id: int, rows: list[Release]) -> dict:
    """Build a response dict for a cache hit."""
    return {
        "title_id": title_id,
        "searched_at": rows[0].searched_at if rows else None,
        "cached": True,
        "indexers": [],
        "releases": [_release_to_dict(r) for r in rows],
    }


def _fresh_response(
    title_id: int,
    searched_at: datetime,
    rows: list[Release],
    indexer_health: list[dict],
) -> dict:
    """Build a response dict for a fresh search."""
    return {
        "title_id": title_id,
        "searched_at": searched_at,
        "cached": False,
        "indexers": indexer_health,
        "releases": [_release_to_dict(r) for r in rows],
    }


def _release_to_dict(r: Release) -> dict:
    """Convert a Release ORM row to a response dict."""
    return {
        "id": r.id,
        "indexer_id": r.indexer_id,
        "indexer_name": r.indexer_name,
        "guid": r.guid,
        "name": r.name,
        "size_bytes": r.size_bytes,
        "seeders": r.seeders,
        "peers": r.peers,
        "quality": r.quality,
        "published_at": r.published_at,
        "flags": r.flags,
        "info_url": r.info_url,
        "has_magnet": r.magnet_url is not None,
        "accepted": r.accepted,
        "score": r.score,
        "format_score": r.format_score,
        "matched_formats": r.matched_formats,
        "rejections": r.rejections,
        "search_season": r.search_season,
        "search_episode": r.search_episode,
        "episode_ids": r.episode_ids,
        "season_pack": r.season_pack,
    }
