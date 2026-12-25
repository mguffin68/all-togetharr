"""Release title parser."""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from typing import final

from all_togetharr.decisions.episode_parser import parse_episode_info

QUALITY_NAMES: tuple[str, ...] = (
    "Unknown",
    "CAM",
    "TELESYNC",
    "SDTV",
    "DVD",
    "WEBDL-480p",
    "WEBRip-480p",
    "Bluray-480p",
    "HDTV-720p",
    "WEBDL-720p",
    "WEBRip-720p",
    "Bluray-720p",
    "HDTV-1080p",
    "WEBDL-1080p",
    "WEBRip-1080p",
    "Bluray-1080p",
    "Remux-1080p",
    "HDTV-2160p",
    "WEBDL-2160p",
    "WEBRip-2160p",
    "Bluray-2160p",
    "Remux-2160p",
)

_QUALITY_SET: frozenset[str] = frozenset(QUALITY_NAMES)
_FLAG_SET: frozenset[str] = frozenset({"PROPER", "REPACK", "RERIP"})
_SOURCE_MAP: dict[str, str] = {
    "REMUX": "Remux",
    "BLURAY": "BluRay",
    "BDRIP": "BluRay",
    "BRRIP": "BluRay",
    "WEB-DL": "WEB-DL",
    "WEBDL": "WEB-DL",
    "WEB": "WEB-DL",
    "WEBRIP": "WEBRip",
    "HDTV": "HDTV",
    "PDTV": "HDTV",
    "SDTV": "HDTV",
    "DVDRIP": "DVD",
    "DVD": "DVD",
    "CAM": "CAM",
    "HDCAM": "CAM",
    "TS": "TS",
    "HDTS": "TS",
    "TELESYNC": "TS",
}
_CODEC_MAP: dict[str, str] = {
    "X264": "x264",
    "H264": "x264",
    "H.264": "x264",
    "AVC": "x264",
    "X265": "x265",
    "H265": "x265",
    "H.265": "x265",
    "HEVC": "x265",
    "AV1": "AV1",
    "XVID": "XviD",
    "DIVX": "XviD",
}
_CODEC_SET: frozenset[str] = frozenset(_CODEC_MAP.keys())
_RESOLUTION_MAP: dict[str, int] = {
    "480P": 480,
    "576P": 480,
    "720P": 720,
    "1080P": 1080,
    "2160P": 2160,
    "4K": 2160,
}
_H26X_STARTS: frozenset[str] = frozenset({"264", "265"})
_KNOWN_SUFFIXES: frozenset[str] = frozenset(
    {"DL", "HD", "MA", "ATMOS", "DP", "DIGITAL", "TRUEHD", "DTS", "AAC", "MP3", "AC3", "EAC3"}
)
_YEAR_RE: re.Pattern[str] = re.compile(r"^(19|20)\d{2}$")
_TOKENIZE_RE: re.Pattern[str] = re.compile(r"[\._\s\(\)]+")


def _has_metadata_after(tokens: list[str], start: int) -> bool:
    for t in tokens[start:]:
        u = t.upper()
        if u in _QUALITY_SET or u in _FLAG_SET:
            return True
        if u in _SOURCE_MAP or u in _RESOLUTION_MAP:
            return True
        if u in _CODEC_SET:
            return True
    return False


@final
@dataclasses.dataclass(frozen=True, slots=True)
class ParsedRelease:
    title: str
    year: int | None
    resolution: int | None
    source: str | None
    codec: str | None
    group: str | None
    proper: bool
    repack: bool
    quality: str
    season: int | None = None
    episodes: list[int] = dataclasses.field(default_factory=list)
    season_pack: bool = False
    full_series: bool = False
    seasons: list[int] = dataclasses.field(default_factory=list)
    air_date: date | None = None


