"""Cardigann adapter behind the Torznab client interface (Task 123).

Template variables follow Prowlarr's CardigannBase.GetBaseTemplateVariables
and CardigannRequestGenerator.GetRequest.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import nullcontext
from datetime import date
from typing import Any

from all_togetharr.downloads.fetch import FetchedRelease, ReleaseFetchError, ReleaseFetchErrorKind
from all_togetharr.indexers.cardigann.client import CardigannError
from all_togetharr.indexers.cardigann.definition import CardigannDefinition, DefinitionError
from all_togetharr.indexers.cardigann.detect import detect_empty_reason
from all_togetharr.indexers.cardigann.download import resolve_download
from all_togetharr.indexers.cardigann.jsonrows import parse_json_rows
from all_togetharr.indexers.cardigann.parser import parse_rows
from all_togetharr.indexers.cardigann.release_map import map_rows
from all_togetharr.indexers.cardigann.search import (
    apply_keyword_filters,
    build_query,
    build_requests,
    select_mode,
)
from all_togetharr.indexers.cardigann.selector import SelectorError
from all_togetharr.indexers.cardigann.session import fetch, login
from all_togetharr.indexers.cardigann.template import TemplateError, render
from all_togetharr.indexers.categories import CategoryMap
from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind

DOWNLOAD_MAX_BYTES = 10 * 1024 * 1024


def config_variables(
    definition: CardigannDefinition, values: Mapping[str, str], site_link: str
) -> dict[str, Any]:
    config: dict[str, Any] = {"sitelink": site_link}
    for field in definition.settings or []:
        ftype = field.type or "text"
        raw = values[field.name] if field.name in values else field.default
        if ftype in ("text", "password"):
            config[field.name] = "" if raw is None else str(raw)
        elif ftype == "checkbox":
            config[field.name] = "True" if str(raw).lower() == "true" else None
        elif ftype == "select":
            config[field.name] = "" if raw is None else str(raw)
        # info, info_cookie, info_flaresolverr, info_useragent, info_category_8000, ... are skipped
    return config


def base_variables(config: dict[str, Any], *, today: date) -> dict[str, Any]:
    return {
        "Config": config,
        "True": "True",
        "False": None,
        "Today": {"Year": str(today.year)},
    }


def modes_for(definition: CardigannDefinition) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mode, params in (definition.caps.modes or {}).items():
        if isinstance(params, Mapping):
            params = list(params.keys())
        out[mode] = {str(p).lower(): True for p in (params or [])}
    return {"modes": out}


def caps_for(definition: CardigannDefinition, category_map: CategoryMap) -> Caps:
    modes = definition.caps.modes or {}
    return Caps(
        movie_search_params=frozenset(str(p).lower() for p in modes.get("movie-search") or []),
        tv_search_params=frozenset(str(p).lower() for p in modes.get("tv-search") or []),
        categories=category_map.newznab_ids(),
    )


def episode_token(season: int | None, episode: int | None, air_date: date | None) -> str:
    if air_date is not None:
        return f"{air_date.year:04d}.{air_date.month:02d}.{air_date.day:02d}"
    if season is None or season == 0:
        return ""
    if episode is None:
        return f"S{season:02d}"
    return f"S{season:02d}E{episode:02d}"


def keywords_of(query: Mapping[str, str]) -> str:
    parts: list[str] = []
    for key in ("Q", "Series", "Movie", "Year", "Episode"):
        value = query.get(key, "")
        if value and str(value).strip():
            parts.append(str(value))
    return " ".join(parts)


def to_torznab_error(exc: Exception) -> TorznabError:
    if isinstance(exc, CardigannError):
        return TorznabError(exc.kind, detail=exc.detail)
    if isinstance(exc, (DefinitionError, TemplateError, SelectorError, LookupError)):
        return TorznabError(TorznabErrorKind.DEFINITION, detail=str(exc))
    return TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=str(exc))


def _fetch_kind(exc: CardigannError) -> str:
    if exc.kind == "unreachable":
        return ReleaseFetchErrorKind.UNREACHABLE
    if exc.kind in ("unauthorized", "captcha_failed"):
        return ReleaseFetchErrorKind.UNAUTHORIZED
    if exc.kind == "rate_limited":
        return ReleaseFetchErrorKind.RATE_LIMITED
    if exc.kind == "bad_response" and (exc.detail or "").startswith("response larger than"):
        return ReleaseFetchErrorKind.TOO_LARGE
    return ReleaseFetchErrorKind.BAD_RESPONSE


def _form_data(inputs: list[tuple[str, str]]) -> dict[str, str | list[str]]:
    """Form fields with repeated keys kept, in order (httpx sends a list as repeated fields)."""
    data: dict[str, str | list[str]] = {}
    for key, value in inputs:
        if key in data:
            current = data[key]
            data[key] = [*current, value] if isinstance(current, list) else [current, value]
        else:
            data[key] = value
    return data


SECRET_SETTING_NAMES = frozenset({"cookie", "apikey", "passkey", "rsskey"})
_ADAPTER_ERRORS = (
    CardigannError, DefinitionError, TemplateError, SelectorError, LookupError, ValueError
)


class CardigannIndexer:
    """A Cardigann definition behind the Torznab client interface."""

    def __init__(self, definition, values: Mapping[str, str], client, *, pacer=None,
                 flaresolverr=None, session=None, today: date | None = None) -> None:
        self.definition = definition
        self.values = values
        self.client = client
        self.pacer = pacer
        self.flaresolverr = flaresolverr
        self.category_map = CategoryMap(definition)
        self._config = config_variables(definition, values, client.site_link)
        self._login_config = {k: ("" if v is None else str(v)) for k, v in self._config.items()}
        self._today = today or date.today()
        self._logged_in = False
        self._expires_at = session.expires_at if session is not None else None
        if session is not None:
            client.load_session(session)
            self._logged_in = True

    def __enter__(self):
        return self

    def __exit__(self, *args) -> None:
        self.close()

    def close(self) -> None:
        self.client.close()

    def export_session(self):
        return self.client.export_session(self._expires_at)

    @property
    def secrets(self) -> list[str]:
        out: list[str] = []
        for setting in self.definition.settings or []:
            ftype = setting.type or "text"
            if ftype != "password" and setting.name.lower() not in SECRET_SETTING_NAMES:
                continue
            raw = self.values[setting.name] if setting.name in self.values else setting.default
            if raw is None:
                continue
            text = str(raw)
            if text.strip():
                out.append(text)
        return out

    def caps(self) -> Caps:
        return caps_for(self.definition, self.category_map)

    def search_tv(self, caps, *, query, imdb_id=None, tvdb_id=None, season=None, episode=None,
                  air_date: date | None = None, categories=None) -> list[ReleaseItem]:
        if air_date is not None:
            token = episode_token(None, None, air_date)
            season = episode = None
        else:
            token = episode_token(season, episode, None)
        mode, params = select_mode(
            modes_for(self.definition), kind="series", imdb_id=imdb_id, tvdb_id=tvdb_id,
            season=season, episode=episode, air_date=air_date.isoformat() if air_date else None,
            keywords=query,
        )
        return self._search(mode, params, categories, episode=token if mode == "tv-search" else "")

    def search_movie(
        self, caps, *, imdb_id=None, tmdb_id=None, query, categories=None
    ) -> list[ReleaseItem]:
        mode, params = select_mode(
            modes_for(self.definition), kind="movie", imdb_id=imdb_id,
            tmdb_id=tmdb_id, year=None, keywords=query,
        )
        return self._search(mode, params, categories)

    def rss(self, categories=None) -> list[ReleaseItem]:
        return self._search("search", {}, categories, is_rss=True)

    def _search(self, mode, params, categories, *, episode: str = "", is_rss: bool = False):
        try:
            return self._run(mode, params, list(categories or []), episode, is_rss)
        except TorznabError:
            raise
        except _ADAPTER_ERRORS as exc:
            err = to_torznab_error(exc)
            if err.detail:
                err.detail = self.client.redact(err.detail)
            raise err from None

    def _send(self, method: str, url: str, **kwargs):
        with (self.pacer.slot() if self.pacer else nullcontext()):
            if self.definition.login is not None and not self._logged_in:
                blob = login(self.client, self.definition, self._login_config)
                self._expires_at = blob.expires_at
                self._logged_in = True
            resp = fetch(self.client, self.definition, self._login_config, method, url,
                         flaresolverr=self.flaresolverr, **kwargs)
        if self.pacer:
            self.pacer.note_response(resp.status_code, resp.headers.get("retry-after"))
        if resp.status_code == 429:
            raise CardigannError(TorznabErrorKind.RATE_LIMITED, "HTTP 429")
        if resp.status_code in (401, 403):
            raise CardigannError(TorznabErrorKind.UNAUTHORIZED, f"HTTP {resp.status_code}")
        if resp.status_code >= 400:
            raise CardigannError(TorznabErrorKind.BAD_RESPONSE, f"HTTP {resp.status_code}")
        return resp

    def download(self, url: str) -> FetchedRelease:
        """Fetch a release through this indexer's session: a magnet or .torrent bytes."""
        def request(method, target, *, data=None, headers=None):
            kwargs = {"follow_redirects": True}
            if data is not None:
                kwargs["data"] = data
            if headers:
                kwargs["headers"] = headers
            return self._send(method, target, **kwargs)

        cap = self.client.max_body_bytes
        self.client.max_body_bytes = DOWNLOAD_MAX_BYTES
        try:
            variables = base_variables(self._config, today=self._today)
            return resolve_download(self.definition, url, variables, request,
                                    site_link=self.client.site_link)
        except CardigannError as exc:
            raise ReleaseFetchError(_fetch_kind(exc)) from None
        except (DefinitionError, TemplateError, SelectorError, LookupError, ValueError):
            raise ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE) from None
        finally:
            self.client.max_body_bytes = cap

    def _run(self, mode, params, categories, episode, is_rss):
        d = self.definition
        search = d.search.model_dump(by_alias=True, exclude_none=True)
        # site ids are strings; YAML may give ints
        for path in search.get("paths") or []:
            if path.get("categories"):
                path["categories"] = [str(c) for c in path["categories"]]
        site_categories = self.category_map.site_categories(categories)
        query = build_query(mode, **params, categories=categories)
        if mode == "tv-search":
            query["Episode"] = episode
        query["Keywords"] = keywords_of(query)
        variables = base_variables(self._config, today=self._today)
        variables["Query"] = query
        variables["Categories"] = site_categories
        variables["Keywords"] = apply_keyword_filters(
            query["Keywords"], search.get("keywordsfilters"), variables
        )
        headers = {str(k): render(str(v[0] if isinstance(v, list) else v), variables)
                   for k, v in (search.get("headers") or {}).items()}
        response_types = [(search.get("response") or {}).get("type")] + [
            (p.get("response") or {}).get("type") for p in search.get("paths") or []]
        is_json = "json" in response_types
        no_results = (search.get("response") or {}).get("noResultsMessage")
        test_selector = d.login.test.selector if d.login and d.login.test else None
        is_id = bool(query["IMDBID"] or query["TVDBID"] or query["TMDBID"])
        items, seen = [], set()
        for req in build_requests(search, variables, base_url=self.client.site_link):
            kwargs = {"headers": headers} if headers else {}
            if req["method"] == "post":
                resp = self._send("POST", req["url"], data=_form_data(req["inputs"]), **kwargs)
            else:
                resp = self._send("GET", req["url"], **kwargs)
            # .text, so the definition's encoding applies
            body = resp.text
            reason = detect_empty_reason(body, login_test_selector=test_selector,
                                         no_results_message=no_results, is_json=is_json)
            if reason == "unauthorized":
                raise CardigannError(
                    TorznabErrorKind.UNAUTHORIZED, "search returned the login page"
                )
            if reason == "no_results":
                continue
            parse = parse_json_rows if is_json else parse_rows
            rows = parse(body, d.search, variables, language=d.language,
                         encoding=d.encoding, source=d.id)
            found, _drops = map_rows(rows, site_link=self.client.site_link,
                                     category_map=self.category_map.as_release_map(),
                                     rows_filters=(search.get("rows") or {}).get("filters"),
                                     keywords=variables["Keywords"], is_rss_search=is_rss,
                                     is_id_search=is_id, language=d.language)
            for item in found:                                  # first wins across paths
                if item.guid not in seen:
                    seen.add(item.guid)
                    items.append(item)
        return items
