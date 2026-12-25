"""Task 161a: UTF-8 truncation helper in importer naming (Gitea #74)."""

from all_togetharr.importer.naming import (
    NamingContext,
    _clean_segment,
    _truncate_utf8,
    build_movie_path,
)


def test_short_text_unchanged():
    assert _truncate_utf8("abc", 255) == "abc"
    assert _truncate_utf8("a" * 255, 255) == "a" * 255


def test_ascii_cut_to_limit():
    assert _truncate_utf8("a" * 300, 255) == "a" * 255


def test_multibyte_never_split():
    # 2-byte é: 255 bytes fit 127 é (254 bytes), never 127.5
    assert _truncate_utf8("é" * 200, 255) == "é" * 127
    # 3-byte ア then a 4-byte emoji: emoji does not fit, cut before it
    assert _truncate_utf8("ア" * 84 + "🏠", 255) == "ア" * 84


def test_movie_path_file_and_folder_truncated():
    ctx = NamingContext("é" * 200, 2024, "Bluray-1080p", ext="mkv")
    path = build_movie_path("{Movie Title}/{Movie Title}.{ext}", ctx)
    folder, file = path.split("/")
    assert folder == "é" * 127  # 254 bytes, directory cut to 255
    assert file == "é" * 125 + ".mkv"  # stem limit 251 bytes -> 125 é = 250 bytes


def test_file_without_matching_ext_truncated():
    # build_movie_path requires templates ending in ".{ext}" (validate_template),
    # so the file-without-matching-extension branch is exercised via _clean_segment.
    result = _clean_segment("é" * 200, True, "mkv")
    assert len(result.encode("utf-8")) <= 255
    assert result == "é" * 127
