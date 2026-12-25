"""Movie naming helpers — pure Python, no DB, no filesystem."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath

DEFAULT_MOVIE_TEMPLATE: str = (
    "{Movie Title} ({Release Year})/"
    "{Movie Title} ({Release Year}) [{Quality Full}].{ext}"
)

DEFAULT_EPISODE_TEMPLATE: str = (
    "{Series Title} ({Series Year})/"
    "Season {Season}/"
    "{Series Title} ({Series Year}) - "
    "S{Season}E{Episode} - "
    "{Episode Title} [{Quality Full}]."
    "{ext}"
)

_RESERVES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{n}" for n in range(1, 10)}
    | {f"LPT{n}" for n in range(1, 10)},
)

_VALID_TOKENS: frozenset[str] = frozenset(
    {"Movie Title", "Release Year", "Quality Title", "Quality Full",
     "Release Group", "IMDb Id", "TMDb Id", "ext"},
)

_DEFAULT_EPISODE_TOKENS: frozenset[str] = frozenset(
    {"Series Title", "Series Year", "Season", "Episode", "Episode Title",
     "Quality Title", "Quality Full", "Release Group", "IMDb Id", "TMDb Id", "ext"},
)

_EMPTY_BRACKET_RE = re.compile(r"\(\s*\)|\[\s*\]|\{\s*\}")
_CONTROL_RE = re.compile(r"[\x00-\x1f]")


@dataclass(frozen=True)
class NamingContext:
    title: str
    year: int | None
    quality: str | None
    ext: str
    proper: bool = False
    repack: bool = False
    release_group: str | None = None
    imdb_id: str | None = None
    tmdb_id: int | None = None


@dataclass(frozen=True)
class EpisodeNamingContext:
    series_title: str
    series_year: int | None
    season: int
    episodes: list[tuple[int, str | None]]
    quality: str | None
    ext: str
    proper: bool = False
    repack: bool = False
    release_group: str | None = None
    imdb_id: str | None = None
    tmdb_id: int | None = None


# ── validation ──────────────────────────────────────────────────────────────


def validate_template(template: str, tokens: frozenset[str] | None = None) -> None:
    """Raise ``ValueError`` when *template* is malformed."""
    if tokens is None:
        tokens = _VALID_TOKENS
    # 1. unbalanced braces (count first — catches nesting issues the regex misses)
    if template.count("{") != template.count("}"):
        raise ValueError("Unbalanced braces in template")

    # 2. unknown tokens
    tokens_found: list[str] = re.findall(r"\{([^}]*)\}", template)
    for tok in tokens_found:
        if tok not in tokens:
            raise ValueError(f"Unknown token: {{{tok}}}")

    # 3. must end with .{ext}
    if not template.endswith(".{ext}"):
        raise ValueError("Template must end with .{ext}")

    # 4. segment checks (split on '/')
    segments = template.split("/")
    if segments[0] == "":
        raise ValueError("Template must not start with /")
    for seg in segments:
        if seg == ".." or seg == "":
            raise ValueError("Template segment must not be '..' or empty")


# ── substitution helpers ────────────────────────────────────────────────────


def _quality_full(ctx: NamingContext) -> str:
    if ctx.quality is None:
        return ""
    if ctx.proper:
        return f"{ctx.quality} Proper"
    if ctx.repack:
        return f"{ctx.quality} Repack"
    return ctx.quality


def _substitute(template: str, ctx: NamingContext) -> str:
    mapping: dict[str, str] = {
        "Movie Title": ctx.title if ctx.title else "",
        "Release Year": str(ctx.year) if ctx.year is not None else "",
        "Quality Title": ctx.quality or "",
        "Quality Full": _quality_full(ctx),
        "Release Group": ctx.release_group or "",
        "IMDb Id": ctx.imdb_id or "",
        "TMDb Id": str(ctx.tmdb_id) if ctx.tmdb_id is not None else "",
        "ext": ctx.ext,
    }

    def replacer(m: re.Match[str]) -> str:
        token = m.group(1)
        value = mapping.get(token, "")
        # / or \ inside a token value becomes -
        return value.replace("/", "-").replace("\\", "-")

    return re.sub(r"\{([^}]+)\}", replacer, template)


def _substitute_episode(template: str, ctx: EpisodeNamingContext) -> str:
    season_num = ctx.season
    season_str = str(season_num).zfill(2)

    episode_numbers = sorted(set(ep[0] for ep in ctx.episodes))
    ep_strs = [str(n).zfill(2) for n in episode_numbers]
    if len(ep_strs) == 1:
        episode_str = ep_strs[0]
    else:
        episode_str = f"{ep_strs[0]}-E{ep_strs[-1]}"

    seen_names: set[str] = set()
    distinct_names: list[str] = []
    for _ep_num, ep_name in sorted(ctx.episodes, key=lambda x: x[0]):
        if ep_name and ep_name not in seen_names:
            seen_names.add(ep_name)
            distinct_names.append(ep_name)
    episode_title = " + ".join(distinct_names) if distinct_names else "TBA"

    if ctx.quality is None:
        quality_full = ""
    elif ctx.proper:
        quality_full = f"{ctx.quality} Proper"
    elif ctx.repack:
        quality_full = f"{ctx.quality} Repack"
    else:
        quality_full = ctx.quality

    mapping: dict[str, str] = {
        "Series Title": ctx.series_title if ctx.series_title else "",
        "Series Year": str(ctx.series_year) if ctx.series_year is not None else "",
        "Season": season_str,
        "Episode": episode_str,
        "Episode Title": episode_title,
        "Quality Title": ctx.quality or "",
        "Quality Full": quality_full,
        "Release Group": ctx.release_group or "",
        "IMDb Id": ctx.imdb_id or "",
        "TMDb Id": str(ctx.tmdb_id) if ctx.tmdb_id is not None else "",
        "ext": ctx.ext,
    }

    def replacer(m: re.Match[str]) -> str:
        token = m.group(1)
        value = mapping.get(token, "")
        return value.replace("/", "-").replace("\\", "-")

    return re.sub(r"\{([^}]+)\}", replacer, template)


# ── segment cleaning ────────────────────────────────────────────────────────


def _truncate_utf8(text: str, limit: int) -> str:
    """Return *text* cut to at most *limit* UTF-8 bytes, never splitting a character."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:limit].decode("utf-8", "ignore")


