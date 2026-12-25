"""Task 62a: episode naming and list_videos tests."""

from pathlib import Path

import pytest

from all_togetharr.importer.files import (
    ImportFailure,
    list_videos,
    pick_main_video,
)
from all_togetharr.importer.naming import (
    DEFAULT_EPISODE_TEMPLATE,
    DEFAULT_MOVIE_TEMPLATE,
    EpisodeNamingContext,
    NamingContext,
    build_episode_path,
    build_movie_path,
)

# ── episode naming ──────────────────────────────────────────────────────────


def test_episode_default_template_basic():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(2, "Cat's in the Bag...")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert path == (
        "Breaking Bad (2008)/Season 01/"
        "Breaking Bad (2008) - S01E02 - "
        "Cat's in the Bag... [WEBDL-1080p].mkv"
    )


def test_episode_multi_episode():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, "Pilot"), (2, "Cat's in the Bag...")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "S01E01-E02" in path
    assert "Pilot + Cat's in the Bag..." in path


def test_episode_same_name_shown_once():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, "Pilot"), (2, "Pilot")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    # "Pilot" appears only once
    assert path.count("Pilot") == 1
    assert "Pilot + Pilot" not in path


def test_episode_no_names_tba():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, None), (2, None)],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "E01-E02 - TBA" in path


def test_episode_no_names_all_empty():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, ""), (2, "Pilot")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "Pilot" in path
    assert "TBA" not in path


def test_episode_season_zero():
    ctx = EpisodeNamingContext(
        series_title="Specials",
        series_year=2020,
        season=0,
        episodes=[(1, "Intro")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "Season 00" in path
    assert "S00E01" in path


def test_episode_special_characters_cleaned():
    ctx = EpisodeNamingContext(
        series_title="Test: Series",
        series_year=2020,
        season=1,
        episodes=[(1, "Episode: One/Part")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    # "/" in title becomes "-" in segment
    assert "Test - Series" in path
    # "/" in episode name becomes "-" via substitution replacer
    assert "Episode - One-Part" in path
    # ":" in title becomes "-" via _clean_segment
    assert "Test - Series" in path


def test_episode_proper():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, "Pilot")],
        quality="WEBDL-1080p",
        ext="mkv",
        proper=True,
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "[WEBDL-1080p Proper]" in path


def test_episode_series_year_none():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=None,
        season=1,
        episodes=[(1, "Pilot")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "()" not in path
    assert "Breaking Bad/Season 01/Breaking Bad - S01E01 - Pilot [WEBDL-1080p].mkv" == path


def test_episode_movie_token_rejected():
    with pytest.raises(ValueError, match="Unknown token"):
        build_episode_path("{Movie Title}/{Movie Title}.{ext}",
                          EpisodeNamingContext(
                              series_title="X", series_year=2020, season=1,
                              episodes=[(1, "E")], quality="1080p", ext="mkv",
                          ))


def test_movie_template_unchanged():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert path == "The Matrix (1999)/The Matrix (1999) [Bluray-1080p].mkv"


def test_movie_template_proper_unchanged():
    ctx = NamingContext("The Matrix", 1999, "Bluray-1080p", proper=True, ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "Bluray-1080p Proper" in path


def test_movie_template_missing_year_unchanged():
    ctx = NamingContext("The Matrix", None, "Bluray-1080p", ext="mkv")
    path = build_movie_path(DEFAULT_MOVIE_TEMPLATE, ctx)
    assert "()" not in path
    assert path == "The Matrix/The Matrix [Bluray-1080p].mkv"


def test_episode_repack():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, "Pilot")],
        quality="WEBDL-1080p",
        ext="mkv",
        repack=True,
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "[WEBDL-1080p Repack]" in path


def test_episode_quality_none():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(1, "Pilot")],
        quality=None,
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    assert "[]" not in path


def test_episode_distinct_names_ordered():
    ctx = EpisodeNamingContext(
        series_title="Breaking Bad",
        series_year=2008,
        season=1,
        episodes=[(3, "Third"), (1, "First"), (2, "Second")],
        quality="WEBDL-1080p",
        ext="mkv",
    )
    path = build_episode_path(DEFAULT_EPISODE_TEMPLATE, ctx)
    # Episode numbers sorted: 1, 2, 3 -> "01-E03"
    assert "S01E01-E03" in path
    # Names in order: "First + Second + Third"
    assert "First + Second + Third" in path


# ── list_videos ─────────────────────────────────────────────────────────────


def test_list_videos_folder_with_samples(tmp_path: Path):
    season = tmp_path / "Season 1"
    season.mkdir()

    # Episode files
    (season / "e01.mkv").write_bytes(b"ep1")
    (season / "e02.mkv").write_bytes(b"ep2")
    (season / "e03.mp4").write_bytes(b"ep3")

    # Sample directory (should be pruned)
    sample_dir = season / "Sample"
    sample_dir.mkdir()
    (sample_dir / "e01.sample.mkv").write_bytes(b"sample")

    # Sample file in stem (should be skipped)
    (season / "e02-sample.mkv").write_bytes(b"sample_stem")

    # Non-video file
    (season / "info.nfo").write_bytes(b"info")

    result = list_videos(season)
    assert len(result) == 3
    assert result == sorted([
        season / "e01.mkv",
        season / "e02.mkv",
        season / "e03.mp4",
    ])


def test_list_videos_single_file(tmp_path: Path):
    video = tmp_path / "movie.mkv"
    video.write_bytes(b"video")
    result = list_videos(video)
    assert result == [video]


def test_list_videos_missing(tmp_path: Path):
    with pytest.raises(ImportFailure, match="source_missing"):
        list_videos(tmp_path / "nonexistent")


def test_list_videos_no_video(tmp_path: Path):
    season = tmp_path / "Season 1"
    season.mkdir()
    (season / "info.nfo").write_bytes(b"info")
    (season / "readme.txt").write_bytes(b"readme")
    with pytest.raises(ImportFailure, match="no_video"):
        list_videos(season)


def test_list_videos_single_non_video_file(tmp_path: Path):
    txt = tmp_path / "readme.txt"
    txt.write_bytes(b"readme")
    with pytest.raises(ImportFailure, match="no_video"):
        list_videos(txt)


def test_list_videos_sample_dir_pruned(tmp_path: Path):
    season = tmp_path / "Season 1"
    season.mkdir()
    (season / "e01.mkv").write_bytes(b"ep1")
    samples = season / "samples"
    samples.mkdir()
    (samples / "extra.mkv").write_bytes(b"extra")
    result = list_videos(season)
    assert len(result) == 1
    assert result[0] == season / "e01.mkv"


# ── pick_main_video still works ────────────────────────────────────────────


def test_pick_main_video_unchanged(tmp_path: Path):
    sample = tmp_path / "sample.mkv"
    sample.write_bytes(b"x" * 1000)
    small = tmp_path / "small.mp4"
    small.write_bytes(b"small")
    large = tmp_path / "large.avi"
    large.write_bytes(b"l" * 10000)
    result = pick_main_video(tmp_path)
    assert result == large
