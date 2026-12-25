"""Query-variable helpers for Cardigann-style indexer searches.

``build_query`` renders the inner ``.Query`` mapping for a search mode and
``select_mode`` picks the most specific mode an indexer advertises, with the
parameters that go with it. Both are pure functions: no I/O and no imports
from other project modules.

The request-building helpers (``encode_path``, ``render_path``,
``apply_keyword_filters``, ``collect_inputs`` and ``build_requests``) render
and assemble the search requests a definition declares: the path templates,
the keyword filters, the search- and path-level inputs, and the category
filter on each path. They are pure functions too: no network, no database,
no file I/O.
"""

import re
from collections.abc import Mapping, Sequence
from typing import Any
from urllib.parse import quote, quote_plus, urljoin

from all_togetharr.indexers.cardigann.filters import apply_filters
from all_togetharr.indexers.cardigann.template import render

__all__ = [
    "build_query",
    "select_mode",
    "encode_path",
    "render_path",
    "apply_keyword_filters",
    "collect_inputs",
    "build_requests",
]

# A daily-series air date (``YYYY-MM-DD`` or ``YYYY/MM/DD``) rides as the
# episode token; any other string episode is a number in disguise.
_DATE_EPISODE = re.compile(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}")

_MODES = ("search", "tv-search", "movie-search")

_KEYS: tuple[str, ...] = (
    "Type", "Q", "Categories", "Limit", "Offset", "Extended", "APIKey", "Genre",
    "Movie", "Year", "IMDBID", "IMDBIDShort", "TMDBID",
    "Series", "Ep", "Season", "TVDBID", "TVRageID", "TVMazeID", "TraktID",
    "DoubanID", "Episode",
    "Album", "Artist", "Label", "Track",
    "Author", "Title", "Publisher",
)


def _text(value: object) -> str:
    """Render a query value as a string; ``None`` becomes ``""``."""
    return "" if value is None else str(value)


def _apply_imdb(query: dict[str, str], imdb_id: object) -> None:
    """Fill ``IMDBID``/``IMDBIDShort``, normalising a bare number to ``tt…``."""
    if imdb_id is None:
        return
    imdb = str(imdb_id)
    if imdb.startswith("tt"):
        query["IMDBID"] = imdb
        query["IMDBIDShort"] = imdb[2:]
    else:
        query["IMDBID"] = f"tt{imdb}"
        query["IMDBIDShort"] = imdb


def _apply_tv(query: dict[str, str], params: dict[str, object]) -> None:
    season = params.get("season")
    episode = params.get("episode")
    query["Season"] = _text(season)
    if isinstance(episode, str) and _DATE_EPISODE.fullmatch(episode):
        # A daily-series air date rides as the episode token.
        query["Episode"] = episode
    else:
        query["Ep"] = _text(episode)
        if season is not None and episode is not None:
            query["Episode"] = f"S{int(season):02d}E{int(episode):02d}"
    query["Year"] = _text(params.get("year"))
    query["TVDBID"] = _text(params.get("tvdb_id"))
    query["TMDBID"] = _text(params.get("tmdb_id"))
    query["TVRageID"] = _text(params.get("tvrage_id"))
    query["TVMazeID"] = _text(params.get("tvmaze_id"))
    query["TraktID"] = _text(params.get("trakt_id"))
    query["DoubanID"] = _text(params.get("douban_id"))
    _apply_imdb(query, params.get("imdb_id"))


def _apply_movie(query: dict[str, str], params: dict[str, object]) -> None:
    query["Year"] = _text(params.get("year"))
    query["TMDBID"] = _text(params.get("tmdb_id"))
    query["TraktID"] = _text(params.get("trakt_id"))
    query["DoubanID"] = _text(params.get("douban_id"))
    _apply_imdb(query, params.get("imdb_id"))