def _clean_segment(segment: str, is_file: bool, ext: str) -> str:
    # 1. empty brackets
    while _EMPTY_BRACKET_RE.search(segment):
        segment = _EMPTY_BRACKET_RE.sub("", segment)

    # 2. colon handling
    segment = segment.replace(": ", " - ")
    segment = segment.replace(":", "-")

    # 3. illegal chars + control chars
    segment = _CONTROL_RE.sub("", segment)
    segment = re.sub(r'["<>|?*\\]', "", segment)

    # 4. whitespace
    segment = re.sub(r"\s+", " ", segment).strip()

    # 5. trailing dots / spaces
    if is_file:
        ext_suffix = f".{ext}"
        if segment.lower().endswith(ext_suffix):
            stem = segment[: -len(ext_suffix)]
            stem = stem.rstrip(" .")
            segment = stem + ext_suffix
        else:
            segment = segment.rstrip(" .")
    else:
        segment = segment.rstrip(" .")

    # 6. Windows reserved names
    if is_file and "." in segment:
        name_part = segment.rsplit(".", 1)[0]
    else:
        name_part = segment
    if name_part.upper() in _RESERVES:
        if is_file and "." in segment:
            dot_pos = segment.rindex(".")
            segment = name_part + "_" + segment[dot_pos:]
        else:
            segment = segment.rstrip(" .") + "_"

    # 7. 255-byte truncation
    if is_file and segment.lower().endswith(f".{ext}"):
        ext_suffix = segment[-len(f".{ext}"):]
        max_stem = 255 - len(ext_suffix.encode("utf-8"))
        segment = _truncate_utf8(segment[: -len(ext_suffix)], max_stem) + ext_suffix
    else:
        segment = _truncate_utf8(segment, 255)

    return segment


def _build_segmented_path(substituted: str, ext: str) -> str:
    """Split *substituted* on '/', clean each segment, and rejoin."""
    segments = substituted.split("/")
    is_file = True
    cleaned: list[str] = []
    for seg in reversed(segments):
        cleaned_seg = _clean_segment(seg, is_file, ext)
        is_file = False
        if not cleaned_seg:
            raise ValueError(f"Segment is empty after cleaning: {seg!r}")
        cleaned.append(cleaned_seg)
    cleaned.reverse()
    return "/".join(cleaned)


# ── public API ──────────────────────────────────────────────────────────────


def build_movie_path(template: str, ctx: NamingContext) -> str:
    """Build a relative movie path from *template* and *ctx*."""
    validate_template(template)
    substituted = _substitute(template, ctx)
    return _build_segmented_path(substituted, ctx.ext)


def build_episode_path(template: str, ctx: EpisodeNamingContext) -> str:
    """Build a relative episode path from *template* and *ctx*."""
    validate_template(template, tokens=_DEFAULT_EPISODE_TOKENS)
    substituted = _substitute_episode(template, ctx)
    return _build_segmented_path(substituted, ctx.ext)


@dataclass(frozen=True)
class RenamePreview:
    current_path: str
    new_path: str
    changed: bool


def preview_rename(
    *,
    current_path: str,
    root_path: str,
    template: str,
    ctx: NamingContext,
) -> RenamePreview:
    """Preview a rename without touching the filesystem."""
    new_movie_path = build_movie_path(template, ctx)

    # ext must match current_path suffix
    suffix = current_path.rsplit(".", 1)[-1] if "." in current_path else ""
    if suffix.lower() != ctx.ext:
        raise ValueError(
            f"File extension does not match ctx.ext: "
            f"expected .{ctx.ext}, got .{suffix}"
        )

    new_path = str(PurePosixPath(root_path) / new_movie_path)
    return RenamePreview(
        current_path=current_path,
        new_path=new_path,
        changed=current_path != new_path,
    )
