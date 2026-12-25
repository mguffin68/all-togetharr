# ruff: noqa: E501  (one test case per line keeps the table readable)
"""Task 22: decision engine."""

import dataclasses

import pytest

from all_togetharr.decisions.engine import (
    Decision,
    Rejection,
    ReleaseCandidate,
    evaluate,
    rank,
)
from all_togetharr.decisions.parser import ParsedRelease

# ---------------------------------------------------------------------------
# Fixtures: dataclasses that mirror the real ORM models
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, slots=True)
class QualityDefinition:
    name: str
    min_mb_per_min: float
    max_mb_per_min: float | None


@dataclasses.dataclass(frozen=True, slots=True)
class QualityProfile:
    qualities: list[str]
    cutoff: str


@dataclasses.dataclass(frozen=True, slots=True)
class Title:
    name: str
    year: int | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ExistingFile:
    quality: str


# ---------------------------------------------------------------------------
# Shared definitions
# ---------------------------------------------------------------------------

DEFINITIONS: dict[str, QualityDefinition] = {
    "Bluray-1080p": QualityDefinition(
        "Bluray-1080p", min_mb_per_min=0.8, max_mb_per_min=12.0,
    ),
    "WEBDL-1080p": QualityDefinition(
        "WEBDL-1080p", min_mb_per_min=0.3, max_mb_per_min=6.0,
    ),
    "Remux-2160p": QualityDefinition(
        "Remux-2160p", min_mb_per_min=4.0, max_mb_per_min=None,
    ),
}

PROFILE = QualityProfile(
    qualities=["Remux-2160p", "Bluray-1080p", "WEBDL-1080p"],
    cutoff="Bluray-1080p",
)

TITLE = Title(name="Dune", year=2021)
BLURAY_RELEASE = ReleaseCandidate(
    name="Dune.2021.1080p.BluRay.x264-GRP",
    size_bytes=8 * 1024 * 1024 * 1024,  # 8 GiB
    seeders=50,
)


# ---------------------------------------------------------------------------
# Rejection reasons
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "seeders"),
    [
        ("Dune.2021.1080p.WEBRip.x264-GRP", 50),
        ("Dune.2021.1080p.HDTV.x264-GRP", 50),
        ("Dune.2021.1080p.DVD.x264-GRP", 50),
    ],
    ids=["webrip", "hdtv", "dvd"],
)
def test_quality_not_in_profile_is_rejected(name, seeders):
    release = ReleaseCandidate(name=name, size_bytes=8 * 1024**3, seeders=seeders)
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert any(r.code == "quality_not_allowed" for r in result.rejections)
    assert result.score == 0


def test_quality_not_allowed_and_size_too_small_coexist():
    """A quality outside the profile skips the size check entirely."""
    release = ReleaseCandidate(
        name="Dune.2021.1080p.HDTV.x264-GRP",
        size_bytes=10 * 1024 * 1024,  # tiny
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    codes = [r.code for r in result.rejections]
    assert "quality_not_allowed" in codes
    assert "size_too_small" not in codes


def test_size_too_small():
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=100 * 1024 * 1024,  # 100 MiB
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS, runtime_minutes=160)

    assert not result.accepted
    assert any(r.code == "size_too_small" for r in result.rejections)


def test_size_too_large():
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=50 * 1024 * 1024 * 1024,  # 50 GiB
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS, runtime_minutes=160)

    assert not result.accepted
    assert any(r.code == "size_too_large" for r in result.rejections)


def test_no_seeders():
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=0,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert any(r.code == "no_seeders" for r in result.rejections)


def test_seeders_none_is_rejected():
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=None,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert any(r.code == "no_seeders" for r in result.rejections)


