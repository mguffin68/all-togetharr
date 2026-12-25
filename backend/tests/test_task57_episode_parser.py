# ruff: noqa: E501  (one release per line keeps the table readable)
"""Task 57: TV episode information in release names."""

from datetime import date

import pytest

from all_togetharr.decisions.episode_parser import EpisodeInfo, parse_episode_info
from all_togetharr.decisions.parser import ParsedRelease, parse_release

# name, title, year, season, episodes, season_pack, full_series, seasons, air_date, quality
CASES = [
    # S01E02 forms
    ("The.Office.US.S03E05.720p.HDTV.x264-GROUP", "The Office US", None, 3, [5], False, False, [3], None, "HDTV-720p"),
    ("Show.S01E01.1080p.WEB-DL.DDP5.1.H.264-NTb", "Show", None, 1, [1], False, False, [1], None, "WEBDL-1080p"),
    ("Breaking.Bad.S05E14.Ozymandias.1080p.BluRay.x264-ROVERS", "Breaking Bad", None, 5, [14], False, False, [5], None, "Bluray-1080p"),
    ("breaking.bad.s1e2.720p.hdtv.x264-grp", "breaking bad", None, 1, [2], False, False, [1], None, "HDTV-720p"),
    ("Severance.S02.E03.2160p.ATVP.WEB-DL.DDP5.1.Atmos.H.265-FLUX", "Severance", None, 2, [3], False, False, [2], None, "WEBDL-2160p"),
    ("Severance S02 E03 1080p WEB H264-GRP", "Severance", None, 2, [3], False, False, [2], None, "WEBDL-1080p"),
    ("The_Bear_S03E01_1080p_WEBRip_x265-GRP", "The Bear", None, 3, [1], False, False, [3], None, "WEBRip-1080p"),
    ("Shogun - S01E04 - The Eightfold Fence 1080p WEB-DL", "Shogun", None, 1, [4], False, False, [1], None, "WEBDL-1080p"),
    ("Slow.Horses.S04E06.REPACK.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb.mkv", "Slow Horses", None, 4, [6], False, False, [4], None, "WEBDL-1080p"),
    ("Andor.S01E01.PROPER.720p.WEB.h264-GRP", "Andor", None, 1, [1], False, False, [1], None, "WEBDL-720p"),
    ("[GRP] The.Expanse.S06E01.1080p.WEB-DL", "The Expanse", None, 6, [1], False, False, [6], None, "WEBDL-1080p"),
    ("Show.Name.S01E02-GRP", "Show Name", None, 1, [2], False, False, [1], None, "Unknown"),
    ("Mr.Robot.S04E13.Hello.Elliot.480p.HDTV.x264-GRP", "Mr Robot", None, 4, [13], False, False, [4], None, "HDTV-480p"),
    ("Attack.on.Titan.S04E28v2.1080p.WEBRip.x264-GRP", "Attack on Titan", None, 4, [28], False, False, [4], None, "WEBRip-1080p"),
    ("Firefly.S01E01.DVDRip.XviD-GRP", "Firefly", None, 1, [1], False, False, [1], None, "DVD"),
    # Multi-episode forms
    ("Friends.S01E01E02.720p.BluRay.x264-GRP", "Friends", None, 1, [1, 2], False, False, [1], None, "Bluray-720p"),
    ("Friends.S01E01-E03.1080p.WEB-DL.x264-GRP", "Friends", None, 1, [1, 2, 3], False, False, [1], None, "WEBDL-1080p"),
    ("Friends.S01E01-03.HDTV.x264-GRP", "Friends", None, 1, [1, 2, 3], False, False, [1], None, "SDTV"),
    ("Friends.S01E01E02E03.720p.WEBRip.x264-GRP", "Friends", None, 1, [1, 2, 3], False, False, [1], None, "WEBRip-720p"),
    ("Lost.S02E23E24.Live.Together.Die.Alone.720p.BluRay.x264-GRP", "Lost", None, 2, [23, 24], False, False, [2], None, "Bluray-720p"),
    ("Show.S01.E01-E02.1080p.WEB-DL-GRP", "Show", None, 1, [1, 2], False, False, [1], None, "WEBDL-1080p"),
    # 1x02 forms
    ("Seinfeld.1x02.The.Stakeout.DVDRip.XviD-GRP", "Seinfeld", None, 1, [2], False, False, [1], None, "DVD"),
    ("Seinfeld.01x02.720p.HDTV.x264-GRP", "Seinfeld", None, 1, [2], False, False, [1], None, "HDTV-720p"),
    ("Seinfeld 1x02-1x03 720p HDTV", "Seinfeld", None, 1, [2, 3], False, False, [1], None, "HDTV-720p"),
    ("Seinfeld.1x02x03.HDTV.XviD-GRP", "Seinfeld", None, 1, [2, 3], False, False, [1], None, "SDTV"),
    ("seinfeld_10x05_hdtv-grp", "seinfeld", None, 10, [5], False, False, [10], None, "SDTV"),
    # Single season packs
    ("The.Wire.S01.1080p.BluRay.x264-GRP", "The Wire", None, 1, [], True, False, [1], None, "Bluray-1080p"),
    ("The Wire Season 1 1080p BluRay x265-GRP", "The Wire", None, 1, [], True, False, [1], None, "Bluray-1080p"),
    ("The.Wire.Season.01.720p.WEB-DL.x264-GRP", "The Wire", None, 1, [], True, False, [1], None, "WEBDL-720p"),
    ("The.Wire.S02.Complete.720p.HDTV.x264-GRP", "The Wire", None, 2, [], True, False, [2], None, "HDTV-720p"),
    ("The Wire Season 3 Complete 1080p WEBRip x265-GRP", "The Wire", None, 3, [], True, False, [3], None, "WEBRip-1080p"),
    ("The.Wire.S04-GRP", "The Wire", None, 4, [], True, False, [4], None, "Unknown"),
    # Multi-season packs
    ("The.Sopranos.S01-S06.1080p.BluRay.x265-GRP", "The Sopranos", None, None, [], False, True, [1, 2, 3, 4, 5, 6], None, "Bluray-1080p"),
    ("The.Sopranos.S01-03.720p.BluRay.x264-GRP", "The Sopranos", None, None, [], False, True, [1, 2, 3], None, "Bluray-720p"),
    ("The Sopranos Seasons 1-3 1080p WEB-DL", "The Sopranos", None, None, [], False, True, [1, 2, 3], None, "WEBDL-1080p"),
    ("The.Sopranos.Season.1-3.DVDRip.XviD-GRP", "The Sopranos", None, None, [], False, True, [1, 2, 3], None, "DVD"),
    ("The.Sopranos.S01.S02.1080p.BluRay.x264-GRP", "The Sopranos", None, None, [], False, True, [1, 2], None, "Bluray-1080p"),
    ("The.Sopranos.S01.S02.S03.720p.HDTV-GRP", "The Sopranos", None, None, [], False, True, [1, 2, 3], None, "HDTV-720p"),
    # Complete Series
    ("Firefly.Complete.Series.1080p.BluRay.x264-GRP", "Firefly", None, None, [], False, True, [], None, "Bluray-1080p"),
    ("Firefly The Complete Series 720p WEB-DL", "Firefly", None, None, [], False, True, [], None, "WEBDL-720p"),
    # Daily shows
    ("The.Daily.Show.2024.01.05.Guest.Name.720p.WEB.h264-GRP", "The Daily Show", None, None, [], False, False, [], date(2024, 1, 5), "WEBDL-720p"),
    ("Jeopardy.2024-03-15.1080p.HDTV.x264-GRP", "Jeopardy", None, None, [], False, False, [], date(2024, 3, 15), "HDTV-1080p"),
    ("The Late Show 2023 11 30 720p WEB H264-GRP", "The Late Show", None, None, [], False, False, [], date(2023, 11, 30), "WEBDL-720p"),
    # Titles with a year before the token
    ("Doctor.Who.2005.S01E01.Rose.720p.BluRay.x264-GRP", "Doctor Who", 2005, 1, [1], False, False, [1], None, "Bluray-720p"),
    ("Battlestar.Galactica.(2003).S02E01.1080p.BluRay.x264-GRP", "Battlestar Galactica", 2003, 2, [1], False, False, [2], None, "Bluray-1080p"),
    ("Doctor.Who.2005.S01.1080p.BluRay.x265-GRP", "Doctor Who", 2005, 1, [], True, False, [1], None, "Bluray-1080p"),
    ("Last.Week.Tonight.with.John.Oliver.2014.2024.02.18.1080p.WEB-DL-GRP", "Last Week Tonight with John Oliver", 2014, None, [], False, False, [], date(2024, 2, 18), "WEBDL-1080p"),
    ("1923.S01E01.1080p.WEB-DL.DDP5.1.H.264-GRP", "1923", None, 1, [1], False, False, [1], None, "WEBDL-1080p"),
]

