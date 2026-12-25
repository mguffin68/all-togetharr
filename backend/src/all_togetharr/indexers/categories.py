"""Newznab standard categories, copied from Prowlarr's src/NzbDrone.Core/Indexers/NewznabStandardCategory.cs (develop, commit 88502cd020, 2025-06-11), and the Cardigann site-category mapping from IndexerCapabilitiesCategories.cs / CardigannBase.cs."""  # noqa: E501

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

STANDARD_CATEGORIES: tuple[tuple[int, str, int | None], ...] = (
    (1000, 'Console', None),
    (1010, 'Console/NDS', 1000),
    (1020, 'Console/PSP', 1000),
    (1030, 'Console/Wii', 1000),
    (1040, 'Console/XBox', 1000),
    (1050, 'Console/XBox 360', 1000),
    (1060, 'Console/Wiiware', 1000),
    (1070, 'Console/XBox 360 DLC', 1000),
    (1080, 'Console/PS3', 1000),
    (1090, 'Console/Other', 1000),
    (1110, 'Console/3DS', 1000),
    (1120, 'Console/PS Vita', 1000),
    (1130, 'Console/WiiU', 1000),
    (1140, 'Console/XBox One', 1000),
    (1180, 'Console/PS4', 1000),
    (2000, 'Movies', None),
    (2010, 'Movies/Foreign', 2000),
    (2020, 'Movies/Other', 2000),
    (2030, 'Movies/SD', 2000),
    (2040, 'Movies/HD', 2000),
    (2045, 'Movies/UHD', 2000),
    (2050, 'Movies/BluRay', 2000),
    (2060, 'Movies/3D', 2000),
    (2070, 'Movies/DVD', 2000),
    (2080, 'Movies/WEB-DL', 2000),
    (2090, 'Movies/x265', 2000),
    (3000, 'Audio', None),
    (3010, 'Audio/MP3', 3000),
    (3020, 'Audio/Video', 3000),
    (3030, 'Audio/Audiobook', 3000),
    (3040, 'Audio/Lossless', 3000),
    (3050, 'Audio/Other', 3000),
    (3060, 'Audio/Foreign', 3000),
    (4000, 'PC', None),
    (4010, 'PC/0day', 4000),
    (4020, 'PC/ISO', 4000),
    (4030, 'PC/Mac', 4000),
    (4040, 'PC/Mobile-Other', 4000),
    (4050, 'PC/Games', 4000),
    (4060, 'PC/Mobile-iOS', 4000),
    (4070, 'PC/Mobile-Android', 4000),
    (5000, 'TV', None),
    (5010, 'TV/WEB-DL', 5000),
    (5020, 'TV/Foreign', 5000),
    (5030, 'TV/SD', 5000),
    (5040, 'TV/HD', 5000),
    (5045, 'TV/UHD', 5000),
    (5050, 'TV/Other', 5000),
    (5060, 'TV/Sport', 5000),
    (5070, 'TV/Anime', 5000),
    (5080, 'TV/Documentary', 5000),
    (5090, 'TV/x265', 5000),
    (6000, 'XXX', None),
    (6010, 'XXX/DVD', 6000),
    (6020, 'XXX/WMV', 6000),
    (6030, 'XXX/XviD', 6000),
    (6040, 'XXX/x264', 6000),
    (6045, 'XXX/UHD', 6000),
    (6050, 'XXX/Pack', 6000),
    (6060, 'XXX/ImageSet', 6000),
    (6070, 'XXX/Other', 6000),
    (6080, 'XXX/SD', 6000),
    (6090, 'XXX/WEB-DL', 6000),
    (7000, 'Books', None),
    (7010, 'Books/Mags', 7000),
    (7020, 'Books/EBook', 7000),
    (7030, 'Books/Comics', 7000),
    (7040, 'Books/Technical', 7000),
    (7050, 'Books/Other', 7000),
    (7060, 'Books/Foreign', 7000),
    (8000, 'Other', None),
    (8010, 'Other/Misc', 8000),
    (8020, 'Other/Hashed', 8000),
    (0, 'Other', None),
    (20, 'Other/Hashed', 0),
    (10, 'Other/Misc', 0),
)

