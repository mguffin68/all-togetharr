"""TMDB API client with typed errors and frozen dataclasses."""

import math
from collections.abc import Callable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

import httpx

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.artwork_types import ArtworkImage
from all_togetharr.metadata.title_extras import TitleExtras, parse_title_extras
from all_togetharr.metadata.ttl_cache import TtlCache
from all_togetharr.platform.settings_store import SettingsStore


class TmdbErrorKind(StrEnum):
    NOT_CONFIGURED = "not_configured"
    UNAUTHORIZED = "unauthorized"
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    NETWORK = "network"
    BAD_RESPONSE = "bad_response"


_ERROR_MESSAGES = {
    TmdbErrorKind.NOT_CONFIGURED: "TMDB API key is not configured",
    TmdbErrorKind.UNAUTHORIZED: "TMDB API authentication failed",
    TmdbErrorKind.NOT_FOUND: "TMDB resource not found",
    TmdbErrorKind.RATE_LIMITED: "TMDB API rate limit exceeded",
    TmdbErrorKind.NETWORK: "TMDB API network error",
    TmdbErrorKind.BAD_RESPONSE: "TMDB API returned an unexpected response",
}


class TmdbError(Exception):
    """Typed error for TMDB API failures."""

    def __init__(self, kind: TmdbErrorKind, retry_after: int | None = None) -> None:
        super().__init__(_ERROR_MESSAGES[kind])
        self.kind = kind
        self.retry_after = retry_after


@dataclass(frozen=True)
class SearchResult:
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    popularity: float = 0.0


@dataclass(frozen=True)
class DiscoverPage:
    items: list[SearchResult]
    page: int
    total_pages: int


@dataclass(frozen=True)
class Genre:
    id: int
    name: str


@dataclass(frozen=True)
class ReleaseDates:
    in_cinemas: date | None
    digital: date | None
    physical: date | None


def parse_release_dates(body: dict, country: str = "US") -> ReleaseDates:
    """Extract earliest release dates from a TMDB release_dates body.

    *in_cinemas* – earliest type 2 or 3 for the requested country,
    falling back to the earliest across all countries.
    *digital* – earliest type 4.
    *physical* – earliest type 5.
    """
    results = body.get("results")
    if not isinstance(results, list):
        return ReleaseDates(in_cinemas=None, digital=None, physical=None)

    country_entries: list[dict] = []
    all_entries: list[dict] = []
    for entry in results:
        if not isinstance(entry, dict):
            continue
        iso = entry.get("iso_3166_1")
        if not isinstance(iso, str):
            continue
        raw_dates = entry.get("release_dates")
        if not isinstance(raw_dates, list):
            continue
        all_entries.extend(raw_dates)
        if iso == country:
            country_entries.extend(raw_dates)

    def _earliest(types: frozenset[int], entries: list[dict]) -> date | None:
        best: date | None = None
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("type") not in types:
                continue
            raw = entry.get("release_date")
            if raw is None:
                continue
            try:
                # date.fromisoformat only supports YYYY-MM-DD in Python < 3.11;
                # strip time portion and any timezone suffix.
                raw_clean = raw[:10]
                d = date.fromisoformat(raw_clean)
            except (ValueError, AttributeError):
                continue
            if best is None or d < best:
                best = d
        return best

    in_cinemas = _earliest(frozenset({2, 3}), country_entries)
    if in_cinemas is None:
        in_cinemas = _earliest(frozenset({2, 3}), all_entries)
    digital = _earliest(frozenset({4}), country_entries)
    if digital is None:
        digital = _earliest(frozenset({4}), all_entries)
    physical = _earliest(frozenset({5}), country_entries)
    if physical is None:
        physical = _earliest(frozenset({5}), all_entries)

    return ReleaseDates(in_cinemas=in_cinemas, digital=digital, physical=physical)


@dataclass(frozen=True)
class EpisodeDetails:
    season_number: int
    episode_number: int
    name: str
    air_date: date | None