def build_query(kind: str, **params: object) -> dict[str, str]:
    """Return the inner ``.Query`` mapping for ``kind``.

    Every key of the mapping is always present and every value is a string;
    keys with no value are the empty string. ``kind`` is one of
    ``"search"``, ``"tv-search"`` or ``"movie-search"``.
    """
    if kind not in _MODES:
        raise ValueError(f"unsupported search mode: {kind!r}")
    query = dict.fromkeys(_KEYS, "")
    query["Type"] = kind.replace("-", "").lower()
    query["Q"] = _text(params.get("keywords"))
    categories = params.get("categories") or []
    if isinstance(categories, str):
        query["Categories"] = categories
    else:
        query["Categories"] = ",".join(str(category) for category in categories)
    query["Limit"] = _text(params.get("limit"))
    query["Offset"] = _text(params.get("offset"))
    query["Extended"] = "1" if params.get("extended") else ""
    query["APIKey"] = _text(params.get("apikey"))
    query["Genre"] = _text(params.get("genre"))
    if kind == "tv-search":
        _apply_tv(query, params)
    elif kind == "movie-search":
        _apply_movie(query, params)
    return query


def _modes_of(caps: Mapping[str, object]) -> Mapping[str, object]:
    modes = caps.get("modes")
    return modes if isinstance(modes, Mapping) else {}


def _advertised(block: object, name: str) -> bool:
    """True when the mode block advertises ``name`` (or its ``x-id`` spelling)."""
    if not isinstance(block, Mapping):
        return False
    hyphenated = f"{name[:-2]}-id"
    return bool(block.get(name) or block.get(hyphenated))


def _tv_params(
    keywords: str | None,
    season: int | None,
    episode: int | None,
    air_date: str | None,
    ids: dict[str, object],
) -> dict[str, object]:
    """Common keyword/id extras for a tv-search, plus season/episode handling."""
    params = dict(ids)
    if keywords:
        params["keywords"] = keywords
    if air_date and season is None:
        # Daily series: the air date rides as the episode token.
        params["episode"] = str(air_date).replace("-", "/")
    else:
        if season is not None:
            params["season"] = season
        if episode is not None:
            params["episode"] = episode
    return params


def _series_fallback(
    keywords: str | None,
    season: int | None,
    episode: int | None,
    air_date: str | None,
) -> tuple[str, dict[str, object]]:
    """Plain search for a series, baking season/episode into the keywords."""
    if not keywords:
        return ("search", {})
    suffix = ""
    if season is not None and episode is not None:
        suffix = f"S{int(season):02d}E{int(episode):02d}"
    elif season is not None:
        suffix = f"S{int(season):02d}"
    elif air_date:
        suffix = str(air_date)
    keywords = f"{keywords} {suffix}" if suffix else keywords
    return ("search", {"keywords": keywords})


def _select_series(
    modes: Mapping[str, object],
    *,
    imdb_id: str | None,
    tvdb_id: int | str | None,
    season: int | None,
    episode: int | None,
    air_date: str | None,
    keywords: str | None,
) -> tuple[str, dict[str, object]]:
    if "tv-search" in modes:
        block = modes["tv-search"]
        if tvdb_id and _advertised(block, "tvdbid"):
            ids = {"tvdb_id": tvdb_id}
            return ("tv-search", _tv_params(keywords, season, episode, air_date, ids))
        if imdb_id and _advertised(block, "imdbid"):
            ids = {"imdb_id": imdb_id}
            return ("tv-search", _tv_params(keywords, season, episode, air_date, ids))
        # Neither advertised id matched: a keyword tv-search still beats
        # baking season/episode into a plain-search fallback.
        if keywords:
            return ("tv-search", _tv_params(keywords, season, episode, air_date, {}))
    return _series_fallback(keywords, season, episode, air_date)


def _select_movie(
    modes: Mapping[str, object],
    *,
    imdb_id: str | None,
    tmdb_id: int | str | None,
    year: int | str | None,
    keywords: str | None,
) -> tuple[str, dict[str, object]]:
    if "movie-search" in modes:
        block = modes["movie-search"]
        params: dict[str, object] = {}
        if keywords:
            params["keywords"] = keywords
        if year is not None:
            params["year"] = year
        if imdb_id and _advertised(block, "imdbid"):
            params["imdb_id"] = imdb_id
            return ("movie-search", params)
        if tmdb_id and _advertised(block, "tmdbid"):
            params["tmdb_id"] = tmdb_id
            return ("movie-search", params)
        if keywords:
            return ("movie-search", params)
        return ("search", {})
    if keywords:
        keywords = f"{keywords} {year}" if year is not None else keywords
        return ("search", {"keywords": keywords})
    return ("search", {})


