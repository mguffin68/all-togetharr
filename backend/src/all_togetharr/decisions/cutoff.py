"""Cutoff helpers for deciding whether an existing file meets profile cutoff.

Function:

- ``meets_cutoff(quality, format_score, profile)`` – returns ``True`` when
  the quality is at or above the profile's ``cutoff`` quality **and** the
  format score meets the profile's ``cutoff_format_score`` threshold.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from all_togetharr.decisions.models import QualityProfile


def meets_cutoff(
    quality: str | None,
    format_score: int,
    profile: QualityProfile,
) -> bool:
    """Return ``True`` when the existing file meets cutoff for *profile*.

    A quality that is ``None`` or not in the profile's quality list is
    considered below cutoff.  Lower index in the quality list is better
    (index 0 = best).  The quality must be at or above the profile's
    ``cutoff`` quality, and the format score must be at least
    ``cutoff_format_score`` (defaulting to 0).
    """
    profile_qualities = list(profile.qualities)
    quality_cutoff = str(profile.cutoff)

    if quality is None or quality not in profile_qualities:
        return False

    quality_pos = profile_qualities.index(quality)
    cutoff_pos = profile_qualities.index(quality_cutoff)

    if quality_pos > cutoff_pos:
        return False

    cutoff_format_score = int(getattr(profile, "cutoff_format_score", 0) or 0)
    return format_score >= cutoff_format_score
