"""Pure term matching for release profiles."""

from __future__ import annotations

import regex

from all_togetharr.decisions.engine import Rejection


def term_matches(term: str, release_name: str) -> bool:
    """Check whether *term* matches *release_name*.

    Empty or whitespace-only terms never match.  If the term is at least
    two characters and is wrapped in ``/`` the inside is treated as a
    ``regex`` pattern (case-insensitive); a compile or match error returns
    ``False``.  Otherwise a plain case-insensitive substring check is used.
    """
    stripped = term.strip()
    if not stripped:
        return False

    if len(stripped) >= 2 and stripped.startswith("/") and stripped.endswith("/"):
        pattern = stripped[1:-1]
        try:
            return regex.search(pattern, release_name, regex.IGNORECASE) is not None
        except regex.error:
            return False

    return stripped.lower() in release_name.lower()


def _check_release_profiles(
    profiles: list[object],
    release_name: str,
) -> list[Rejection]:
    """Return rejections for every enabled profile that the release violates.

    Each *profile* is a duck-typed object exposing ``name``,
    ``must_contain``, ``must_not_contain`` and ``enabled``.
    """
    rejections: list[Rejection] = []

    for profile in profiles:
        if not profile.enabled:
            continue

        name = profile.name
        must_contain = profile.must_contain or []
        must_not_contain = profile.must_not_contain or []

        # Check must_contain: at least one term must match
        if must_contain:
            if not any(term_matches(t, release_name) for t in must_contain):
                rejections.append(
                    Rejection(
                        code="missing_required_term",
                        message=(
                            f"Release profile {name!r} requires one of: "
                            f"{', '.join(must_contain)}"
                        ),
                    )
                )

        # Check must_not_contain: any matching term is a rejection
        for term in must_not_contain:
            if term_matches(term, release_name):
                rejections.append(
                    Rejection(
                        code="contains_forbidden_term",
                        message=f"Release profile {name!r} forbids {term!r}",
                    )
                )

    return rejections