def test_title_mismatch():
    release = ReleaseCandidate(
        name="Matrix.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert any(r.code == "title_mismatch" for r in result.rejections)


def test_year_mismatch():
    release = ReleaseCandidate(
        name="Dune.1984.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert any(r.code == "year_mismatch" for r in result.rejections)


def test_cutoff_met():
    """Existing file already at or above the cutoff rejects the release."""
    existing = ExistingFile(quality="Remux-2160p")
    result = evaluate(BLURAY_RELEASE, TITLE, PROFILE, DEFINITIONS, existing_file=existing)

    assert not result.accepted
    assert any(r.code == "cutoff_met" for r in result.rejections)


def test_not_an_upgrade():
    """Existing file is better than the release, so not an upgrade."""
    existing = ExistingFile(quality="Remux-2160p")
    webdl = ReleaseCandidate(
        name="Dune.2021.1080p.WEBDL.x264-GRP",
        size_bytes=4 * 1024**3,
        seeders=50,
    )
    result = evaluate(webdl, TITLE, PROFILE, DEFINITIONS, existing_file=existing)

    assert not result.accepted
    assert any(r.code == "not_an_upgrade" for r in result.rejections)


# ---------------------------------------------------------------------------
# Positive cases
# ---------------------------------------------------------------------------


def test_accepts_good_release():
    result = evaluate(BLURAY_RELEASE, TITLE, PROFILE, DEFINITIONS)

    assert result.accepted
    assert result.score > 0
    assert len(result.rejections) == 0


def test_missing_year_is_not_a_mismatch():
    """Release with no year passes even when title has a year."""
    release = ReleaseCandidate(
        name="Dune.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert result.accepted
    assert result.parsed.year is None


def test_size_check_skipped_when_runtime_is_none():
    """Without runtime_minutes the size check is bypassed entirely."""
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=100 * 1024 * 1024,  # way too small
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS, runtime_minutes=None)

    assert result.accepted


def test_max_mb_per_min_none_means_no_upper_bound():
    """Remux-2160p has no max — huge files are accepted."""
    release = ReleaseCandidate(
        name="Dune.2021.2160p.BluRay.REMUX.X264-GRP",
        size_bytes=100 * 1024 * 1024 * 1024,  # 100 GiB
        seeders=50,
    )
    result = evaluate(
        release, TITLE, PROFILE, DEFINITIONS, runtime_minutes=160,
    )

    assert result.accepted
    assert not any(r.code == "size_too_large" for r in result.rejections)


def test_existing_quality_not_in_profile_is_worst():
    """An existing quality outside the profile counts as the worst rank."""
    existing = ExistingFile(quality="WEBDL-720p")
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS, existing_file=existing)

    assert result.accepted


# ---------------------------------------------------------------------------
# Title normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title_name", "release_name", "release_year"),
    [
        ("The Matrix", "The.Matrix.1999.1080p.BluRay.x264-GRP", 1999),
        ("Spider Man No Way Home",
         "Spider-Man.No.Way.Home.2021.1080p.BluRay.x264-GRP", 2021),
        ("Lord of the Rings",
         "Lord.of.the.Rings.2001.1080p.BluRay.x264-GRP", 2001),
        ("   Extra   Spaces   ",
         "Extra.Spaces.2021.1080p.BluRay.x264-GRP", 2021),
    ],
    ids=["basic", "hyphen", "punctuation", "extra_spaces"],
)
def test_title_normalisation_is_case_insensitive_and_strips_punctuation(
    title_name, release_name, release_year,
):
    title = Title(name=title_name, year=release_year)
    release = ReleaseCandidate(
        name=release_name, size_bytes=8 * 1024**3, seeders=50,
    )
    result = evaluate(release, title, PROFILE, DEFINITIONS)

    assert result.accepted