def parse_release(name: str) -> ParsedRelease:
    if not name.strip():
        return ParsedRelease(
            title="", year=None, resolution=None, source=None,
            codec=None, group=None, proper=False, repack=False,
            quality="Unknown",
        )

    episode_info = parse_episode_info(name)

    stripped = name
    for ext in (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv"):
        if stripped.lower().endswith(ext):
            stripped = stripped[: -len(ext)]
            break

    parts = re.split(r"(\[.*?\])", stripped)
    bracket_sections: list[str] = []
    text_segments: list[str] = []
    for part in parts:
        if part.startswith("[") and part.endswith("]"):
            bracket_sections.append(part[1:-1])
        else:
            text_segments.append(part)

    group: str | None = None
    for section in bracket_sections:
        upper = section.upper()
        if (upper not in _QUALITY_SET and upper not in _SOURCE_MAP
                and upper not in _RESOLUTION_MAP and upper not in _CODEC_SET):
            group = section

    tokens: list[str] = []
    for seg in text_segments:
        tokens.extend(_TOKENIZE_RE.split(seg))
    tokens = [t for t in tokens if t]

    # Find first keyword token position (for title fallback when no year)
    first_kw_index: int | None = None
    for i, tok in enumerate(tokens):
        upper = tok.upper()
        if (upper in _QUALITY_SET or upper in _FLAG_SET
                or upper in _SOURCE_MAP or upper in _RESOLUTION_MAP):
            if first_kw_index is None:
                first_kw_index = i

    last_year: int | None = None
    last_year_original: str | None = None

    for tok in tokens:
        upper = tok.upper()

        if _YEAR_RE.match(tok):
            y = int(tok)
            if 1900 <= y <= 2099:
                last_year = y
                last_year_original = tok

    # Find the year anchor: the last year token followed by metadata
    # or end of tokens. Everything before it is the title.
    year_anchor: int | None = None
    for i in range(len(tokens) - 1, -1, -1):
        if tokens[i] == last_year_original:
            if i == len(tokens) - 1:
                year_anchor = i
            elif _has_metadata_after(tokens, i + 1):
                year_anchor = i
            break

    resolution: int | None = None
    source: str | None = None
    codec: str | None = None
    proper = False
    repack = False

    # Also scan bracket sections for keywords
    for section in bracket_sections:
        upper = section.upper()
        if upper in _RESOLUTION_MAP:
            resolution = _RESOLUTION_MAP[upper]
        elif upper in _SOURCE_MAP:
            source = _SOURCE_MAP[upper]
        elif upper in _CODEC_SET:
            codec = _CODEC_MAP[upper]

    # Parse keywords only after the year anchor (or after title if no year)
    parse_start = year_anchor if year_anchor is not None else 0
    for i in range(parse_start, len(tokens)):
        tok = tokens[i]
        upper = tok.upper()

        if upper in _QUALITY_SET:
            continue

        if upper in _FLAG_SET:
            if upper == "PROPER":
                proper = True
            else:
                repack = True
            continue

        if upper in _SOURCE_MAP:
            # "WEB" is part of a compound token (WEB-DL, WEB-HD, etc.)
            # when followed by a known suffix — skip it
            if upper == "WEB" and i + 1 < len(tokens):
                next_upper = tokens[i + 1].upper()
                if next_upper in _KNOWN_SUFFIXES:
                    continue
            source = _SOURCE_MAP[upper]
            continue

        if upper in _RESOLUTION_MAP:
            resolution = _RESOLUTION_MAP[upper]
            continue

        if tok == "H" and i + 1 < len(tokens):
            next_upper = tokens[i + 1].upper()
            if next_upper.startswith("264") or next_upper.startswith("265"):
                combined = f"H.{next_upper[:3]}"
                if combined in _CODEC_MAP:
                    codec = _CODEC_MAP[combined]
                continue

        if upper in _CODEC_MAP:
            codec = _CODEC_MAP[upper]
            continue

        if i == len(tokens) - 1 and "-" in tok:
            last_hyphen = tok.rfind("-")
            suffix = tok[last_hyphen + 1:].upper()
            prefix = tok[:last_hyphen]
            if (suffix not in _SOURCE_MAP and suffix not in _H26X_STARTS
                    and suffix not in _KNOWN_SUFFIXES):
                if group is None:
                    group = tok[last_hyphen + 1:]
                if prefix.upper() in _SOURCE_MAP:
                    source = _SOURCE_MAP[prefix.upper()]
                    continue
                if prefix.upper() in _CODEC_MAP:
                    codec = _CODEC_MAP[prefix.upper()]
            continue

    # Title: everything before the year anchor, or before first keyword if no year
    if year_anchor is not None:
        title_tokens = tokens[:year_anchor]
    elif first_kw_index is not None:
        title_tokens = tokens[:first_kw_index]
    else:
        title_tokens = tokens

    title = " ".join(title_tokens).replace("(", "").replace(")", "")
    if title:
        title = " ".join(title.split())

    # Year: from the year anchor, or last_year as fallback
    year: int | None = last_year
    if year_anchor is not None and last_year_original is not None:
        year_token = tokens[year_anchor]
        if _YEAR_RE.match(year_token):
            year = int(year_token)

    # Quality
    if source == "Remux":
        if resolution == 2160:
            quality = "Remux-2160p"
        else:
            quality = "Remux-1080p"
    elif source == "BluRay":
        res = resolution if resolution else 480
        if res == 576:
            res = 480
        quality = f"Bluray-{res}p"
    elif source == "WEB-DL":
        res = resolution if resolution else 480
        if res == 576:
            res = 480
        quality = f"WEBDL-{res}p"
    elif source == "WEBRip":
        res = resolution if resolution else 480
        if res == 576:
            res = 480
        quality = f"WEBRip-{res}p"
    elif source == "HDTV":
        if resolution:
            quality = f"HDTV-{resolution}p"
        else:
            quality = "SDTV"
    elif source == "DVD":
        quality = "DVD"
    elif source == "CAM":
        quality = "CAM"
    elif source == "TS":
        quality = "TELESYNC"
    else:
        quality = "Unknown"

    if episode_info.title_prefix is not None:
        title = episode_info.title_prefix
        year = episode_info.year

    return ParsedRelease(
        title=title, year=year, resolution=resolution, source=source,
        codec=codec, group=group, proper=proper, repack=repack,
        quality=quality,
        season=episode_info.season,
        episodes=episode_info.episodes,
        season_pack=episode_info.season_pack,
        full_series=episode_info.full_series,
        seasons=episode_info.seasons,
        air_date=episode_info.air_date,
    )