BY_ID: dict[int, tuple[str, int | None]] = {i: (n, p) for i, n, p in STANDARD_CATEGORIES}
_BY_NAME: dict[str, int] = {}
for _i, _n, _p in STANDARD_CATEGORIES:
    _BY_NAME.setdefault(_n, _i)          # first wins: "Other" -> 8000


def category_by_name(name: str) -> int | None:
    """Exact, case-sensitive lookup (Prowlarr GetCatByName)."""
    return _BY_NAME.get(name)


def name_of(cat_id: int) -> str | None:
    entry = BY_ID.get(cat_id)
    return entry[0] if entry else None


def parent_of(cat_id: int) -> int | None:
    """Parent id of ``cat_id``, or None for a parent or unknown id."""
    entry = BY_ID.get(cat_id)
    if entry is None:
        return None
    return entry[1]


def children_of(cat_id: int) -> tuple[int, ...]:
    """Ids whose parent is ``cat_id``, in table order."""
    return tuple(i for i, _n, p in STANDARD_CATEGORIES if p == cat_id)


class CategoryMap:
    """Site category id <-> Newznab ids for one Cardigann definition."""

    def __init__(self, definition: Any) -> None:
        # (site id as str, newznab id), in definition order
        self._mappings: list[tuple[str, int]] = []
        self.defaults: list[str] = []
        caps = definition.caps
        # caps.categories: {site id: name}
        simple = (caps.model_extra or {}).get("categories") or {}
        for site_id, name in simple.items():
            self._add(definition, str(site_id), str(name))
        for m in caps.category_mappings or []:                        # caps.categorymappings
            if m.cat is None:
                continue
            if self._add(definition, str(m.id), m.cat) and (m.model_extra or {}).get("default"):
                self.defaults.append(str(m.id))

    def _add(self, definition: Any, site_id: str, name: str) -> bool:
        cat = category_by_name(name)
        if cat is None:
            logger.warning("%s: unknown category %r for site id %s", definition.id, name, site_id)
            return False
        self._mappings.append((site_id, cat))
        return True

    def to_newznab(self, site_id: str) -> tuple[int, ...]:
        # every newznab id mapped from site_id (case-insensitive, stripped), deduped, in order
        target = site_id.strip().lower()
        seen: set[int] = set()
        out: list[int] = []
        for sid, cat in self._mappings:
            if sid.strip().lower() != target:
                continue
            if cat in seen:
                continue
            seen.add(cat)
            out.append(cat)
        return tuple(out)

    def as_release_map(self) -> dict[str, tuple[int, ...]]:
        # {site id: to_newznab(site id)} for every site id, for map_rows(category_map=...)
        site_ids: list[str] = []
        for sid, _cat in self._mappings:
            if sid not in site_ids:
                site_ids.append(sid)
        return {sid: self.to_newznab(sid) for sid in site_ids}

    def newznab_ids(self) -> list[int]:
        # sorted distinct newznab ids, plus the parent of each child id
        ids: set[int] = set()
        for _sid, cat in self._mappings:
            ids.add(cat)
            parent = parent_of(cat)
            if parent is not None:
                ids.add(parent)
        return sorted(ids)

    def site_categories(self, query: list[int]) -> list[str]:
        # expanded = query ids + for each query id that is a parent, its children_of(id);
        # then the site ids (distinct, in mapping order) whose newznab id is in expanded;
        # empty -> list(self.defaults)
        expanded: set[int] = set()
        for qid in query:
            expanded.add(qid)
            if parent_of(qid) is None and children_of(qid):
                expanded.update(children_of(qid))
        out: list[str] = []
        seen: set[str] = set()
        for sid, cat in self._mappings:
            if cat not in expanded:
                continue
            if sid in seen:
                continue
            seen.add(sid)
            out.append(sid)
        if not out:
            return list(self.defaults)
        return out
