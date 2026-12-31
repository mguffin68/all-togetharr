"""Parse the extra facts for a title: tagline, rating, cast, crew and trailers.

The parser is deliberately forgiving: a missing or malformed part becomes its
empty value and one bad entry is skipped. Only an unreadable main body (already
handled by the TMDB client) is an error.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from all_togetharr.catalog.models import TitleType

_MAX_NAME = 200
_MAX_ROLE = 200
_MAX_TRAILER_NAME = 200
_MAX_RATING = 200
_MAX_TAGLINE = 300
_MAX_GENRES = 5
_MAX_DIRECTORS = 3
_MAX_WRITERS = 4
_MAX_CREATORS = 4
_MAX_CAST = 20
_MAX_ROLES_PER_PERSON = 3
_MAX_TRAILERS = 8

# Upper bounds so no absurd TMDB number can fail parsing or serialization.
_MAX_ID = 2_147_483_647
_MAX_RUNTIME_MINUTES = 100_000
_MAX_ORDER = 1_000_000
_MAX_EPISODE_COUNT = 1_000_000
_MAX_SCORE = 10.0

# A TMDB profile_path with its leading slash; anything else is dropped.
_PHOTO_RE = re.compile(r"/[A-Za-z0-9._-]+")
_YOUTUBE_KEY_RE = re.compile(r"[A-Za-z0-9_-]{11}")
_LANGUAGE_RE = re.compile(r"[a-z]{2}")

# Movie release types, best first: theatrical, limited, premiere, digital,
# physical, TV. TMDB documents type 1 as premiere.
_RELEASE_TYPE_ORDER = (3, 2, 1, 4, 5, 6)

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class Certification:
    rating: str
    country: str


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    roles: tuple[str, ...]
    photo_path: str | None


@dataclass(frozen=True)
class Trailer:
    youtube_id: str
    name: str
    kind: str
    language: str | None


@dataclass(frozen=True)
class TitleExtras:
    tagline: str | None
    certification: Certification | None
    runtime_minutes: int | None
    genres: list[str]
    score: float | None
    people: list[Person]
    trailers: list[Trailer]


def _short_text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    return text[:limit]


def _clean_score(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        score = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(score) or score <= 0 or score > _MAX_SCORE:
        return None
    return score


def _runtime_minutes(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > _MAX_RUNTIME_MINUTES:
        return None
    return value


def _person_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 1 or value > _MAX_ID:
        return None
    return value


def _photo_path(value: object) -> str | None:
    if isinstance(value, str) and _PHOTO_RE.fullmatch(value):
        return value
    return None


def _parse_genres(body: dict) -> list[str]:
    raw = body.get("genres")
    if not isinstance(raw, list):
        return []
    genres: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = _short_text(item.get("name"), _MAX_NAME)
        if name is None:
            continue
        genres.append(name)
        if len(genres) >= _MAX_GENRES:
            break
    return genres


def _clean_rating(value: object) -> str | None:
    rating = _short_text(value, _MAX_RATING)
    if rating is None or rating == "NR":
        return None
    return rating


def _movie_rating(results: list, country: str) -> str | None:
    for entry in results:
        if not isinstance(entry, dict):
            continue
        if entry.get("iso_3166_1") != country:
            continue
        releases = entry.get("release_dates")
        if not isinstance(releases, list):
            continue
        for release_type in _RELEASE_TYPE_ORDER:
            for release in releases:
                if not isinstance(release, dict):
                    continue
                raw_type = release.get("type")
                if isinstance(raw_type, bool) or not isinstance(raw_type, int):
                    continue
                if raw_type != release_type:
                    continue
                rating = _clean_rating(release.get("certification"))
                if rating is not None:
                    return rating
    return None


def _series_rating(results: list, country: str) -> str | None:
    for entry in results:
        if not isinstance(entry, dict):
            continue
        if entry.get("iso_3166_1") != country:
            continue
        rating = _clean_rating(entry.get("rating"))
        if rating is not None:
            return rating
    return None


def _parse_certification(
    body: dict,
    title_type: TitleType,
    region: str | None,
) -> Certification | None:
    countries: list[str] = []
    if isinstance(region, str) and region.strip():
        countries.append(region.strip().upper())
    if "US" not in countries:
        countries.append("US")

    if title_type is TitleType.MOVIE:
        section = body.get("release_dates")
        if not isinstance(section, dict):
            return None
        results = section.get("results")
        if not isinstance(results, list):
            return None
        for country in countries:
            rating = _movie_rating(results, country)
            if rating is not None:
                return Certification(rating=rating, country=country)
        return None

    section = body.get("content_ratings")
    if not isinstance(section, dict):
        return None
    results = section.get("results")
    if not isinstance(results, list):
        return None
    for country in countries:
        rating = _series_rating(results, country)
        if rating is not None:
            return Certification(rating=rating, country=country)
    return None


def _parse_runtime(body: dict, title_type: TitleType) -> int | None:
    if title_type is TitleType.MOVIE:
        return _runtime_minutes(body.get("runtime"))
    raw = body.get("episode_run_time")
    if isinstance(raw, list):
        for value in raw:
            runtime = _runtime_minutes(value)
            if runtime is not None:
                return runtime
    last = body.get("last_episode_to_air")
    if isinstance(last, dict):
        return _runtime_minutes(last.get("runtime"))
    return None


def _with_roles(card: Person, roles: list[str]) -> Person:
    merged = list(card.roles)
    for role in roles:
        if role and role not in merged and len(merged) < _MAX_ROLES_PER_PERSON:
            merged.append(role)
    if tuple(merged) != card.roles:
        return replace(card, roles=tuple(merged))
    return card


def _merge_person(
    people: list[Person],
    index: dict[int, int],
    *,
    person_id: int,
    name: str,
    photo_path: str | None,
    roles: list[str],
) -> bool:
    """Add or update a person card. Returns True when a new card was created."""
    position = index.get(person_id)
    if position is None:
        card = Person(id=person_id, name=name, roles=(), photo_path=photo_path)
        index[person_id] = len(people)
        people.append(_with_roles(card, roles))
        return True
    card = people[position]
    if card.photo_path is None and photo_path is not None:
        card = replace(card, photo_path=photo_path)
    updated = _with_roles(card, roles)
    if updated != people[position]:
        people[position] = updated
    return False


def _cast_order_key(item: dict) -> tuple[int, int]:
    order = item.get("order")
    if isinstance(order, bool) or not isinstance(order, int):
        return (1, 0)
    if order < 0 or order > _MAX_ORDER:
        return (1, 0)
    return (0, order)


def _add_movie_cast(
    people: list[Person],
    index: dict[int, int],
    raw_cast: object,
) -> None:
    if not isinstance(raw_cast, list):
        return
    entries = [item for item in raw_cast if isinstance(item, dict)]
    entries.sort(key=_cast_order_key)
    added = 0
    for member in entries:
        person_id = _person_id(member.get("id"))
        name = _short_text(member.get("name"), _MAX_NAME)
        if person_id is None or name is None:
            continue
        known = person_id in index
        if not known and added >= _MAX_CAST:
            continue
        character = _short_text(member.get("character"), _MAX_ROLE)
        roles = [character] if character is not None else []
        created = _merge_person(
            people,
            index,
            person_id=person_id,
            name=name,
            photo_path=_photo_path(member.get("profile_path")),
            roles=roles,
        )
        if created:
            added += 1


def _episode_count(value: object) -> int | float | None:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    if isinstance(value, float):
        if not math.isfinite(value) or value < 0 or value > _MAX_EPISODE_COUNT:
            return None
        return value
    if value < 0 or value > _MAX_EPISODE_COUNT:
        return None
    return value


def _series_cast_roles(member: dict) -> list[str]:
    raw_roles = member.get("roles")
    if not isinstance(raw_roles, list):
        return []
    entries: list[tuple[str, int | float]] = []
    for item in raw_roles:
        if not isinstance(item, dict):
            continue
        character = _short_text(item.get("character"), _MAX_ROLE)
        if character is None:
            continue
        episode_count = _episode_count(item.get("episode_count"))
        if episode_count is None:
            continue
        entries.append((character, episode_count))
    entries.sort(key=lambda pair: -pair[1])
    roles: list[str] = []
    for character, _count in entries:
        if character not in roles:
            roles.append(character)
    return roles


def _add_series_cast(
    people: list[Person],
    index: dict[int, int],
    raw_cast: object,
) -> None:
    if not isinstance(raw_cast, list):
        return
    entries = [item for item in raw_cast if isinstance(item, dict)]
    entries.sort(key=_cast_order_key)
    added = 0
    for member in entries:
        person_id = _person_id(member.get("id"))
        name = _short_text(member.get("name"), _MAX_NAME)
        if person_id is None or name is None:
            continue
        known = person_id in index
        if not known and added >= _MAX_CAST:
            continue
        created = _merge_person(
            people,
            index,
            person_id=person_id,
            name=name,
            photo_path=_photo_path(member.get("profile_path")),
            roles=_series_cast_roles(member),
        )
        if created:
            added += 1


def _movie_people(body: dict) -> list[Person]:
    credits = body.get("credits")
    if not isinstance(credits, dict):
        credits = {}
    raw_crew = credits.get("crew")
    crew = (
        [item for item in raw_crew if isinstance(item, dict)]
        if isinstance(raw_crew, list)
        else []
    )
    people: list[Person] = []
    index: dict[int, int] = {}

    # Directors first, then writers, so the output order is crew then cast.
    directors = 0
    for member in crew:
        if member.get("job") != "Director":
            continue
        person_id = _person_id(member.get("id"))
        name = _short_text(member.get("name"), _MAX_NAME)
        if person_id is None or name is None:
            continue
        if person_id not in index and directors >= _MAX_DIRECTORS:
            continue
        created = _merge_person(
            people,
            index,
            person_id=person_id,
            name=name,
            photo_path=_photo_path(member.get("profile_path")),
            roles=["Director"],
        )
        if created:
            directors += 1

    writers = 0
    for member in crew:
        job = member.get("job")
        if job in ("Screenplay", "Writer"):
            role = "Writer"
        elif job == "Story":
            role = "Story"
        else:
            continue
        person_id = _person_id(member.get("id"))
        name = _short_text(member.get("name"), _MAX_NAME)
        if person_id is None or name is None:
            continue
        if person_id not in index and writers >= _MAX_WRITERS:
            continue
        created = _merge_person(
            people,
            index,
            person_id=person_id,
            name=name,
            photo_path=_photo_path(member.get("profile_path")),
            roles=[role],
        )
        if created:
            writers += 1

    _add_movie_cast(people, index, credits.get("cast"))
    return people


def _series_people(body: dict) -> list[Person]:
    people: list[Person] = []
    index: dict[int, int] = {}

    raw_creators = body.get("created_by")
    creators_raw = raw_creators if isinstance(raw_creators, list) else []
    creators = 0
    for member in creators_raw:
        if not isinstance(member, dict):
            continue
        person_id = _person_id(member.get("id"))
        name = _short_text(member.get("name"), _MAX_NAME)
        if person_id is None or name is None:
            continue
        if person_id not in index and creators >= _MAX_CREATORS:
            continue
        created = _merge_person(
            people,
            index,
            person_id=person_id,
            name=name,
            photo_path=_photo_path(member.get("profile_path")),
            roles=["Creator"],
        )
        if created:
            creators += 1

    aggregate = body.get("aggregate_credits")
    if not isinstance(aggregate, dict):
        aggregate = {}
    _add_series_cast(people, index, aggregate.get("cast"))
    return people


def _parse_published(value: object) -> datetime:
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except (ValueError, OverflowError):
            return _EPOCH
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        try:
            return parsed.astimezone(UTC)
        except (OverflowError, ValueError, OSError):
            return _EPOCH
    return _EPOCH


def _parse_trailers(body: dict, language: str) -> list[Trailer]:
    videos = body.get("videos")
    if not isinstance(videos, dict):
        return []
    results = videos.get("results")
    if not isinstance(results, list):
        return []

    app_language = language.lower() if isinstance(language, str) else ""
    candidates: list[tuple[tuple[int, int, int, float], Trailer]] = []
    for item in results:
        if not isinstance(item, dict):
            continue
        if item.get("site") != "YouTube":
            continue
        video_type = item.get("type")
        if video_type == "Trailer":
            kind = "trailer"
        elif video_type == "Teaser":
            kind = "teaser"
        else:
            continue
        key = item.get("key")
        if not isinstance(key, str) or not _YOUTUBE_KEY_RE.fullmatch(key):
            continue
        name = _short_text(item.get("name"), _MAX_TRAILER_NAME)
        if name is None:
            continue
        raw_language = item.get("iso_639_1")
        code: str | None = None
        if isinstance(raw_language, str):
            lowered = raw_language.lower()
            if _LANGUAGE_RE.fullmatch(lowered):
                code = lowered
        shown_language = None if code is None or code == app_language else code
        if code is not None and code == app_language:
            language_rank = 0
        elif code == "en":
            language_rank = 1
        else:
            language_rank = 2
        official_rank = 0 if item.get("official") else 1
        published = _parse_published(item.get("published_at"))
        try:
            published_timestamp = published.timestamp()
        except (OverflowError, ValueError, OSError):
            published_timestamp = 0.0
        sort_key = (
            0 if kind == "trailer" else 1,
            language_rank,
            official_rank,
            -published_timestamp,
        )
        candidates.append(
            (sort_key, Trailer(
                youtube_id=key,
                name=name,
                kind=kind,
                language=shown_language,
            ))
        )

    candidates.sort(key=lambda pair: pair[0])
    trailers: list[Trailer] = []
    seen: set[str] = set()
    for _sort_key, trailer in candidates:
        if trailer.youtube_id in seen:
            continue
        seen.add(trailer.youtube_id)
        trailers.append(trailer)
        if len(trailers) >= _MAX_TRAILERS:
            break
    return trailers


def parse_title_extras(
    body: dict,
    title_type: TitleType,
    *,
    language: str,
    region: str | None,
    score: float | None,
) -> TitleExtras:
    """Build a TitleExtras from a TMDB details body with appended data."""
    if not isinstance(body, dict):
        body = {}
    people = (
        _series_people(body)
        if title_type is TitleType.SERIES
        else _movie_people(body)
    )
    return TitleExtras(
        tagline=_short_text(body.get("tagline"), _MAX_TAGLINE),
        certification=_parse_certification(body, title_type, region),
        runtime_minutes=_parse_runtime(body, title_type),
        genres=_parse_genres(body),
        score=_clean_score(score),
        people=people,
        trailers=_parse_trailers(body, language),
    )
