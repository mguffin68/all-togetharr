"""Task 60a1: match_episodes pure function tests."""

from dataclasses import dataclass
from datetime import date, timedelta

from all_togetharr.decisions.episode_match import SearchScope, match_episodes
from all_togetharr.decisions.parser import parse_release


@dataclass(frozen=True, slots=True)
class SimpleEpisode:
    """Minimal episode object for tests — no DB required."""

    season_number: int
    episode_number: int
    air_date: date | None
    monitored: bool = True
    file_id: int | None = None

    def __lt__(self, other):
        return (self.season_number, self.episode_number) < (
            other.season_number,
            other.episode_number,
        )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _eh_s1():
    """Example Harbor season 1 — 7 episodes, all aired in 2008."""
    return [
        SimpleEpisode(1, 1, date(2008, 1, 20)),
        SimpleEpisode(1, 2, date(2008, 1, 27)),
        SimpleEpisode(1, 3, date(2008, 2, 10)),
        SimpleEpisode(1, 4, date(2008, 2, 17)),
        SimpleEpisode(1, 5, date(2008, 2, 24)),
        SimpleEpisode(1, 6, date(2008, 3, 9)),
        SimpleEpisode(1, 7, date(2008, 3, 16)),
    ]


def _eh_s2():
    """Example Harbor season 2 — 7 episodes, one unaired."""
    return [
        SimpleEpisode(2, 1, date(2009, 3, 8)),
        SimpleEpisode(2, 2, date(2009, 3, 15)),
        SimpleEpisode(2, 3, date(2009, 3, 22)),
        SimpleEpisode(2, 4, date(2009, 3, 29)),
        SimpleEpisode(2, 5, date(2009, 4, 5)),
        SimpleEpisode(2, 6, date(2009, 4, 12)),
        SimpleEpisode(2, 7, None),  # unaired
    ]


EH_S1 = _eh_s1()
EH_S2 = _eh_s2()
TODAY = date(2024, 6, 15)
SCOPE_S1E1 = SearchScope(season=1, episode=1)
SCOPE_S1 = SearchScope(season=1)


def _match(name):
    """Helper: parse a release name and match against Example Harbor S1."""
    return match_episodes(
        parse_release(name),
        EH_S1,
        SCOPE_S1E1,
        series_type="standard",
        today=TODAY,
    )


# ---------------------------------------------------------------------------
# Invented titles from fixtures — accepted
# ---------------------------------------------------------------------------

def test_single_episode_accepted():
    """S01E01 released for S01E1 search — accepted."""
    result = _match("Example Harbor S01E01 1080p HEVC x265-GRP1")
    assert result.rejections == []
    assert len(result.episodes) == 1
    assert result.episodes[0].episode_number == 1
    assert result.is_season_pack is False


def test_season_pack_accepted():
    """S01E03 released for season-scope search — accepted."""
    result = match_episodes(
        parse_release("Example Harbor S01E03 2160p WEB-DL DTS-HD MA 5 1 HEVC-GRP2"),
        EH_S1,
        SCOPE_S1,
        series_type="standard",
        today=TODAY,
    )
    assert result.rejections == []
    assert len(result.episodes) == 1
    assert result.episodes[0].episode_number == 3
    assert result.is_season_pack is False


def test_season_pack_for_season_scope():
    """S01 season pack for season-scope — accepted."""
    result = match_episodes(
        parse_release("Example Harbor S01 2160p WEB-DL DD 5 1 H 265-EXAMPLE"),
        EH_S1,
        SCOPE_S1,
        series_type="standard",
        today=TODAY,
    )
    assert result.rejections == []
    assert len(result.episodes) == 7
    assert result.is_season_pack is True