@dataclass(frozen=True)
class SeasonDetails:
    season_number: int
    episodes: list[EpisodeDetails]


@dataclass(frozen=True)
class SeasonSummary:
    season_number: int
    episode_count: int
    name: str


@dataclass(frozen=True)
class TitlePreview:
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    seasons: list[SeasonSummary]  # empty for movies
    backdrop_path: str | None = None
    origin_country: str | None = None
    vote_average: float | None = None


@dataclass(frozen=True)
class TitleDetails:
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    imdb_id: str | None
    tvdb_id: int | None
    runtime_minutes: int | None
    seasons: list[SeasonDetails]
    release_dates: ReleaseDates | None = None
    backdrop_path: str | None = None
    series_status: str | None = None
    origin_country: str | None = None


@dataclass(frozen=True)
class TmdbImages:
    posters: list[ArtworkImage]
    backdrops: list[ArtworkImage]


_BASE_URL = "https://api.themoviedb.org/3"
_TIMEOUT = 10.0


@contextmanager
def _parsing():
    """Turn parse errors into BAD_RESPONSE."""
    try:
        yield
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE) from None


def _parse_int(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
    return value


def _parse_str(value: object) -> str:
    if not isinstance(value, str) or not value:
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
    return value


def _parse_optional_str(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _backdrop_path(item: dict) -> str | None:
    return _parse_optional_str(item.get("backdrop_path"))


def _parse_int_or_none(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _parse_likes(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return round(value)
    return 0


def _tmdb_images(body: dict, category: str, thumb_size: str) -> list[ArtworkImage]:
    raw = body.get(category)
    if not isinstance(raw, list):
        return []
    images: list[ArtworkImage] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        file_path = item.get("file_path")
        if not isinstance(file_path, str) or not file_path:
            continue
        lang = item.get("iso_639_1")
        if not isinstance(lang, str) or not lang:
            lang = None
        images.append(
            ArtworkImage(
                source="tmdb",
                url=f"https://image.tmdb.org/t/p/original{file_path}",
                thumb_url=f"https://image.tmdb.org/t/p/{thumb_size}{file_path}",
                lang=lang,
                likes=_parse_likes(item.get("vote_count")),
                width=_parse_int_or_none(item.get("width")),
                height=_parse_int_or_none(item.get("height")),
            )
        )
    return images


def _parse_runtime(value: object) -> int | None:
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    if value <= 0:
        return None
    return value


def _parse_date(raw: object) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except (ValueError, AttributeError):
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE) from None


def _common_fields(item: dict, title_type: TitleType) -> dict:
    name = _parse_str(item["title"] if title_type is TitleType.MOVIE else item["name"])
    date_key = "release_date" if title_type is TitleType.MOVIE else "first_air_date"
    year = _parse_date(item.get(date_key))
    if year is not None:
        year = year.year
    overview = item.get("overview")
    if not isinstance(overview, str):
        overview = ""
    return {
        "tmdb_id": _parse_int(item["id"]),
        "type": title_type,
        "name": name,
        "year": year,
        "overview": overview,
        "poster_path": _parse_optional_str(item.get("poster_path")),
    }


def _parse_origin_country(item: dict) -> str | None:
    """First country code of a TMDB item, upper-cased; None when absent or malformed."""
    raw = item.get("origin_country")
    if not isinstance(raw, list) or not raw:
        return None
    first = raw[0]
    if not isinstance(first, str) or not first:
        return None
    return first.upper()


def _season(season_number: int, body: dict) -> SeasonDetails:
    episodes_raw = body.get("episodes")
    if not isinstance(episodes_raw, list):
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
    episodes = [_episode(ep) for ep in episodes_raw]
    return SeasonDetails(season_number=season_number, episodes=episodes)


def _parse_popularity(value: object) -> float:
    """TMDB popularity as a float; anything missing or malformed becomes 0.0."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    return float(value)


def _parse_vote_average(value: object) -> float | None:
    """TMDB vote_average as a positive finite float up to 10; otherwise None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        score = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(score) or score <= 0 or score > 10:
        return None
    return score


def _search_result(item: dict, title_type: TitleType) -> SearchResult:
    return SearchResult(
        **_common_fields(item, title_type),
        popularity=_parse_popularity(item.get("popularity")),
    )


def _discover_page(
    body: dict,
    title_type_for: Callable[[dict], TitleType],
) -> DiscoverPage:
    """Parse a discover/trending page body into a DiscoverPage.

    Each item that fails to parse is skipped so one bad item never
    fails the whole page.
    """
    results = body.get("results")
    if not isinstance(results, list):
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
    page = _parse_int(body.get("page"))
    total_pages = _parse_int(body.get("total_pages"))
    items: list[SearchResult] = []
    for item in results:
        try:
            items.append(_search_result(item, title_type_for(item)))
        except (TmdbError, KeyError, TypeError, ValueError, AttributeError):
            pass
    return DiscoverPage(items=items, page=page, total_pages=total_pages)


def _merge_pages(pages: list[DiscoverPage], page: int) -> DiscoverPage:
    """Union TMDB pages into one output page, sorted by popularity.

    Items are de-duplicated on (type, tmdb_id) keeping the most popular copy:
    movie and series ids overlap, so the type is part of the key. Ties sort by
    tmdb_id then type for a deterministic order. total_pages is the longest
    stream so paging never stops before the last stream.
    """
    if not pages:
        return DiscoverPage(items=[], page=page, total_pages=page)
    best: dict[tuple[TitleType, int], SearchResult] = {}
    total_pages = 0
    for discovered in pages:
        total_pages = max(total_pages, discovered.total_pages)
        for item in discovered.items:
            key = (item.type, item.tmdb_id)
            current = best.get(key)
            if current is None or item.popularity > current.popularity:
                best[key] = item
    ordered = sorted(
        best.values(),
        key=lambda item: (-item.popularity, item.tmdb_id, item.type.value),
    )
    return DiscoverPage(
        items=ordered,
        page=page,
        total_pages=min(total_pages, _MAX_DISCOVER_PAGE),
    )


def _discover_cache_key(
    path: str,
    params: dict[str, object],
    language: str,
) -> tuple[str, tuple[tuple[str, str], ...], str]:
    """A sub-request key: the path, its parameters without the API key, and the language."""
    return (
        path,
        tuple(
            sorted(
                (name, str(value))
                for name, value in params.items()
                if name != "api_key"
            )
        ),
        language,
    )


def _date_window(days: int) -> tuple[str, str]:
    """ISO dates from today (UTC) through *days* days ahead, for discover windows."""
    today = datetime.now(UTC).date()
    return today.isoformat(), (today + timedelta(days=days)).isoformat()


# /movie/upcoming's own window is not documented; a month covers the row's
# cinema releases. Verified against the live API? No (no key during the build).
_UPCOMING_WINDOW_DAYS = 30
# /tv/on_the_air shows the next seven days.
_ON_THE_AIR_WINDOW_DAYS = 7
# Every way a title can be watched, so watch_region filters by availability.
_WATCH_MONETIZATION_TYPES = "flatrate|free|ads|rent|buy"
# TMDB's discover endpoints refuse page numbers above 500 (the routes cap at it).
_MAX_DISCOVER_PAGE = 500


def _episode(item: dict) -> EpisodeDetails:
    ep_season = _parse_int(item["season_number"])
    ep_number = _parse_int(item["episode_number"])
    ep_name = _parse_optional_str(item.get("name")) or ""
    ep_air = _parse_date(item.get("air_date"))
    return EpisodeDetails(
        season_number=ep_season, episode_number=ep_number,
        name=ep_name, air_date=ep_air,
    )


def _endpoint_type(title_type: TitleType) -> str:
    return "tv" if title_type is TitleType.SERIES else title_type.value


_SERIES_STATUS = {
    "returning series": "continuing",
    "in production": "continuing",
    "planned": "upcoming",
    "pilot": "upcoming",
    "ended": "ended",
    "canceled": "ended",
    "cancelled": "ended",
}


def series_status(raw: object) -> str | None:
    """Map TMDB's tv `status` to "continuing", "ended" or "upcoming" (None if unknown)."""
    if not isinstance(raw, str):
        return None
    return _SERIES_STATUS.get(raw.strip().lower())


class TmdbClient:
    """TMDB API client with typed errors."""

    def __init__(
        self,
        api_key: str,
        language: str = "en-US",
        transport: httpx.BaseTransport | None = None,
        base_url: str = _BASE_URL,
        *,
        region: str | None = None,
        languages: Sequence[str] = (),
        cache: TtlCache | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            timeout=_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        )
        self._language = language
        self._params = {"api_key": api_key, "language": language}
        # Discover filters. Read-only in use; a tuple so it is hashable for
        # the route cache keys. Empty means "no filter" and changes nothing.
        self.discover_region = region or None
        self.discover_languages = tuple(languages)
        # Optional cache for the individual filtered Discover requests, so a
        # retry after one failed request only repeats that one. None = no
        # caching (today's behaviour for every other caller).
        self._cache = cache

    @property
    def language(self) -> str:
        """The display language this client sends with every request."""
        return self._language

    def __enter__(self) -> "TmdbClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def check(self) -> None:
        """Verify the API key by fetching /configuration."""
        self._get("/configuration")

    def _get(self, path: str, **params: object) -> dict:
        """Send GET request and map every failure."""
        try:
            response = self._client.get(path, params={**self._params, **params})
        except httpx.HTTPError:
            raise TmdbError(TmdbErrorKind.NETWORK) from None
        return self._process(response)

    def _process(self, response: httpx.Response) -> dict:
        if response.status_code == 200:
            try:
                body = response.json()
            except (ValueError, TypeError):
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE) from None
            if not isinstance(body, dict):
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
            return body
        if response.status_code >= 500:
            raise TmdbError(TmdbErrorKind.NETWORK)
        if response.status_code == 401:
            raise TmdbError(TmdbErrorKind.UNAUTHORIZED)
        if response.status_code == 404:
            raise TmdbError(TmdbErrorKind.NOT_FOUND)
        if response.status_code == 429:
            retry_after_header = response.headers.get("Retry-After")
            retry_after: int | None = None
            if retry_after_header is not None:
                try:
                    retry_after = int(retry_after_header)
                except (ValueError, TypeError):
                    pass
            raise TmdbError(TmdbErrorKind.RATE_LIMITED, retry_after=retry_after)
        raise TmdbError(TmdbErrorKind.BAD_RESPONSE)

    def search(self, query: str, title_type: TitleType) -> list[SearchResult]:
        with _parsing():
            body = self._get(f"/search/{_endpoint_type(title_type)}", query=query)
            results = body.get("results")
            if not isinstance(results, list):
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
            return [_search_result(item, title_type) for item in results]

    def details(self, tmdb_id: int, title_type: TitleType) -> TitleDetails:
        with _parsing():
            body = self._get(
                f"/{_endpoint_type(title_type)}/{tmdb_id}",
                append_to_response="external_ids,release_dates",
            )
            fields = _common_fields(body, title_type)

            ext_ids = body.get("external_ids")
            if not isinstance(ext_ids, dict):
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
            imdb_id = _parse_optional_str(ext_ids.get("imdb_id"))
            tvdb_raw = ext_ids.get("tvdb_id")
            tvdb_id = _parse_int(tvdb_raw) if tvdb_raw not in (None, "") else None

            runtime_minutes: int | None = None
            if title_type is TitleType.MOVIE:
                runtime_minutes = _parse_runtime(body.get("runtime"))

            release_dates: ReleaseDates | None = None
            if title_type is TitleType.MOVIE:
                rd_body = body.get("release_dates")
                if isinstance(rd_body, dict):
                    release_dates = parse_release_dates(rd_body)

            seasons: list[SeasonDetails] = []
            if title_type is TitleType.SERIES:
                for season in body.get("seasons", []):
                    season_number = _parse_int(season["season_number"])
                    season_body = self._get(
                        f"/{_endpoint_type(title_type)}/{tmdb_id}/season/{season_number}",
                    )
                    seasons.append(_season(season_number, season_body))
            return TitleDetails(
                **fields, imdb_id=imdb_id, tvdb_id=tvdb_id,
                runtime_minutes=runtime_minutes, seasons=seasons,
                release_dates=release_dates,
                backdrop_path=_backdrop_path(body),
                series_status=(
                    series_status(body.get("status"))
                    if title_type is TitleType.SERIES
                    else None
                ),
                origin_country=_parse_origin_country(body),
            )

    def preview(self, tmdb_id: int, title_type: TitleType) -> TitlePreview:
        """Fetch a title preview in a single request (no per-season calls)."""
        with _parsing():
            body = self._get(f"/{_endpoint_type(title_type)}/{tmdb_id}")
            fields = _common_fields(body, title_type)
            seasons: list[SeasonSummary] = []
            if title_type is TitleType.SERIES:
                for season in body.get("seasons", []):
                    sn = _parse_int(season["season_number"])
                    ec = season.get("episode_count")
                    if not isinstance(ec, int) or isinstance(ec, bool):
                        ec = 0
                    nm = season.get("name")
                    if not isinstance(nm, str) or not nm:
                        nm = f"Season {sn}"
                    seasons.append(SeasonSummary(
                        season_number=sn,
                        episode_count=ec,
                        name=nm,
                    ))
                seasons.sort(key=lambda s: s.season_number)
            return TitlePreview(
                **fields,
                seasons=seasons,
                backdrop_path=_backdrop_path(body),
                origin_country=_parse_origin_country(body),
                vote_average=_parse_vote_average(body.get("vote_average")),
            )

    def extras(self, tmdb_id: int, title_type: TitleType) -> TitleExtras:
        """Fetch cast, crew, trailers and extra facts in one TMDB request."""
        with _parsing():
            two_letter = self._language.split("-")[0]
            appended = (
                "credits,videos,release_dates"
                if title_type is TitleType.MOVIE
                else "aggregate_credits,videos,content_ratings"
            )
            video_language = "en" if two_letter == "en" else f"{two_letter},en"
            body = self._get(
                f"/{_endpoint_type(title_type)}/{tmdb_id}",
                append_to_response=appended,
                include_video_language=video_language,
            )
            return parse_title_extras(
                body,
                title_type,
                language=two_letter,
                region=self.discover_region,
                score=_parse_vote_average(body.get("vote_average")),
            )

    def images(self, tmdb_id: int, title_type: TitleType) -> TmdbImages:
        """Fetch posters and backdrops for a title.

        Uses include_image_language with the configured language's two-letter
        code plus the null (original) language.
        """
        with _parsing():
            two_letter = self._language.split("-")[0]
            body = self._get(
                f"/{_endpoint_type(title_type)}/{tmdb_id}/images",
                include_image_language=f"{two_letter},null",
            )
            return TmdbImages(
                posters=_tmdb_images(body, "posters", "w342"),
                backdrops=_tmdb_images(body, "backdrops", "w780"),
            )

    def release_dates(self, tmdb_id: int) -> ReleaseDates:
        """Fetch release dates for a movie by TMDB ID."""
        with _parsing():
            body = self._get(f"/movie/{tmdb_id}/release_dates")
            return parse_release_dates(body)

    # ── Discover filters ──────────────────────────────────────────────

    @property
    def _filters_active(self) -> bool:
        return self.discover_region is not None or bool(self.discover_languages)

    def _region_params(self, title_type: TitleType) -> dict[str, str]:
        """Region parameters: `region` for movies, `watch_region` for TV.

        TMDB documents `region` on movie endpoints only; TV availability is
        filtered with `watch_region`, which needs monetisation types.
        """
        if self.discover_region is None:
            return {}
        if title_type is TitleType.SERIES:
            return {
                "watch_region": self.discover_region,
                "with_watch_monetization_types": _WATCH_MONETIZATION_TYPES,
            }
        return {"region": self.discover_region}

    def _language_params(self) -> list[dict[str, str]]:
        """One parameter set per selected language, or one unfiltered set."""
        if not self.discover_languages:
            return [{}]
        return [
            {"with_original_language": code} for code in self.discover_languages
        ]

    def _discover_page_request(
        self,
        title_type: TitleType,
        params: dict[str, object],
    ) -> DiscoverPage:
        """One filtered discover request, served from and stored in the cache.

        The key is the path, every parameter except the API key, and the display
        language. Only a successful, fully parsed page is stored, so a failed
        request can never leave half a row behind.
        """
        path = f"/discover/{_endpoint_type(title_type)}"
        cache = self._cache
        cache_key = None
        if cache is not None:
            cache_key = _discover_cache_key(path, params, self._language)
            cached = cache.get(cache_key)
            if isinstance(cached, DiscoverPage):
                return cached
        with _parsing():
            body = self._get(path, **params)
            result = _discover_page(body, lambda _item, t=title_type: t)
        if cache is not None and cache_key is not None:
            cache.set(cache_key, result)
        return result

    def _discover_merged(
        self,
        page: int,
        streams: list[tuple[TitleType, dict[str, object]]],
    ) -> DiscoverPage:
        """Fetch one discover page per stream and language, merged by popularity.

        TMDB page number equals the output page number. A stream that answers
        NOT_FOUND past its last page (only asked for page > 1) contributes
        nothing, so a short language never loses the other languages' results.

        The row is all-or-nothing: if any request fails the whole row fails, and
        no partial row is returned or cached. Successful requests stay cached
        (when the client has a cache), so a retry only repeats the failed ones.
        """
        pages: list[DiscoverPage] = []
        for title_type, stream_params in streams:
            for language_params in self._language_params():
                params: dict[str, object] = {
                    "sort_by": "popularity.desc",
                    "page": page,
                    "include_adult": "false",
                    **stream_params,
                    **self._region_params(title_type),
                    **language_params,
                }
                try:
                    pages.append(self._discover_page_request(title_type, params))
                except TmdbError as exc:
                    if exc.kind is TmdbErrorKind.NOT_FOUND and page > 1:
                        continue
                    raise
        return _merge_pages(pages, page)

    # ── Rows ─────────────────────────────────────────────────────────

    def trending(self, page: int = 1) -> DiscoverPage:
        if self._filters_active:
            return self._discover_merged(
                page,
                [(TitleType.MOVIE, {}), (TitleType.SERIES, {})],
            )
        with _parsing():
            body = self._get("/trending/all/week", page=page)

            def _media_type_for(item: dict) -> TitleType:
                mt = item.get("media_type")
                if mt == "movie":
                    return TitleType.MOVIE
                if mt == "tv":
                    return TitleType.SERIES
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE)

            return _discover_page(body, _media_type_for)

    def popular(self, title_type: TitleType, page: int = 1) -> DiscoverPage:
        if self._filters_active:
            stream_params: dict[str, object] = {}
            if title_type is TitleType.MOVIE:
                stream_params["include_video"] = "false"
            return self._discover_merged(page, [(title_type, stream_params)])
        with _parsing():
            body = self._get(f"/{_endpoint_type(title_type)}/popular", page=page)
            return _discover_page(body, lambda _item: title_type)

    def upcoming_movies(self, page: int = 1) -> DiscoverPage:
        if self._filters_active:
            start, end = _date_window(_UPCOMING_WINDOW_DAYS)
            return self._discover_merged(
                page,
                [(
                    TitleType.MOVIE,
                    {
                        "include_video": "false",
                        "with_release_type": "2|3",
                        "release_date.gte": start,
                        "release_date.lte": end,
                    },
                )],
            )
        with _parsing():
            body = self._get("/movie/upcoming", page=page)
            return _discover_page(body, lambda _item: TitleType.MOVIE)

    def on_the_air(self, page: int = 1) -> DiscoverPage:
        if self._filters_active:
            start, end = _date_window(_ON_THE_AIR_WINDOW_DAYS)
            return self._discover_merged(
                page,
                [(TitleType.SERIES, {"air_date.gte": start, "air_date.lte": end})],
            )
        with _parsing():
            body = self._get("/tv/on_the_air", page=page)
            return _discover_page(body, lambda _item: TitleType.SERIES)

    def genres(self, title_type: TitleType) -> list[Genre]:
        with _parsing():
            body = self._get(f"/genre/{_endpoint_type(title_type)}/list")
            genres_raw = body.get("genres")
            if not isinstance(genres_raw, list):
                raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
            return [
                Genre(id=_parse_int(g["id"]), name=_parse_str(g["name"]))
                for g in genres_raw
            ]

    def discover_by_genre(
        self,
        title_type: TitleType,
        genre_id: int,
        page: int = 1,
    ) -> DiscoverPage:
        if self._filters_active:
            return self._discover_merged(
                page,
                [(title_type, {"with_genres": genre_id})],
            )
        with _parsing():
            body = self._get(
                f"/discover/{_endpoint_type(title_type)}",
                with_genres=genre_id,
                sort_by="popularity.desc",
                page=page,
            )
            return _discover_page(body, lambda _item: title_type)

    def list_items(self, list_id: int) -> list[tuple[int, TitleType]]:
        """Every movie and series on a TMDB list, in list order, without duplicates."""
        with _parsing():
            collected: list[tuple[int, TitleType]] = []
            seen: set[tuple[int, TitleType]] = set()
            page = 1
            while True:
                body = self._get(f"/list/{list_id}", page=page)
                items = body.get("items")
                if not isinstance(items, list):
                    raise TmdbError(TmdbErrorKind.BAD_RESPONSE)
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    media_type = item.get("media_type")
                    if media_type == "movie":
                        title_type = TitleType.MOVIE
                    elif media_type == "tv":
                        title_type = TitleType.SERIES
                    else:
                        continue
                    item_id = item.get("id")
                    if not isinstance(item_id, int) or isinstance(item_id, bool):
                        continue
                    if item_id <= 0:
                        continue
                    pair = (item_id, title_type)
                    if pair not in seen:
                        seen.add(pair)
                        collected.append(pair)
                raw_total = body.get("total_pages")
                if (
                    not isinstance(raw_total, int)
                    or isinstance(raw_total, bool)
                    or raw_total < 1
                ):
                    raw_total = 1
                if page >= raw_total or page >= 50:
                    break
                page += 1
            return collected


def client_from_settings(
    store: SettingsStore,
    transport: httpx.BaseTransport | None = None,
    base_url: str | None = None,
    cache: TtlCache | None = None,
) -> TmdbClient:
    api_key = store.get("tmdb.api_key")
    language = store.get("tmdb.language") or "en-US"
    region = store.get("tmdb.discover_region") or None
    stored_languages = store.get("tmdb.discover_languages")
    # A stray non-list value (only possible through a non-API write) would
    # otherwise be split into one "language" per character.
    languages = tuple(stored_languages) if isinstance(stored_languages, list) else ()
    if not api_key:
        raise TmdbError(TmdbErrorKind.NOT_CONFIGURED)
    return TmdbClient(
        api_key,
        language,
        transport=transport,
        base_url=_BASE_URL if base_url is None else base_url,
        region=region,
        languages=languages,
        cache=cache,
    )
