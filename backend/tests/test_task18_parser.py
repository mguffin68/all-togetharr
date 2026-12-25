# ruff: noqa: E501  (one release per line keeps the table readable)
"""Task 18: release title parser."""

import dataclasses

import pytest

from all_togetharr.decisions.parser import QUALITY_NAMES, ParsedRelease, parse_release

# name, title, year, resolution, source, quality, codec, group
CASES = [
    # Common scene style
    ("The.Matrix.1999.1080p.BluRay.x264-GRP", "The Matrix", 1999, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("The Matrix 1999 1080p BluRay x264-GRP", "The Matrix", 1999, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("The Matrix (1999) 1080p BluRay x264-GRP", "The Matrix", 1999, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("the_matrix_1999_720p_bluray_x264-grp", "the matrix", 1999, 720, "BluRay", "Bluray-720p", "x264", "grp"),
    # Years inside titles
    ("2001.A.Space.Odyssey.1968.1080p.BluRay.x264-GRP", "2001 A Space Odyssey", 1968, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("Blade.Runner.2049.2017.2160p.UHD.BluRay.x265-GRP", "Blade Runner 2049", 2017, 2160, "BluRay", "Bluray-2160p", "x265", "GRP"),
    ("1917.2019.1080p.WEB-DL.DDP5.1.H.264-GRP", "1917", 2019, 1080, "WEB-DL", "WEBDL-1080p", "x264", "GRP"),
    # Punctuation and non-ASCII in titles
    ("Spider-Man.No.Way.Home.2021.1080p.WEB-DL.x264-GRP", "Spider-Man No Way Home", 2021, 1080, "WEB-DL", "WEBDL-1080p", "x264", "GRP"),
    ("Amélie.2001.1080p.BluRay.x264-GRP", "Amélie", 2001, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    # Remux
    ("Dune.2021.2160p.UHD.BluRay.REMUX.HDR.HEVC.Atmos-GRP", "Dune", 2021, 2160, "Remux", "Remux-2160p", "x265", "GRP"),
    ("Dune.2021.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-GRP", "Dune", 2021, 1080, "Remux", "Remux-1080p", "x264", "GRP"),
    # Web
    ("Dune.2021.1080p.WEBRip.x265-RARBG", "Dune", 2021, 1080, "WEBRip", "WEBRip-1080p", "x265", "RARBG"),
    ("Dune.2021.1080p.WEB.H264-GRP", "Dune", 2021, 1080, "WEB-DL", "WEBDL-1080p", "x264", "GRP"),
    ("Dune.2021.480p.WEB-DL.x264-GRP", "Dune", 2021, 480, "WEB-DL", "WEBDL-480p", "x264", "GRP"),
    ("Dune.2021.4K.WEB-DL.x265-GRP", "Dune", 2021, 2160, "WEB-DL", "WEBDL-2160p", "x265", "GRP"),
    ("Dune.2021.720p.AMZN.WEBRip.DDP5.1.x264-GRP", "Dune", 2021, 720, "WEBRip", "WEBRip-720p", "x264", "GRP"),
    # TV sources
    ("Dune.2021.720p.HDTV.x264-GRP", "Dune", 2021, 720, "HDTV", "HDTV-720p", "x264", "GRP"),
    ("Dune.2021.HDTV.XviD-GRP", "Dune", 2021, None, "HDTV", "SDTV", "XviD", "GRP"),
    # Disc rips
    ("Dune.2021.DVDRip.XviD-GRP", "Dune", 2021, None, "DVD", "DVD", "XviD", "GRP"),
    ("Dune.2021.1080p.BDRip.x264-GRP", "Dune", 2021, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("Dune.2021.720p.BRRip.x264-GRP", "Dune", 2021, 720, "BluRay", "Bluray-720p", "x264", "GRP"),
    ("Dune.2021.480p.BluRay.x264-GRP", "Dune", 2021, 480, "BluRay", "Bluray-480p", "x264", "GRP"),
    # Pre-release sources
    ("Dune.2021.HDCAM.x264-GRP", "Dune", 2021, None, "CAM", "CAM", "x264", "GRP"),
    ("Dune.2021.HDTS.x264-GRP", "Dune", 2021, None, "TS", "TELESYNC", "x264", "GRP"),
    ("Dune.2021.TS.XviD-GRP", "Dune", 2021, None, "TS", "TELESYNC", "XviD", "GRP"),
    # Title words that are also source keywords
    ("Charlotte's.Web.2006.1080p.BluRay.x264-GRP", "Charlotte's Web", 2006, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("Cam.2018.1080p.NF.WEB-DL.x264-GRP", "Cam", 2018, 1080, "WEB-DL", "WEBDL-1080p", "x264", "GRP"),
    ("The.Dvd.Club.2020.720p.WEBRip.x264-GRP", "The Dvd Club", 2020, 720, "WEBRip", "WEBRip-720p", "x264", "GRP"),
    ("Proper.Gentlemen.2015.1080p.BluRay.x264-GRP", "Proper Gentlemen", 2015, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    # Missing pieces
    ("Movie.Name.1080p.BluRay.x264-GRP", "Movie Name", None, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("Dune 2021 1080p WEB-DL", "Dune", 2021, 1080, "WEB-DL", "WEBDL-1080p", None, None),
    ("Dune 2021 1080p", "Dune", 2021, 1080, None, "Unknown", None, None),
    ("Dune 2021", "Dune", 2021, None, None, "Unknown", None, None),
    # File extensions and bracket tags
    ("Dune.2021.1080p.BluRay.x264-GRP.mkv", "Dune", 2021, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    ("Dune (2021) [1080p] [WEBRip] [x265] [YTS.MX]", "Dune", 2021, 1080, "WEBRip", "WEBRip-1080p", "x265", "YTS.MX"),
    ("Dune.2021.MULTi.1080p.BluRay.x264-GRP", "Dune", 2021, 1080, "BluRay", "Bluray-1080p", "x264", "GRP"),
    # Source as the last tag, joined to the group
    ("Dune.2021.1080p.BluRay-GRP", "Dune", 2021, 1080, "BluRay", "Bluray-1080p", None, "GRP"),
    ("Dune.2021.1080p.WEB-DL-GRP", "Dune", 2021, 1080, "WEB-DL", "WEBDL-1080p", None, "GRP"),
    ("Dune.2021.720p.WEBRip-GRP", "Dune", 2021, 720, "WEBRip", "WEBRip-720p", None, "GRP"),
    ("Dune.2021.PROPER.1080p.HDTV-GRP", "Dune", 2021, 1080, "HDTV", "HDTV-1080p", None, "GRP"),
]


@pytest.mark.parametrize(
    ("name", "title", "year", "resolution", "source", "quality", "codec", "group"),
    CASES,
    ids=[case[0] for case in CASES],
)
def test_parses_release_names(name, title, year, resolution, source, quality, codec, group):
    parsed = parse_release(name)

    assert parsed.title == title
    assert parsed.year == year
    assert parsed.resolution == resolution
    assert parsed.source == source
    assert parsed.quality == quality
    assert parsed.codec == codec
    assert parsed.group == group


@pytest.mark.parametrize(
    ("name", "proper", "repack"),
    [
        ("Dune.2021.PROPER.720p.BluRay.x264-GRP", True, False),
        ("Dune.2021.REPACK.1080p.WEB-DL.DDP5.1.H.264-GRP", False, True),
        ("Dune.2021.RERIP.1080p.WEBRip.x264-GRP", False, True),
        ("Dune.2021.1080p.BluRay.x264-GRP", False, False),
    ],
)
def test_detects_proper_and_repack(name, proper, repack):
    parsed = parse_release(name)

    assert parsed.proper is proper
    assert parsed.repack is repack
    assert parsed.title == "Dune"


def test_dts_audio_is_not_a_telesync():
    parsed = parse_release("Dune.2021.1080p.BluRay.DTS.x264-GRP")

    assert parsed.source == "BluRay"
    assert parsed.quality == "Bluray-1080p"


def test_matching_is_case_insensitive():
    lower = parse_release("dune.2021.1080p.bluray.x264-grp")
    upper = parse_release("DUNE.2021.1080P.BLURAY.X264-GRP")

    assert (lower.quality, lower.codec) == (upper.quality, upper.codec) == ("Bluray-1080p", "x264")


def test_empty_name_is_unknown():
    parsed = parse_release("")

    assert parsed.title == ""
    assert parsed.quality == "Unknown"
    assert parsed.year is None


def test_every_quality_is_a_known_name():
    names = [case[0] for case in CASES] + ["", "garbage", "Dune.2021.1080p.BluRay.DTS.x264-GRP"]

    for name in names:
        assert parse_release(name).quality in QUALITY_NAMES


def test_quality_names_are_ordered_lowest_first():
    assert QUALITY_NAMES[0] == "Unknown"
    assert QUALITY_NAMES[-1] == "Remux-2160p"
    assert QUALITY_NAMES.index("Bluray-1080p") < QUALITY_NAMES.index("Remux-1080p")
    assert QUALITY_NAMES.index("WEBDL-1080p") < QUALITY_NAMES.index("Bluray-1080p")
    assert QUALITY_NAMES.index("Remux-1080p") < QUALITY_NAMES.index("WEBDL-2160p")
    assert len(set(QUALITY_NAMES)) == len(QUALITY_NAMES)


def test_result_is_immutable():
    parsed = parse_release("Dune.2021.1080p.BluRay.x264-GRP")

    assert isinstance(parsed, ParsedRelease)
    with pytest.raises(dataclasses.FrozenInstanceError):
        parsed.title = "Other"  # type: ignore[misc]


def test_title_words_are_not_flags():
    parsed = parse_release("Proper.Gentlemen.2015.1080p.BluRay.x264-GRP")

    assert parsed.proper is False