# Movies that must stay movies: name, title, year, quality
MOVIES = [
    ("Blade.Runner.2049.2017.1080p.BluRay.x264-GRP", "Blade Runner 2049", 2017, "Bluray-1080p"),
    ("1917.2019.2160p.UHD.BluRay.x265-GRP", "1917", 2019, "Bluray-2160p"),
    ("Dune.2021.1080p.WEB-DL.DDP5.1.H.265-GRP", "Dune", 2021, "WEBDL-1080p"),
    ("Top.Gun.Maverick.2022.2160p.WEB-DL.DDP7.1.Atmos.x265-GRP", "Top Gun Maverick", 2022, "WEBDL-2160p"),
    ("Some.Movie.2019.1080p", "Some Movie", 2019, "Unknown"),
    ("Heat.1995.720p.BluRay.x264-GRP2019", "Heat", 1995, "Bluray-720p"),
    ("Se7en.1995.1080p.BluRay.x264-GRP", "Se7en", 1995, "Bluray-1080p"),
    ("S1m0ne.2002.720p.WEB-DL.x264-S01", "S1m0ne", 2002, "WEBDL-720p"),
    ("Season.of.the.Witch.2011.1080p.BluRay.x264-GRP", "Season of the Witch", 2011, "Bluray-1080p"),
    ("Apollo.13.1995.1080p.BluRay.DTS-HD.MA.7.1.x264-GRP", "Apollo 13", 1995, "Bluray-1080p"),
    ("2001.A.Space.Odyssey.1968.1080p.BluRay.x264-GRP", "2001 A Space Odyssey", 1968, "Bluray-1080p"),
    ("Fantastic.4.2015.720p.HDTV.x264-GRP", "Fantastic 4", 2015, "HDTV-720p"),
]