def test_ampersand_is_converted_to_and():
    title = Title(name="Tom & Jerry", year=2021)
    release = ReleaseCandidate(
        name="Tom.And.Jerry.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, title, PROFILE, DEFINITIONS)

    assert result.accepted
    assert not any(r.code == "title_mismatch" for r in result.rejections)


# ---------------------------------------------------------------------------
# Score formula
# ---------------------------------------------------------------------------


def test_score_includes_quality_position():
    """WEBDL-1080p (position 2) scores less than Bluray-1080p (position 1)."""
    bluray = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    webdl = ReleaseCandidate(
        name="Dune.2021.1080p.WEBDL.x264-GRP",
        size_bytes=4 * 1024**3,
        seeders=50,
    )
    score_bluray = evaluate(bluray, TITLE, PROFILE, DEFINITIONS).score
    score_webdl = evaluate(webdl, TITLE, PROFILE, DEFINITIONS).score

    assert score_bluray > score_webdl


def test_proper_repack_adds_plus_one():
    proper = ReleaseCandidate(
        name="Dune.2021.PROPER.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    base = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    score_proper = evaluate(proper, TITLE, PROFILE, DEFINITIONS).score
    score_base = evaluate(base, TITLE, PROFILE, DEFINITIONS).score

    assert score_proper == score_base + 1


def test_repack_adds_plus_one():
    repack = ReleaseCandidate(
        name="Dune.2021.REPACK.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    base = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    score_repack = evaluate(repack, TITLE, PROFILE, DEFINITIONS).score
    score_base = evaluate(base, TITLE, PROFILE, DEFINITIONS).score

    assert score_repack == score_base + 1


def test_rejected_release_has_score_zero():
    release = ReleaseCandidate(
        name="Wrong.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS)

    assert not result.accepted
    assert result.score == 0


# ---------------------------------------------------------------------------
# Multi-reason — all reasons collected, not just the first
# ---------------------------------------------------------------------------


def test_all_rejection_reasons_are_collected():
    """A release that fails multiple checks returns all codes."""
    release = ReleaseCandidate(
        name="Wrong.1984.1080p.BluRay.x264-GRP",
        size_bytes=100 * 1024 * 1024,
        seeders=0,
    )
    result = evaluate(release, TITLE, PROFILE, DEFINITIONS, runtime_minutes=160)

    assert not result.accepted
    codes = {r.code for r in result.rejections}
    assert codes == {
        "size_too_small",
        "no_seeders",
        "title_mismatch",
        "year_mismatch",
    }


# ---------------------------------------------------------------------------
# rank()
# ---------------------------------------------------------------------------


def test_rank_sorts_by_score_then_seeders():
    releases = [
        ReleaseCandidate(
            name="Dune.2021.1080p.WEBDL.x264-GRP",
            size_bytes=4 * 1024**3,
            seeders=5,
        ),
        ReleaseCandidate(
            name="Dune.2021.1080p.WEBDL.x264-GRP",
            size_bytes=4 * 1024**3,
            seeders=100,
        ),
        ReleaseCandidate(
            name="Dune.2021.1080p.BluRay.x264-GRP",
            size_bytes=8 * 1024**3,
            seeders=50,
        ),
    ]
    decisions = [
        evaluate(r, TITLE, PROFILE, DEFINITIONS) for r in releases
    ]
    ranked = rank(decisions)

    assert len(ranked) == 3
    assert ranked[0].parsed.quality == "Bluray-1080p"
    assert ranked[1].parsed.quality == "WEBDL-1080p"
    assert ranked[1].release.seeders == 100
    assert ranked[2].release.seeders == 5


def test_rank_filters_out_rejected():
    decisions = [
        evaluate(BLURAY_RELEASE, TITLE, PROFILE, DEFINITIONS),
        evaluate(
            ReleaseCandidate(
                name="Wrong.2021.1080p.BluRay.x264-GRP",
                size_bytes=8 * 1024**3,
                seeders=50,
            ),
            TITLE, PROFILE, DEFINITIONS,
        ),
    ]
    ranked = rank(decisions)

    assert len(ranked) == 1
    assert ranked[0].parsed.title == "Dune"


def test_rank_none_seeders_sort_last():
    """Seeders None sorts after any numeric seeders among equal scores."""
    releases = [
        ReleaseCandidate(
            name="Dune.2021.1080p.BluRay.x264-GRP",
            size_bytes=8 * 1024**3,
            seeders=5,
        ),
        ReleaseCandidate(
            name="Dune.2021.1080p.BluRay.x264-GRP",
            size_bytes=8 * 1024**3,
            seeders=10,
        ),
    ]
    decisions = [
        evaluate(r, TITLE, PROFILE, DEFINITIONS) for r in releases
    ]
    # Manually create an accepted decision with None seeders
    none_seeders = Decision(
        release=ReleaseCandidate(
            name="Dune.2021.1080p.BluRay.x264-GRP",
            size_bytes=8 * 1024**3,
            seeders=None,
        ),
        parsed=ParsedRelease(
            title="Dune", year=2021, resolution=1080, source="BluRay",
            codec="x264", group="GRP", proper=False, repack=False,
            quality="Bluray-1080p",
        ),
        accepted=True,
        score=20,
        rejections=[],
    )
    decisions.append(none_seeders)
    ranked = rank(decisions)

    assert len(ranked) == 3
    # Score 20 (Bluray-1080p): seeders 10 > seeders 5 > None
    assert ranked[0].release.seeders == 10
    assert ranked[1].release.seeders == 5
    assert ranked[2].release.seeders is None


# ---------------------------------------------------------------------------
# Dataclass immutability
# ---------------------------------------------------------------------------


def test_decision_is_frozen():
    dec = evaluate(BLURAY_RELEASE, TITLE, PROFILE, DEFINITIONS)

    assert isinstance(dec, Decision)
    with pytest.raises(dataclasses.FrozenInstanceError):
        dec.score = 99  # type: ignore[misc]


def test_rejection_is_frozen():
    rej = Rejection(code="test", message="test")

    with pytest.raises(dataclasses.FrozenInstanceError):
        rej.code = "other"  # type: ignore[misc]


# ---------------------------------------------------------------------------
# ORM model compatibility
# ---------------------------------------------------------------------------


def test_engine_works_with_real_orm_models():
    """Engine accepts transient ORM model instances (no session needed)."""
    from all_togetharr.decisions.models import QualityDefinition, QualityProfile

    orm_def = QualityDefinition(
        id=1,
        name="Bluray-1080p",
        rank=5,
        min_mb_per_min=0.8,
        max_mb_per_min=12.0,
    )
    orm_profile = QualityProfile(
        id=1,
        name="HD",
        qualities=["Bluray-1080p", "WEBDL-1080p"],
        cutoff="Bluray-1080p",
        is_default=False,
    )

    definitions = {"Bluray-1080p": orm_def}
    title = Title(name="Dune", year=2021)
    release = ReleaseCandidate(
        name="Dune.2021.1080p.BluRay.x264-GRP",
        size_bytes=8 * 1024**3,
        seeders=50,
    )
    result = evaluate(release, title, orm_profile, definitions)

    assert result.accepted
    assert result.score == 20


def test_engine_rejects_with_real_orm_models():
    """Engine rejects correctly when using transient ORM model instances."""
    from all_togetharr.decisions.models import QualityDefinition, QualityProfile

    orm_def = QualityDefinition(
        id=1,
        name="Bluray-1080p",
        rank=5,
        min_mb_per_min=0.8,
        max_mb_per_min=12.0,
    )
    orm_profile = QualityProfile(
        id=1,
        name="HD",
        qualities=["Bluray-1080p"],
        cutoff="Bluray-1080p",
        is_default=False,
    )

    definitions = {"Bluray-1080p": orm_def}
    title = Title(name="Dune", year=2021)
    release = ReleaseCandidate(
        name="Wrong.2021.1080p.BluRay.x264-GRP",
        size_bytes=100 * 1024 * 1024,
        seeders=0,
    )
    result = evaluate(release, title, orm_profile, definitions, runtime_minutes=160)

    assert not result.accepted
    assert result.score == 0
    codes = {r.code for r in result.rejections}
    assert codes == {"size_too_small", "no_seeders", "title_mismatch"}
