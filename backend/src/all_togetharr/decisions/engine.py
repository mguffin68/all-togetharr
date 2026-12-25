"""Decision engine for evaluating releases against quality profiles."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from typing import Protocol

from all_togetharr.decisions.cutoff import meets_cutoff
from all_togetharr.decisions.formats import Format, matching_formats
from all_togetharr.decisions.parser import ParsedRelease, parse_release

# ---------------------------------------------------------------------------
# Public data class
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class ReleaseCandidate:
    name: str
    size_bytes: int
    seeders: int | None
    flags: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Protocols so tests can pass plain dataclasses / mocks instead of ORM models
# ---------------------------------------------------------------------------


class _TitleLike(Protocol):
    name: str
    year: int | None


class _ProfileLike(Protocol):
    qualities: list[str]
    cutoff: str


class _ExistingFileLike(Protocol):
    quality: str


class _QualityDefinitionLike(Protocol):
    min_mb_per_min: float
    max_mb_per_min: float | None


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Rejection:
    code: str
    message: str


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class Decision:
    release: ReleaseCandidate
    parsed: ParsedRelease
    accepted: bool
    score: int
    rejections: list[Rejection]
    format_score: int = 0
    matched_formats: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def normalise_title(text: str) -> str:
    """Lowercase, ``&`` -> ``and``, collapse hyphens to spaces, drop
    remaining punctuation, collapse spaces."""
    text = text.lower()
    text = text.replace("&", "and")
    text = text.replace("-", " ")
    text = text.replace("_", " ")
    text = "".join(c for c in text if c.isalnum() or c.isspace())
    return " ".join(text.split())


_normalise_title = normalise_title


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def evaluate(
    release: ReleaseCandidate,
    title: _TitleLike,
    profile: _ProfileLike,
    definitions: dict[str, _QualityDefinitionLike],
    existing_file: _ExistingFileLike | None = None,
    runtime_minutes: int | None = None,
    formats: Mapping[int, Format] | None = None,
    release_profiles: Sequence[object] | None = None,
) -> Decision:
    """Evaluate a single release against a quality profile.

    Returns a :class:`Decision` with every rejection reason collected (not
    just the first).  *Accepted* decisions carry a score; rejected ones
    carry ``score == 0``.

    When *formats* is given (a custom-format id → :class:`Format` mapping),
    the decision also carries ``format_score`` — the sum of the profile's
    points for every format that matches the release — and
    ``matched_formats`` — the names of the matching formats.  A ``None``
    mapping disables format scoring entirely.
    """
    parsed = parse_release(release.name)
    rejections: list[Rejection] = []

    profile_qualities = list(profile.qualities)

    # 1. Quality allowed?
    if parsed.quality not in profile_qualities:
        rejections.append(
            Rejection(
                code="quality_not_allowed",
                message=f"Quality {parsed.quality} not in profile",
            )
        )

    # 2. Size check (skip when quality not in definitions or runtime is None)
    if parsed.quality in definitions and runtime_minutes is not None and runtime_minutes > 0:
        size_mb = release.size_bytes / (1024 * 1024)
        mb_per_min = size_mb / runtime_minutes
        defn = definitions[parsed.quality]
        if mb_per_min < defn.min_mb_per_min:
            rejections.append(
                Rejection(
                    code="size_too_small",
                    message=(
                        f"{mb_per_min:.2f} MiB/min below "
                        f"{defn.min_mb_per_min:.2f} minimum for {parsed.quality}"
                    ),
                )
            )
        if defn.max_mb_per_min is not None and mb_per_min > defn.max_mb_per_min:
            rejections.append(
                Rejection(
                    code="size_too_large",
                    message=(
                        f"{mb_per_min:.2f} MiB/min above "
                        f"{defn.max_mb_per_min:.2f} maximum for {parsed.quality}"
                    ),
                )
            )

    # 3. Seeders
    if release.seeders is None or release.seeders == 0:
        rejections.append(
            Rejection(
                code="no_seeders",
                message="Release has no seeders",
            )
        )

    # 3.5 Custom format scoring (disabled when formats is None)
    format_score = 0
    matched_formats: tuple[str, ...] = ()
    cutoff_format_score = int(getattr(profile, "cutoff_format_score", 0) or 0)
    if formats is not None:
        scores = {
            str(fmt_id): int(points or 0)
            for fmt_id, points in (getattr(profile, "format_scores", None) or {}).items()
        }
        min_format_score = int(getattr(profile, "min_format_score", 0) or 0)
        id_by_name = {fmt.name: fmt_id for fmt_id, fmt in formats.items()}
        matched = matching_formats(
            list(formats.values()),
            parsed,
            release_name=release.name,
            size_bytes=release.size_bytes,
            flags=list(release.flags),
        )
        matched_formats = tuple(fmt.name for fmt in matched)
        for fmt in matched:
            format_score += scores.get(str(id_by_name[fmt.name]), 0)
        if format_score < min_format_score:
            rejections.append(
                Rejection(
                    code="format_score_below_minimum",
                    message=(
                        f"Format score {format_score} is below the "
                        f"profile minimum of {min_format_score}"
                    ),
                )
            )

    # 4. Title match
    if normalise_title(parsed.title) != normalise_title(title.name):
        rejections.append(
            Rejection(
                code="title_mismatch",
                message=(
                    f"Release title {parsed.title!r} does not match "
                    f"{title.name!r}"
                ),
            )
        )

    # 5. Year match (only if release has a year)
    if parsed.year is not None and title.year is not None:
        if parsed.year != title.year:
            rejections.append(
                Rejection(
                    code="year_mismatch",
                    message=(
                        f"Release year {parsed.year} does not match "
                        f"{title.year}"
                    ),
                )
            )

    # 6. Existing-file checks
    if existing_file is not None:
        existing_name = existing_file.quality
        existing_pos = (
            None
            if existing_name not in profile_qualities
            else profile_qualities.index(existing_name)
        )
        existing_rank = (
            len(profile_qualities)
            if existing_pos is None
            else existing_pos
        )
        # Existing is final only while it is at or above BOTH the quality
        # cutoff and the format-score cutoff; below either one it remains
        # an upgrade target.
        existing_format_score = int(
            getattr(existing_file, "custom_format_score", 0) or 0
        )
        if meets_cutoff(existing_name, existing_format_score, profile):
            message = (
                f"Existing {existing_name} is at or above cutoff "
                f"{profile.cutoff} and format score {existing_format_score} "
                f"meets {cutoff_format_score}"
            )
            rejections.append(Rejection(code="cutoff_met", message=message))

        # Release must be strictly better
        release_pos = (
            len(profile_qualities)
            if parsed.quality not in profile_qualities
            else profile_qualities.index(parsed.quality)
        )
        if release_pos < existing_rank:
            pass  # strictly better quality — an upgrade
        elif release_pos > existing_rank:
            rejections.append(
                Rejection(
                    code="not_an_upgrade",
                    message=(
                        f"{parsed.quality} is not an upgrade over "
                        f"{existing_name}"
                    ),
                )
            )
        elif format_score <= existing_format_score:
            rejections.append(
                Rejection(
                    code="not_an_upgrade",
                    message=(
                        f"{parsed.quality} matches {existing_name} and its "
                        f"format score {format_score} does not improve on "
                        f"{existing_format_score}"
                    ),
                )
            )

    # 6.5 Release-profile term checks
    if release_profiles:
        from all_togetharr.decisions.terms import _check_release_profiles

        rejections.extend(
            _check_release_profiles(release_profiles, release.name)
        )

    accepted = len(rejections) == 0

    # Score — 0 when rejected
    if accepted and parsed.quality in profile_qualities:
        pos = profile_qualities.index(parsed.quality)
        score = (len(profile_qualities) - pos) * 10
        if parsed.proper or parsed.repack:
            score += 1
    else:
        score = 0

    return Decision(
        release=release,
        parsed=parsed,
        accepted=accepted,
        score=score,
        rejections=rejections,
        format_score=format_score,
        matched_formats=matched_formats,
    )


def rank(decisions: list[Decision]) -> list[Decision]:
    """Return accepted decisions sorted by score desc, then format score
    desc, then seeders desc.

    Releases with ``seeders is None`` sort last among equal scores.
    """
    accepted = [d for d in decisions if d.accepted]

    def _sort_key(d: Decision):
        seeders = d.release.seeders
        if seeders is None:
            return (-d.score, -d.format_score, 1, 0)
        return (-d.score, -d.format_score, 0, -seeders)

    return sorted(accepted, key=_sort_key)