@pytest.mark.parametrize(
    ("name", "title", "year", "season", "episodes", "season_pack", "full_series", "seasons", "air_date", "quality"),
    CASES,
    ids=[case[0] for case in CASES],
)
def test_parses_tv_release(name, title, year, season, episodes, season_pack, full_series, seasons, air_date, quality):
    parsed = parse_release(name)
    assert parsed.title == title
    assert parsed.year == year
    assert parsed.season == season
    assert parsed.episodes == episodes
    assert parsed.season_pack == season_pack
    assert parsed.full_series == full_series
    assert parsed.seasons == seasons
    assert parsed.air_date == air_date
    assert parsed.quality == quality


@pytest.mark.parametrize(("name", "title", "year", "quality"), MOVIES, ids=[m[0] for m in MOVIES])
def test_movies_stay_movies(name, title, year, quality):
    parsed = parse_release(name)
    assert parsed.title == title
    assert parsed.year == year
    assert parsed.quality == quality
    assert parsed.season is None
    assert parsed.episodes == []
    assert parsed.season_pack is False
    assert parsed.full_series is False
    assert parsed.seasons == []
    assert parsed.air_date is None
    assert parse_episode_info(name) == EpisodeInfo()


def test_tv_names_keep_group_codec_and_flags():
    parsed = parse_release("Show.S01E01.1080p.WEB-DL.DDP5.1.H.264-NTb")
    assert (parsed.resolution, parsed.source, parsed.codec, parsed.group) == (1080, "WEB-DL", "x264", "NTb")
    repack = parse_release("Slow.Horses.S04E06.REPACK.1080p.ATVP.WEB-DL.DDP5.1.H.264-NTb.mkv")
    assert repack.repack is True
    assert parse_release("Andor.S01E01.PROPER.720p.WEB.h264-GRP").proper is True


def test_invalid_dates_are_not_daily():
    assert parse_episode_info("Show.2024.02.30.720p.HDTV-GRP").air_date is None
    assert parse_episode_info("Show.1900.01.05.720p.HDTV-GRP").air_date is None


def test_existing_constructor_calls_keep_working():
    parsed = ParsedRelease(
        title="Dune", year=2021, resolution=1080, source="BluRay", codec="x264",
        group="GRP", proper=False, repack=False, quality="Bluray-1080p",
    )
    assert parsed.season is None
    assert parsed.episodes == []
    assert parsed.seasons == []
    assert parsed.air_date is None


def test_empty_name():
    assert parse_episode_info("") == EpisodeInfo()
    assert parse_release("").season is None