def select_mode(
    caps: Mapping[str, object],
    *,
    kind: str,
    imdb_id: str | None = None,
    tmdb_id: int | str | None = None,
    tvdb_id: int | str | None = None,
    season: int | None = None,
    episode: int | None = None,
    air_date: str | None = None,
    year: int | str | None = None,
    keywords: str | None = None,
) -> tuple[str, dict[str, object]]:
    """Pick the search mode for ``kind`` and the parameters that go with it.

    ``caps`` maps mode names to their advertised parameter blocks; the most
    specific identifier the indexer advertises wins. Returns
    ``(mode, params)`` where ``params`` can be splatted into
    ``build_query(mode, **params)``.
    """
    modes = _modes_of(caps)
    if kind == "series":
        return _select_series(
            modes,
            imdb_id=imdb_id,
            tvdb_id=tvdb_id,
            season=season,
            episode=episode,
            air_date=air_date,
            keywords=keywords,
        )
    if kind == "movie":
        return _select_movie(
            modes,
            imdb_id=imdb_id,
            tmdb_id=tmdb_id,
            year=year,
            keywords=keywords,
        )
    if kind == "search":
        return ("search", {"keywords": keywords} if keywords else {})
    raise ValueError(f"unsupported kind: {kind!r}")


# --------------------------------------------------------------------------
# search request building (Task 115b)
# --------------------------------------------------------------------------


def encode_path(rendered: str) -> str:
    """Percent-encode a rendered path, leaving ``/ : ? & = %`` intact.

    A space becomes ``%20``; an already-encoded ``%20`` in a literal survives
    because ``%`` is in the safe set.  Encoding happens after rendering, which
    is our equivalent of Prowlarr's ``UrlEncode`` plus ``+`` -> ``%20``.
    """
    return quote(rendered, safe="/:?&=%")


def render_path(path_template: str, variables: dict[str, Any]) -> str:
    """Render ``path_template`` and percent-encode it; ``""`` when it renders empty."""
    rendered = render(path_template, variables)
    if not rendered:
        return ""
    return encode_path(rendered)


def apply_keyword_filters(
    keywords: str,
    filters: Sequence[Any] | None,
    variables: dict[str, Any] | None,
) -> str:
    """Run a definition's ``keywordsfilters`` over the keyword before it is
    put into any template.  Empty or missing filters leave the keyword alone.
    """
    if not filters:
        return keywords
    return apply_filters(keywords, filters, variables)


def _render_input_value(value: Any, variables: dict[str, Any]) -> str:
    return render(value if isinstance(value, str) else str(value), variables)


def _collect_inputs_one(
    inputs: Mapping[str, Any],
    variables: dict[str, Any],
    allow_empty: bool,
) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for key, value in inputs.items():
        rendered = _render_input_value(value, variables)
        if key == "$raw":
            # Each ``&``-separated part splits once on ``=``; the key is used
            # as-is and a part with an empty key is skipped.  A part is added
            # even when its value is empty.
            for part in rendered.split("&"):
                parts = part.split("=", 1)
                raw_key = parts[0]
                if not raw_key:
                    continue
                raw_value = parts[1] if len(parts) == 2 else ""
                entries.append((raw_key, raw_value))
            continue
        if rendered.strip() or allow_empty:
            entries.append((key, rendered))
    return entries


def collect_inputs(
    search_inputs: Mapping[str, Any] | None,
    path_inputs: Mapping[str, Any] | None,
    variables: dict[str, Any],
    *,
    inherit: bool = True,
    allow_empty: bool = False,
) -> list[tuple[str, str]]:
    """Merge search-level and path-level inputs, search level first.

    Each entry is ``(key, rendered_value)`` in insertion order, rendered with
    :func:`render` and not percent-encoded (encoding happens when the query
    string is assembled).  Duplicate keys are allowed and kept in order.  A
    ``$raw`` entry is split on ``&`` and each part on the first ``=``; a part
    with an empty key is skipped and a part is added even when its value is
    empty.  Any other input whose rendered value is empty or only
    whitespace is skipped unless ``allow_empty`` is true (the definition's
    ``allowEmptyInputs``; Prowlarr checks ``IsNotNullOrWhiteSpace``).
    """
    entries: list[tuple[str, str]] = []
    if inherit and search_inputs:
        entries.extend(_collect_inputs_one(search_inputs, variables, allow_empty))
    if path_inputs:
        entries.extend(_collect_inputs_one(path_inputs, variables, allow_empty))
    return entries


