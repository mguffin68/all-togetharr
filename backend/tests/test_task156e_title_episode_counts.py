from datetime import UTC, datetime, timedelta

from all_togetharr.catalog.models import Episode, MediaFile, Season, Title, TitleType
from tests.test_task14_browse import TITLES_URL, api, count_queries, login_as, session  # noqa: F401

TODAY = datetime.now(UTC).date()
PAST = TODAY - timedelta(days=30)
FUTURE = TODAY + timedelta(days=30)


def add_series(session, tmdb_id, episodes, series_status=None):  # noqa: F811
    """episodes: list of (monitored, air_date, has_file)."""
    title = Title(
        type=TitleType.SERIES, tmdb_id=tmdb_id, name=f"S{tmdb_id}", series_status=series_status
    )
    season = Season(season_number=1, monitored=True)
    title.seasons.append(season)
    session.add(title)
    session.flush()
    for n, (monitored, air_date, has_file) in enumerate(episodes, start=1):
        ep = Episode(episode_number=n, name=f"E{n}", air_date=air_date, monitored=monitored)
        season.episodes.append(ep)
        if has_file:
            mf = MediaFile(title_id=title.id, path=f"/m/{tmdb_id}/{n}.mkv", size=1)
            session.add(mf)
            session.flush()
            ep.file_id = mf.id
    session.commit()
    return title.id


def item_for(api, title_id):  # noqa: F811
    body = api.get(TITLES_URL, params={"page_size": 200}).json()
    return next(i for i in body["items"] if i["id"] == title_id)


def test_counts_mixed_episodes(session, api):  # noqa: F811
    title_id = add_series(
        session,
        101,
        [
            (True, PAST, True),
            (True, PAST, False),
            (True, FUTURE, False),
            (True, None, False),
            (False, PAST, False),
            (False, PAST, True),
        ],
        series_status="continuing",
    )
    item = item_for(api, title_id)
    assert item["episode_count"] == 3
    assert item["episode_file_count"] == 2
    assert item["series_status"] == "continuing"


def test_complete_series(session, api):  # noqa: F811
    title_id = add_series(
        session, 102, [(True, PAST, True), (True, PAST, True)], series_status="ended"
    )
    item = item_for(api, title_id)
    assert item["episode_count"] == 2
    assert item["episode_file_count"] == 2
    assert item["series_status"] == "ended"


def test_series_without_episodes(session, api):  # noqa: F811
    title_id = add_series(session, 103, [])
    item = item_for(api, title_id)
    assert item["episode_count"] == 0
    assert item["episode_file_count"] == 0
    assert item["series_status"] is None


def test_only_future_episodes(session, api):  # noqa: F811
    title_id = add_series(session, 104, [(True, FUTURE, False), (True, None, False)])
    item = item_for(api, title_id)
    assert item["episode_count"] == 0
    assert item["episode_file_count"] == 0


def test_aired_today_counts(session, api):  # noqa: F811
    title_id = add_series(session, 105, [(True, TODAY, False)])
    item = item_for(api, title_id)
    assert item["episode_count"] == 1
    assert item["episode_file_count"] == 0


def test_movie_has_no_counts(session, api):  # noqa: F811
    session.add(Title(type=TitleType.MOVIE, tmdb_id=77, name="M"))
    session.commit()
    body = api.get(TITLES_URL, params={"page_size": 200}).json()
    item = next(i for i in body["items"] if i["tmdb_id"] == 77)
    assert item["episode_count"] is None
    assert item["episode_file_count"] is None
    assert item["series_status"] is None


def test_list_query_count_constant_with_series(session, api):  # noqa: F811
    add_series(session, 901, [(True, PAST, True)])
    one = count_queries(api, TITLES_URL)
    for tmdb_id in range(902, 907):
        add_series(session, tmdb_id, [(True, PAST, True), (True, PAST, True)])
    assert count_queries(api, TITLES_URL) == one