"""Task 30: Movie naming tests."""

import pytest

from all_togetharr.importer.naming import (
    DEFAULT_MOVIE_TEMPLATE,
    NamingContext,
    build_movie_path,
    preview_rename,
    validate_template,
)

# ── 1. Default template on a normal movie ──────────────────────────────────


def test_default_template_basic():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert path == "The Matrix (1999)/The Matrix (1999) [Bluray-1080p].mkv"


# ── 2. Proper and Repack ───────────────────────────────────────────────────


def test_proper_quality_full():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", proper=True, ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "Bluray-1080p Proper" in path
    assert "Repack" not in path


def test_repack_quality_full():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", repack=True, ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "Bluray-1080p Repack" in path
    assert "Proper" not in path


# ── 3. Missing year drops () cleanly ───────────────────────────────────────


def test_missing_year_drops_empty_brackets():
    ctx = NamingContext("The Matrix", None, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "()" not in path
    assert path == "The Matrix/The Matrix [Bluray-1080p].mkv"


# ── 4. Colon replacement ───────────────────────────────────────────────────


def test_colon_becomes_dash():
    ctx = NamingContext("Mission: Impossible", 1996, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "Mission - Impossible" in path


# ── 5. Slash in title becomes dash (no extra directory) ────────────────────


def test_slash_in_title_becomes_dash():
    ctx = NamingContext("AC/DC", 1980, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "AC-DC" in path
    # No extra directory created by the slash
    assert path.count("/") == 1  # only the path separator


# ── 6. Illegal characters removed + trailing dots trimmed ──────────────────


def test_illegal_chars_removed_and_trailing_dots_trimmed():
    ctx = NamingContext("Movie<Title>...", None, "Bluray-1080p", ext="mkv")
    path = build_movie_path("{Movie Title}/{Movie Title}.{ext}", ctx)
    assert "MovieTitle/MovieTitle.mkv" == path


# ── 7. Reserved name CON handled ───────────────────────────────────────────


def test_reserved_name_con():
    ctx = NamingContext("CON", None, "Bluray-1080p", ext="mkv")
    path = build_movie_path("{Movie Title}/{Movie Title}.{ext}", ctx)
    # The file stem "CON" is reserved → trailing _
    assert path.endswith("CON_.mkv")


# ── 8. Long title truncated to 255 bytes with multibyte ────────────────────


def test_long_multibyte_title_truncated():
    # Each Japanese char is 3 bytes; 84 chars = 252 bytes, plus emoji = 256
    long_title = "ア" * 84 + "🏠"
    ctx = NamingContext(long_title, 2024, "Bluray-1080p", ext="mkv")
    path = build_movie_path("{Movie Title}/{Movie Title}.{ext}", ctx)

    segments = path.split("/")
    for seg in segments:
        assert len(seg.encode("utf-8")) <= 255, f"segment too long: {len(seg.encode('utf-8'))}"

    # File stem must be within 251 bytes (255 - len(".mkv"))
    file_seg = segments[-1]
    stem = file_seg[:-4]
    assert len(stem.encode("utf-8")) <= 251


# ── 9. validate_template errors ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("template", "match"),
    [
        ("{Movie Title}/{Unknown}.{ext}", "Unknown token"),
        ("{Movie Title/{Release Year}.{ext}", "Unbalanced"),
        ("{Movie Title}/{Movie Title}.mkv", "must end with"),
        ("/{Movie Title}/{Movie Title}.{ext}", "must not start with"),
        ("{Movie Title}/../{Movie Title}.{ext}", "'..'"),
        ("{Movie Title}//{Movie Title}.{ext}", "empty"),
    ],
)
def test_validate_template_errors(template: str, match: str):
    with pytest.raises(ValueError, match=match):
        validate_template(template)


# ── 10. Rename preview: changed and unchanged ──────────────────────────────


def test_preview_rename_changed():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", ext="mkv")
    preview = preview_rename(
        current_path="/old/path/Movie Title (1999) [Bluray-1080p].mkv",
        root_path="/movies",
        template=DEFAULT_MOVIE_TEMPLATE,
        ctx=ctx,
    )
    assert preview.changed is True
    assert preview.new_path == "/movies/The Matrix (1999)/The Matrix (1999) [Bluray-1080p].mkv"


def test_preview_rename_unchanged():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", ext="mkv")
    preview = preview_rename(
        current_path="/movies/The Matrix (1999)/The Matrix (1999) [Bluray-1080p].mkv",
        root_path="/movies",
        template=DEFAULT_MOVIE_TEMPLATE,
        ctx=ctx,
    )
    assert preview.changed is False
    assert preview.current_path == preview.new_path


def test_preview_rename_ext_mismatch_raises():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", ext="mkv")
    with pytest.raises(ValueError, match="does not match"):
        preview_rename(
            current_path="/movies/file.avi",
            root_path="/movies",
            template=DEFAULT_MOVIE_TEMPLATE,
            ctx=ctx,
        )
