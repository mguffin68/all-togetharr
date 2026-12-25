"""Map Cardigann row dicts to the shared :class:`ReleaseItem`.

The row dicts come from :func:`cardigann.parser.parse_rows` and
:func:`cardigann.jsonrows.parse_json_rows`: field name -> string value, with
the scratch ``_`` fields already removed.  This module is the Python
counterpart of Prowlarr's ``CardigannParser.ParseFields``: it resolves the
links against the site link, derives the guid, parses sizes and counts, turns
the volume factors into indexer flags and maps the site category through the
category map.  Unknown keys are ignored.
"""

from __future__ import annotations

import collections
import math
from typing import Any
from urllib.parse import urljoin

from all_togetharr.indexers.cardigann.dates import DateParseError, from_unknown
from all_togetharr.indexers.cardigann.filters import release_matches_query
from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.indexers.torznab import _normalise_imdb

__all__ = ["coerce_int", "map_row", "map_rows", "parse_size"]

_NUMBER_CHARS = frozenset("0123456789.,")
_SIZE_UNITS = (
    ("kb", 1024),
    ("mb", 1024**2),
    ("gb", 1024**3),
    ("tb", 1024**4),
)


def parse_size(text: str | None) -> int | None:
    """``ParseUtil.GetBytes`` — "2.8 GB" -> 3006477107.

    The number is every digit, dot and comma in the value and the unit is
    every letter, so a scraped cell that ran the seeding counts into the size
    ("2.8 GB8688") still parses.  A value with both separators drops the
    comma, otherwise the comma is the decimal separator.  Anything without a
    usable number is ``None`` instead of Prowlarr's exception.
    """
    if not text:
        return None
    number = "".join(char for char in text if char in _NUMBER_CHARS)
    unit = "".join(char for char in text if char.isalpha()).lower().replace("i", "")
    if not number:
        return None
    if "," in number and "." in number:
        number = number.replace(",", "")
    else:
        number = number.replace(",", ".")
    try:
        value = float(number)
    except ValueError:
        return None
    multiplier = 1
    for suffix, factor in _SIZE_UNITS:
        if suffix in unit:
            multiplier = factor
            break
    return int(value * multiplier)


def coerce_int(text: str | None) -> int | None:
    """``ParseUtil.CoerceInt`` — "1,234" -> 1234, no digits -> ``None``."""
    if not text:
        return None
    digits = "".join(char for char in text if char in "0123456789")
    if not digits:
        return None
    return int(digits)


def _coerce_float(text: str | None) -> float | None:
    if text is None:
        return None
    try:
        value = float(text.strip())
    except (ValueError, AttributeError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _volume_flags(row: dict[str, str]) -> frozenset[str]:
    """The indexer flags, exactly as the Torznab parser derives them."""
    flags: list[str] = []
    download_vf = _coerce_float(row.get("downloadvolumefactor"))
    if download_vf is not None:
        if download_vf == 0:
            flags.append("freeleech")
        elif download_vf == 0.5:
            flags.append("halfleech")
    upload_vf = _coerce_float(row.get("uploadvolumefactor"))
    if upload_vf is not None and upload_vf == 2:
        flags.append("doubleupload")
    return frozenset(flags)


def _category_ids(
    row: dict[str, str], category_map: Any
) -> tuple[int, ...]:
    if not category_map:
        return ()
    raw = row.get("category")
    if raw is None:
        return ()
    return tuple(category_map.get(raw.strip(), ()))


def map_row(
    row: dict[str, str],
    *,
    site_link: str,
    category_map: Any = None,
    language: str | None = None,
) -> tuple[ReleaseItem | None, str | None]:
    """Map one row to a :class:`ReleaseItem`, or to a drop reason."""
    title = (row.get("title") or "").strip()
    if not title:
        return None, "no_title"

    details = row.get("details")
    info_url = urljoin(site_link, details) if details else None

    download_url: str | None = None
    magnet_url: str | None = None
    download = row.get("download")
    if download:
        if download.startswith("magnet:"):
            magnet_url = download
        else:
            download_url = urljoin(site_link, download)
    magnet = row.get("magnet")
    if magnet:
        magnet_url = magnet

    if download_url is None and magnet_url is None and info_url is None:
        return None, "no_link"

    guid = download_url or magnet_url or info_url or ""

    seeders = coerce_int(row.get("seeders"))
    leechers = coerce_int(row.get("leechers"))
    if seeders is not None and leechers is not None:
        peers: int | None = seeders + leechers
    else:
        peers = seeders if seeders is not None else leechers

    published_at = None
    date_value = row.get("date")
    if date_value:
        try:
            published_at = from_unknown(date_value, language=language)
        except DateParseError:
            published_at = None

    return (
        ReleaseItem(
            guid=guid,
            title=title,
            size_bytes=parse_size(row.get("size")),
            seeders=seeders,
            peers=peers,
            download_url=download_url,
            magnet_url=magnet_url,
            published_at=published_at,
            info_url=info_url,
            flags=_volume_flags(row),
            imdb_id=_normalise_imdb(row.get("imdbid") or row.get("imdb")),
            tmdb_id=coerce_int(row.get("tmdbid")),
            categories=_category_ids(row, category_map),
            tvdb_id=coerce_int(row.get("tvdbid")),
            description=row.get("description") or None,
            minimum_ratio=_coerce_float(row.get("minimumratio")),
            minimum_seedtime_seconds=coerce_int(row.get("minimumseedtime")),
            files=coerce_int(row.get("files")),
            grabs=coerce_int(row.get("grabs")),
        ),
        None,
    )


def _filter_name(entry: Any) -> str | None:
    if isinstance(entry, dict):
        return entry.get("name")
    return getattr(entry, "name", None)


def map_rows(
    rows: Any,
    *,
    site_link: str,
    category_map: Any = None,
    rows_filters: Any = None,
    keywords: str | None = None,
    is_rss_search: bool = False,
    is_id_search: bool = False,
    language: str | None = None,
) -> tuple[list[ReleaseItem], collections.Counter[str]]:
    """Map every row, counting drops by reason, then apply ``andmatch``."""
    items: list[ReleaseItem] = []
    drops: collections.Counter[str] = collections.Counter()
    andmatch = any(_filter_name(entry) == "andmatch" for entry in rows_filters or ())
    for row in rows:
        item, reason = map_row(
            row, site_link=site_link, category_map=category_map, language=language
        )
        if item is None:
            drops[reason or "unknown"] += 1
            continue
        if andmatch and not release_matches_query(
            item.title,
            item.description,
            keywords,
            is_rss_search=is_rss_search,
            is_id_search=is_id_search,
        ):
            drops["andmatch"] += 1
            continue
        items.append(item)
    return items, drops