def _categories_of(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    return [value]


def _get(block: Any, key: str, default: Any = None) -> Any:
    if isinstance(block, Mapping):
        return block.get(key, default)
    return getattr(block, key, default)


def _path_categories(path: Mapping[str, Any], variables: dict[str, Any]) -> list[Any] | None:
    """The ``.Categories`` this path renders with, or None when the path is skipped.

    Mirrors Prowlarr: with no path categories, or no search categories, the
    path keeps the full list. Otherwise the path runs only when the lists
    intersect (inverted by a leading "!"), and renders with the intersection
    in the search's order. Values compare as strings (YAML gives ints, the
    category map gives strings); the returned items are the search's own.
    """
    categories = _get(path, "categories")
    if not isinstance(categories, (list, tuple)):
        categories = [categories] if categories is not None else []
    search = _categories_of(variables.get("Categories"))
    if not categories or not search:
        return search
    wanted = {str(c) for c in categories}
    has = any(str(c) in wanted for c in search)
    if str(categories[0]) == "!":
        has = not has
    if not has:
        return None
    return [c for c in search if str(c) in wanted]


def _method_of(value: Any) -> str:
    return "post" if str(value or "").lower() == "post" else "get"


def build_requests(
    search_block: Mapping[str, Any],
    variables: dict[str, Any],
    *,
    base_url: str,
    method: str | None = None,
) -> list[dict[str, Any]]:
    """Build the search requests for a search block, in order.

    For each path in ``search_block["paths"]`` (or the single
    ``search_block["path"]``), in order, produce
    ``{"url": <absolute url>, "method": "get" or "post", "inputs": [(k, v), ...]}``.
    The url is :func:`render_path` resolved against ``base_url`` with
    :func:`urllib.parse.urljoin`, plus a query string for GET requests with
    inputs (the definition's ``queryseparator`` when given, default ``&``).
    A path whose ``categories`` filter does not intersect the search's
    categories is skipped entirely.  For GET requests, a url identical
    to an earlier emitted GET url is emitted once, first occurrence
    wins; POST requests are never deduped, since their bodies may
    differ.  The query separator is the path's ``queryseparator``, else
    the search block's, else ``"&"``.
    """
    paths = _get(search_block, "paths")
    if paths:
        path_list = list(paths)
    elif _get(search_block, "path"):
        path_list = [{"path": _get(search_block, "path")}]
    else:
        path_list = []

    default_separator = _get(search_block, "queryseparator") or "&"
    allow_empty = bool(_get(search_block, "allowEmptyInputs", False))
    search_inputs = _get(search_block, "inputs")

    seen: set[str] = set()
    requests: list[dict[str, Any]] = []
    for path in path_list:
        path_categories = _path_categories(path, variables)
        if path_categories is None:
            continue
        path_variables = {**variables, "Categories": path_categories}
        url = urljoin(base_url, render_path(_get(path, "path", ""), path_variables))
        effective_method = (
            _method_of(method) if method is not None else _method_of(_get(path, "method"))
        )
        inputs = collect_inputs(
            search_inputs,
            _get(path, "inputs"),
            path_variables,
            inherit=_get(path, "inheritinputs", True),
            allow_empty=allow_empty,
        )
        if effective_method == "get" and inputs:
            separator = _get(path, "queryseparator") or default_separator
            query = separator.join(
                f"{quote_plus(key)}={quote_plus(value)}" for key, value in inputs
            )
            url += "?" + query
        if effective_method == "get":
            # Prowlarr dedupes only GET requests, and only against
            # earlier GET urls (``CardigannRequestGenerator.cs``): two
            # POSTs to the same url may carry different bodies.
            if url in seen:
                continue
            seen.add(url)
        requests.append({"url": url, "method": effective_method, "inputs": inputs})
    return requests