def test_season_pack_for_episode_scope():
    """S01 season pack for episode-scope — rejected season_pack."""
    result = match_episodes(
        parse_release("Example Harbor S01 2160p WEB-DL DD 5 1 H 265-EXAMPLE"),
        EH_S1,
        SCOPE_S1E1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "season_pack" in codes
    assert result.is_season_pack is True
    assert len(result.episodes) == 7


def test_multi_season_pack_rejected():
    """s01-s03 multi-season pack — rejected."""
    result = _match("Example Harbor s01-s03 2160p uhd")
    codes = [r.code for r in result.rejections]
    assert "multi_season_pack" in codes


# ---------------------------------------------------------------------------
# Multi-episode release
# ---------------------------------------------------------------------------

def test_multi_episode_one_unmonitored():
    """Show S01E01E02 covers 2 episodes; one unmonitored → not_monitored."""
    multi_eps = [
        SimpleEpisode(1, 1, date(2008, 1, 20)),
        SimpleEpisode(1, 2, date(2008, 1, 27), monitored=False),
    ]
    result = match_episodes(
        parse_release("Show S01E01E02 1080p WEB x264-GRP1"),
        multi_eps,
        SearchScope(season=1),
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "not_monitored" in codes
    assert len(result.episodes) == 2
    assert result.is_season_pack is False


# ---------------------------------------------------------------------------
# Wrong season, unknown episode, not_an_episode
# ---------------------------------------------------------------------------

def test_wrong_season():
    """S02 release for S01 search — rejected wrong_season."""
    result = match_episodes(
        parse_release("Example Harbor S02E01 1080p BluRay x264-GRP1"),
        EH_S1,
        SCOPE_S1E1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "wrong_season" in codes


def test_unknown_episode():
    """S01E09 not in episode list — rejected unknown_episode."""
    result = match_episodes(
        parse_release("Example Harbor S01E09 Unknown 1080p WEB x264-GRP1"),
        EH_S1,
        SCOPE_S1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "unknown_episode" in codes


def test_not_an_episode():
    """Movie title — rejected not_an_episode."""
    result = _match("Some Movie 2008 1080p BluRay x264-GRP1")
    codes = [r.code for r in result.rejections]
    assert "not_an_episode" in codes


# ---------------------------------------------------------------------------
# Season pack with no monitored episodes
# ---------------------------------------------------------------------------

def test_season_pack_no_monitored():
    """Season pack where no episodes are monitored → not_monitored."""
    unmonitored = [
        SimpleEpisode(
            1, i, date(2008, 1, 20) + timedelta(days=i), monitored=False
        )
        for i in range(1, 8)
    ]
    result = match_episodes(
        parse_release("Example Harbor S01 2160p WEB-DL DD 5 1 H 265-EXAMPLE"),
        unmonitored,
        SCOPE_S1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "not_monitored" in codes
    assert result.is_season_pack is True


# ---------------------------------------------------------------------------
# Aired checks
# ---------------------------------------------------------------------------

def test_season_pack_not_aired():
    """Season 2 pack with unaired episode → rejected not_aired."""
    result = match_episodes(
        parse_release("Example Harbor S02 2160p WEB-DL DD 5 1 H 265-EXAMPLE"),
        EH_S2,
        SearchScope(season=2),
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "not_aired" in codes
    assert result.is_season_pack is True


def test_single_unaired_episode():
    """Single episode release for unaired episode → rejected not_aired."""
    result = match_episodes(
        parse_release("Example Harbor S02E07 1080p WEB x264-GRP1"),
        EH_S2,
        SearchScope(season=2, episode=7),
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "not_aired" in codes


# ---------------------------------------------------------------------------
# Daily series
# ---------------------------------------------------------------------------

def test_daily_match():
    """Daily show release with air_date matches episode aired that day."""
    parsed = parse_release("The Daily Show 2024 01 05 1080p WEB h264-GRP1")
    assert parsed.air_date == date(2024, 1, 5)

    daily_eps = [
        SimpleEpisode(1, 1, date(2024, 1, 4)),
        SimpleEpisode(1, 2, date(2024, 1, 5)),
        SimpleEpisode(1, 3, date(2024, 1, 6)),
    ]
    result = match_episodes(
        parsed,
        daily_eps,
        SearchScope(season=1),
        series_type="daily",
        today=TODAY,
    )
    assert result.rejections == []
    assert len(result.episodes) == 1
    assert result.episodes[0].episode_number == 2


def test_daily_unknown_episode():
    """Daily release with a date that has no episode → unknown_episode."""
    parsed = parse_release("The Daily Show 2024 01 20 1080p WEB h264-GRP1")
    assert parsed.air_date == date(2024, 1, 20)

    daily_eps = [
        SimpleEpisode(1, 1, date(2024, 1, 4)),
        SimpleEpisode(1, 2, date(2024, 1, 5)),
    ]
    result = match_episodes(
        parsed,
        daily_eps,
        SearchScope(season=1),
        series_type="daily",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "unknown_episode" in codes


# ---------------------------------------------------------------------------
# Multiple rejections collected together
# ---------------------------------------------------------------------------

def test_multiple_rejections_collected():
    """Wrong season + unknown episode + wrong episode in one case."""
    result = match_episodes(
        parse_release("Example Harbor S02E01E02 1080p WEB x264-GRP1"),
        EH_S1,
        SearchScope(season=1, episode=5),
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    # wrong_season (S02 vs S1), unknown_episode (S02E01/S02E02 not in S1),
    # wrong_episode (looking for E5, release has E1,E2)
    assert "wrong_season" in codes
    assert "unknown_episode" in codes
    assert "wrong_episode" in codes
    assert len(result.rejections) >= 3


def test_standard_dated_release():
    """Standard series + date-only release (no season/episodes) → not_an_episode."""
    result = match_episodes(
        parse_release("Show 2024 01 05 1080p WEB x264-GRP1"),
        EH_S1,
        SCOPE_S1E1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "not_an_episode" in codes
    assert result.episodes == []


def test_daily_wrong_season():
    """Daily release with episodes in a different season → wrong_season."""
    parsed = parse_release("The Daily Show 2024 01 05 1080p WEB h264-GRP1")
    assert parsed.air_date == date(2024, 1, 5)

    daily_eps = [
        SimpleEpisode(2, 1, date(2024, 1, 5)),
        SimpleEpisode(2, 2, date(2024, 1, 6)),
    ]
    result = match_episodes(
        parsed,
        daily_eps,
        SearchScope(season=1),
        series_type="daily",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "wrong_season" in codes


def test_daily_wrong_episode():
    """Daily release with episode scope that doesn't match → wrong_episode."""
    parsed = parse_release("The Daily Show 2024 01 05 1080p WEB h264-GRP1")
    assert parsed.air_date == date(2024, 1, 5)

    daily_eps = [
        SimpleEpisode(1, 1, date(2024, 1, 5)),
        SimpleEpisode(1, 2, date(2024, 1, 6)),
    ]
    result = match_episodes(
        parsed,
        daily_eps,
        SearchScope(season=1, episode=3),
        series_type="daily",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "wrong_episode" in codes


def test_season_pack_no_season_in_db():
    """Season pack for a season not in the DB → unknown_episode."""
    result = match_episodes(
        parse_release("Example Harbor S05 2160p WEB-DL DD 5 1 H 265-EXAMPLE"),
        EH_S1,
        SearchScope(season=5),
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "unknown_episode" in codes
    assert result.is_season_pack is True


def test_wrong_episode_specific():
    """S01E03 released for S01E1 search → wrong_episode."""
    result = match_episodes(
        parse_release("Example Harbor S01E03 2160p WEB-DL DTS-HD MA 5 1 HEVC-GRP2"),
        EH_S1,
        SCOPE_S1E1,
        series_type="standard",
        today=TODAY,
    )
    codes = [r.code for r in result.rejections]
    assert "wrong_episode" in codes
    assert len(result.rejections) == 1
    assert result.rejections[0].message == "Release is S01E03, searching S01E01"
