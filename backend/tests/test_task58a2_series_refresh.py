"""Task 58a2: nightly refresh of series seasons and episodes. TMDB is always a fake transport."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleType,
)
from all_togetharr.catalog.series_refresh import refresh_series
from all_togetharr.metadata.tmdb import TmdbClient

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"

ROUTES = {
    "/3/tv/1396": "tv_1396.json",
    "/3/tv/1396/season/0": "tv_1396_season_0.json",
    "/3/tv/1396/season/1": "tv_1396_season_1.json",
}

SERIES_TMDB_ID = 1396


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeTmdb:
    """Replays fixtures. Records every request."""

    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))


@pytest.fixture
def fake():
    return FakeTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


def store_title(session, tmdb_id=SERIES_TMDB_ID, title_type=TitleType.SERIES, monitored=True):
    title = Title(type=title_type, tmdb_id=tmdb_id, name="Stored", monitored=monitored)
    session.add(title)
    session.commit()
    return title


def get_season(session, title_id, season_number):
    return session.scalar(
        select(Season).where(Season.title_id == title_id, Season.season_number == season_number)
    )


def get_episode(session, title_id, season_number, episode_number):
    return session.scalar(
        select(Episode).where(
            Episode.title_id == title_id,
            Episode.season_number == season_number,
            Episode.episode_number == episode_number,
        )
    )


def test_missing_episodes_added_with_season_monitored_flag(session, tmdb):
    title = store_title(session, monitored=True)
    season0 = Season(season_number=0, monitored=False)
    season0.episodes.append(
        Episode(episode_number=1, name="Good Cop Bad Dog", air_date=None, monitored=False)
    )
    season = Season(season_number=1, monitored=True)
    season.episodes.append(
        Episode(episode_number=1, name="Pilot", air_date=date(2008, 1, 20), monitored=True)
    )
    title.seasons.append(season0)
    title.seasons.append(season)
    session.commit()

    result = refresh_series(session, tmdb)

    assert result == {"checked": 1, "updated": 0, "added": 1, "failed": 0}
    episode = get_episode(session, title.id, 1, 2)
    assert episode is not None
    assert episode.monitored is True
    assert episode.name == "Cat's in the Bag..."
    assert episode.air_date == date(2008, 1, 27)


def test_missing_episodes_added_with_season_unmonitored_flag(session, tmdb):
    title = store_title(session, monitored=True)
    season0 = Season(season_number=0, monitored=False)
    season0.episodes.append(
        Episode(episode_number=1, name="Good Cop Bad Dog", air_date=None, monitored=False)
    )
    season = Season(season_number=1, monitored=False)
    season.episodes.append(
        Episode(episode_number=1, name="Pilot", air_date=date(2008, 1, 20), monitored=False)
    )
    title.seasons.append(season0)
    title.seasons.append(season)
    session.commit()

    result = refresh_series(session, tmdb)

    assert result == {"checked": 1, "updated": 0, "added": 1, "failed": 0}
    episode = get_episode(session, title.id, 1, 2)
    assert episode is not None
    assert episode.monitored is False


def test_stale_episode_updated_and_monitored_and_file_id_unchanged(session, tmdb):
    title = store_title(session, monitored=True)
    media_file = MediaFile(title_id=title.id, path="/data/episode1.mkv", size=100)
    session.add(media_file)
    session.flush()
    season = Season(season_number=1, monitored=True)
    season.episodes.append(
        Episode(
            episode_number=1,
            name="Stale name",
            air_date=date(2000, 1, 1),
            monitored=True,
            file_id=media_file.id,
        )
    )
    title.seasons.append(season)
    session.commit()

    result = refresh_series(session, tmdb)

    assert result == {"checked": 1, "updated": 1, "added": 2, "failed": 0}
    episode = get_episode(session, title.id, 1, 1)
    assert episode.name == "Pilot"
    assert episode.air_date == date(2008, 1, 20)
    assert episode.monitored is True
    assert episode.file_id == media_file.id


def test_season_0_created_unmonitored(session, tmdb):
    title = store_title(session, monitored=True)

    refresh_series(session, tmdb)

    season0 = get_season(session, title.id, 0)
    assert season0 is not None
    assert season0.monitored is False
    season1 = get_season(session, title.id, 1)
    assert season1 is not None
    assert season1.monitored is True


def test_new_season_on_unmonitored_title_created_unmonitored(session, tmdb):
    title = store_title(session, monitored=False)

    refresh_series(session, tmdb)

    season1 = get_season(session, title.id, 1)
    assert season1 is not None
    assert season1.monitored is False


def test_episode_not_on_tmdb_is_kept(session, tmdb):
    title = store_title(session, monitored=True)
    season0 = Season(season_number=0, monitored=False)
    season0.episodes.append(
        Episode(episode_number=1, name="Good Cop Bad Dog", air_date=None, monitored=False)
    )
    season = Season(season_number=1, monitored=True)
    season.episodes.append(
        Episode(episode_number=1, name="Pilot", air_date=date(2008, 1, 20), monitored=True)
    )
    season.episodes.append(
        Episode(episode_number=99, name="Extra", air_date=None, monitored=True)
    )
    title.seasons.append(season0)
    title.seasons.append(season)
    session.commit()

    refresh_series(session, tmdb)

    assert get_episode(session, title.id, 1, 99) is not None


def test_movie_title_is_not_touched(session, tmdb, fake):
    store_title(session, tmdb_id=999, title_type=TitleType.MOVIE, monitored=True)

    result = refresh_series(session, tmdb)

    assert result["checked"] == 0
    assert [request.url.path for request in fake.requests] == []


def test_tmdb_error_counts_failed_and_next_series_is_refreshed(session, tmdb):
    store_title(session, tmdb_id=9999, monitored=True)
    title = store_title(session, tmdb_id=SERIES_TMDB_ID, monitored=True)

    result = refresh_series(session, tmdb)

    assert result == {"checked": 2, "updated": 0, "added": 3, "failed": 1}
    assert get_season(session, title.id, 1) is not None
    assert get_episode(session, title.id, 1, 1) is not None


def test_second_run_reports_no_additions_or_updates(session, tmdb):
    title = store_title(session, monitored=True)
    season0 = Season(season_number=0, monitored=False)
    season0.episodes.append(
        Episode(episode_number=1, name="Good Cop Bad Dog", air_date=None, monitored=False)
    )
    season = Season(season_number=1, monitored=True)
    season.episodes.append(
        Episode(episode_number=1, name="Pilot", air_date=date(2008, 1, 20), monitored=True)
    )
    title.seasons.append(season0)
    title.seasons.append(season)
    session.commit()

    refresh_series(session, tmdb)
    result = refresh_series(session, tmdb)

    assert result == {"checked": 1, "updated": 0, "added": 0, "failed": 0}


def test_tvdb_and_imdb_ids_filled_only_when_missing(session, tmdb):
    title = store_title(session, monitored=True)

    refresh_series(session, tmdb)

    session.expire_all()
    stored = session.get(Title, title.id)
    assert stored.tvdb_id == 81189
    assert stored.imdb_id == "tt0903747"


def test_tvdb_and_imdb_ids_not_overwritten(session, tmdb):
    title = store_title(session, monitored=True)
    title.tvdb_id = 12345
    title.imdb_id = "tt0000001"
    session.commit()

    refresh_series(session, tmdb)

    session.expire_all()
    stored = session.get(Title, title.id)
    assert stored.tvdb_id == 12345
    assert stored.imdb_id == "tt0000001"
