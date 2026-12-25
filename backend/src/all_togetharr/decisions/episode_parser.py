"""TV episode info parser.

Finds the first season, episode, multi-season or air-date token in a release
name. Everything before that token is the show title; a year directly before
it is the show year. Pure function, no I/O.
"""

from __future__ import annotations

import dataclasses
import re
from datetime import date
from typing import final

_EXTENSIONS = (".mkv", ".mp4", ".avi", ".m4v", ".ts", ".wmv")

_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_TOKENIZE_RE = re.compile(r"[._\s()]+")
_DASHES_RE = re.compile(r"^-+$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

# Daily shows: 2024-01-05 as one token, or 2024.01.05 / 2024 01 05 as three.
_DATE_TOKEN_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_DATE_YEAR_RE = re.compile(r"^\d{4}$")
_DATE_PART_RE = re.compile(r"^\d{2}$")

# Multi-season packs: S01-S03, S01S03, S01-03.
_MULTI_SEASON_RE = re.compile(r"^s(\d{1,2})-?s(\d{1,2})$", re.IGNORECASE)
_MULTI_SEASON_SHORT_RE = re.compile(r"^s(\d{1,2})-(\d{1,2})$", re.IGNORECASE)
_SEASON_WORD_RE = re.compile(r"^seasons?(\d{1,2})?$", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^(\d{1,2})$")
_RANGE_RE = re.compile(r"^(\d{1,2})-(\d{1,2})$")

# A trailing "-GRP" may be glued to the last token, so a match may end at a dash.
_EPISODE_TAIL = r"e(\d{1,4})((?:-?e\d{1,4})*)(?:-(\d{1,4}))?(?=$|-|v\d+$)"
_SE_RE = re.compile(r"^s(\d{1,2})" + _EPISODE_TAIL, re.IGNORECASE)
_E_ONLY_RE = re.compile(r"^" + _EPISODE_TAIL, re.IGNORECASE)
_SEASON_ONLY_RE = re.compile(r"^s(\d{1,2})(?=$|-)", re.IGNORECASE)
# 1x02, 01x02, 1x02-1x03, 1x02x03, 1x02-03. Two-digit episodes keep "16x9" out.
_X_RE = re.compile(
    r"^(\d{1,2})x(\d{2,3})((?:-?(?:\d{1,2})?x\d{2,3})*)(?:-(\d{2,3}))?(?=$|-)",
    re.IGNORECASE,
)


@final
@dataclasses.dataclass(frozen=True, slots=True)
class EpisodeInfo:
    title_prefix: str | None = None
    year: int | None = None
    season: int | None = None
    episodes: list[int] = dataclasses.field(default_factory=list)
    season_pack: bool = False
    full_series: bool = False
    seasons: list[int] = dataclasses.field(default_factory=list)
    air_date: date | None = None


def _tokenize(name: str) -> list[str]:
    stripped = name
    for ext in _EXTENSIONS:
        if stripped.lower().endswith(ext):
            stripped = stripped[: -len(ext)]
            break
    stripped = _BRACKET_RE.sub(" ", stripped)
    return [t for t in _TOKENIZE_RE.split(stripped) if t and not _DASHES_RE.match(t)]


def _make_date(year: int, month: int, day: int) -> date | None:
    if not 1950 <= year <= 2100:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _span(a: int, b: int) -> list[int]:
    return list(range(min(a, b), max(a, b) + 1))


def _episodes(first: str, more: str, range_end: str | None) -> list[int]:
    start = int(first)
    numbers = [start] + [int(n) for n in re.findall(r"\d+", more)]
    if range_end is not None:
        return _span(start, int(range_end))
    if "-" in more:
        return _span(start, numbers[-1])
    return sorted(set(numbers))


def _x_episodes(match: re.Match[str]) -> list[int]:
    start = int(match.group(2))
    more = match.group(3)
    if match.group(4) is not None:
        return _span(start, int(match.group(4)))
    # Only the episode numbers (after each "x") count, not repeated seasons.
    numbers = [start] + [int(n) for n in re.findall(r"x(\d+)", more, re.IGNORECASE)]
    if "-" in more:
        return _span(start, numbers[-1])
    return sorted(set(numbers))


def _result(
    tokens: list[str],
    index: int,
    *,
    season: int | None = None,
    episodes: list[int] | None = None,
    season_pack: bool = False,
    full_series: bool = False,
    seasons: list[int] | None = None,
    air_date: date | None = None,
) -> EpisodeInfo:
    year: int | None = None
    title_end = index
    # A year directly before the token is the show year, unless it is the
    # whole title (a show called "1923").
    if index > 1 and _YEAR_RE.match(tokens[index - 1]):
        year = int(tokens[index - 1])
        title_end = index - 1
    title = " ".join(tokens[:title_end]).strip(" -")
    return EpisodeInfo(
        title_prefix=title,
        year=year,
        season=season,
        episodes=sorted(set(episodes)) if episodes else [],
        season_pack=season_pack,
        full_series=full_series,
        seasons=sorted(set(seasons)) if seasons else [],
        air_date=air_date,
    )


def _match_date(tokens: list[str], i: int) -> date | None:
    tok = tokens[i]
    m = _DATE_TOKEN_RE.match(tok)
    if m:
        return _make_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    if (
        _DATE_YEAR_RE.match(tok)
        and i + 2 < len(tokens)
        and _DATE_PART_RE.match(tokens[i + 1])
        and _DATE_PART_RE.match(tokens[i + 2])
    ):
        return _make_date(int(tok), int(tokens[i + 1]), int(tokens[i + 2]))
    return None


def _match_at(tokens: list[str], i: int) -> EpisodeInfo | None:
    tok = tokens[i]
    nxt = tokens[i + 1] if i + 1 < len(tokens) else ""

    air_date = _match_date(tokens, i)
    if air_date is not None:
        return _result(tokens, i, air_date=air_date)

    m = _MULTI_SEASON_RE.match(tok) or _MULTI_SEASON_SHORT_RE.match(tok)
    if m:
        seasons = _span(int(m.group(1)), int(m.group(2)))
        return _result(tokens, i, seasons=seasons, full_series=True)

    m = _SE_RE.match(tok)
    if m:
        season = int(m.group(1))
        episodes = _episodes(m.group(2), m.group(3), m.group(4))
        return _result(tokens, i, season=season, episodes=episodes, seasons=[season])

    m = _X_RE.match(tok)
    if m:
        season = int(m.group(1))
        return _result(tokens, i, season=season, episodes=_x_episodes(m), seasons=[season])

    m = _SEASON_ONLY_RE.match(tok)
    if m:
        season = int(m.group(1))
        # S01.E02 / S01 E02
        e = _E_ONLY_RE.match(nxt)
        if e:
            episodes = _episodes(e.group(1), e.group(2), e.group(3))
            return _result(tokens, i, season=season, episodes=episodes, seasons=[season])
        # S01.S02.S03
        seasons = [season]
        j = i + 1
        while j < len(tokens) and (s := _SEASON_ONLY_RE.match(tokens[j])):
            seasons.append(int(s.group(1)))
            j += 1
        if len(seasons) > 1:
            return _result(tokens, i, seasons=_span(min(seasons), max(seasons)), full_series=True)
        return _result(tokens, i, season=season, season_pack=True, seasons=[season])

    m = _SEASON_WORD_RE.match(tok)
    if m:
        if m.group(1) is not None:
            number: str | None = m.group(1)
        else:
            r = _RANGE_RE.match(nxt)
            if r:
                seasons = _span(int(r.group(1)), int(r.group(2)))
                return _result(tokens, i, seasons=seasons, full_series=True)
            n = _NUMBER_RE.match(nxt)
            number = n.group(1) if n else None
        if number is not None:
            season = int(number)
            return _result(tokens, i, season=season, season_pack=True, seasons=[season])

    if tok.lower() == "complete" and nxt.lower() == "series":
        start = i - 1 if i > 0 and tokens[i - 1].lower() == "the" else i
        return _result(tokens, start, full_series=True)

    return None


def parse_episode_info(name: str) -> EpisodeInfo:
    """Return TV info for a release name; title_prefix is None for non-TV names."""
    tokens = _tokenize(name)
    for i in range(len(tokens)):
        info = _match_at(tokens, i)
        if info is not None:
            return info
    return EpisodeInfo()
