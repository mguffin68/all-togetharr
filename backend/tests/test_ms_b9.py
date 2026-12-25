"""Stage 3 B9: apply_matches writes matched ids and watched marks, no commit."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server.sync import apply_matches
from all_togetharr.platform.migrations import run_migrations


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sync.db'}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def _movie(db, name="Movie"):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=1000 + len(name),
        name=name,
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    return title


def _file(db, title, path, *, jellyfin_item_id=None):
    media_file = MediaFile(
        title_id=title.id,
        path=path,
        size=100,
        jellyfin_item_id=jellyfin_item_id,
    )
    db.add(media_file)
    db.flush()
    return media_file


def _series(db, name="Show"):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=2000 + len(name),
        name=name,
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    db.add(Season(title_id=title.id, season_number=1))
    db.flush()
    return title


def _episode(db, series, number):
    episode = Episode(
        title_id=series.id,
        season_number=1,
        episode_number=number,
        name=f"Episode {number}",
    )
    db.add(episode)
    db.flush()
    return episode


def test_matched_and_unmatched_files(db_session):
    title = _movie(db_session)
    matched_file = _file(db_session, title, "/movies/matched.mkv")
    missing_file = _file(db_session, title, "/movies/missing.mkv", jellyfin_item_id="stale-id")
    explicit_none = _file(db_session, title, "/movies/none.mkv", jellyfin_item_id="stale-too")
    db_session.commit()

    result = apply_matches(
        db_session,
        {
            matched_file.id: "server-item-1",
            explicit_none.id: None,
        },
        {},
        {},
        {},
    )

    assert result == {"matched": 1, "unmatched": 2, "users": 0, "episodes": 0}
    assert matched_file.jellyfin_item_id == "server-item-1"
    assert missing_file.jellyfin_item_id is None
    assert explicit_none.jellyfin_item_id is None


def test_series_and_movie_rules(db_session):
    series = _series(db_session)
    ep1 = _episode(db_session, series, 1)
    ep2 = _episode(db_session, series, 2)
    ep3 = _episode(db_session, series, 3)
    ep1_file = _file(db_session, series, "/series/s01e01.mkv")
    ep2_file = _file(db_session, series, "/series/s01e02.mkv")
    ep3_file = _file(db_session, series, "/series/s01e03.mkv")
    ep1.file_id = ep1_file.id
    ep2.file_id = ep2_file.id
    ep3.file_id = ep3_file.id

    movie = _movie(db_session, name="A Film")
    movie_file = _file(db_session, movie, "/movies/film.mkv")
    db_session.commit()

    result = apply_matches(
        db_session,
        {
            ep1_file.id: "ep-1",
            ep2_file.id: "ep-2",
            movie_file.id: "movie-1",
        },
        {series.id: "series-1"},
        {
            "mike": {"ep-1", "ep-2", "movie-1"},
            "anna": {"ep-1"},
        },
        {"mike": "Mike", "anna": "Anna"},
    )

    assert result == {"matched": 3, "unmatched": 1, "users": 2, "episodes": 2}
    assert ep1_file.jellyfin_item_id == "ep-1"
    assert ep2_file.jellyfin_item_id == "ep-2"
    assert ep3_file.jellyfin_item_id is None
    assert movie_file.jellyfin_item_id == "movie-1"

    assert series.jellyfin_item_id == "series-1"
    assert series.watched_by == ["Mike"]
    assert ep1.watched_by == ["Anna", "Mike"]
    assert ep2.watched_by == ["Mike"]
    assert ep3.watched_by == []

    assert movie.jellyfin_item_id is None
    assert movie.watched_by == ["Mike"]


def test_partly_watched_series(db_session):
    series = _series(db_session)
    ep1 = _episode(db_session, series, 1)
    ep2 = _episode(db_session, series, 2)
    ep1_file = _file(db_session, series, "/series/one.mkv")
    ep2_file = _file(db_session, series, "/series/two.mkv")
    ep1.file_id = ep1_file.id
    ep2.file_id = ep2_file.id
    db_session.commit()

    result = apply_matches(
        db_session,
        {ep1_file.id: "ep-1", ep2_file.id: "ep-2"},
        {series.id: "series-1"},
        {
            "partial": {"ep-1"},
            "complete": {"ep-1", "ep-2"},
        },
        {"partial": "Partial", "complete": "Complete"},
    )

    assert result == {"matched": 2, "unmatched": 0, "users": 2, "episodes": 2}
    assert ep1.watched_by == ["Complete", "Partial"]
    assert ep2.watched_by == ["Complete"]
    assert series.watched_by == ["Complete"]


def test_series_with_no_matched_episodes_clears_stale_marks(db_session):
    series = _series(db_session)
    series.jellyfin_item_id = "stale-series"
    series.watched_by = ["Stale"]
    ep1 = _episode(db_session, series, 1)
    ep1.watched_by = ["Stale"]
    db_session.commit()

    result = apply_matches(db_session, {}, {}, {}, {})

    assert result == {"matched": 0, "unmatched": 0, "users": 0, "episodes": 0}
    assert series.jellyfin_item_id is None
    assert series.watched_by == []
    assert ep1.watched_by == []


def test_apply_matches_does_not_commit(db_session):
    series = _series(db_session)
    ep1 = _episode(db_session, series, 1)
    ep1_file = _file(db_session, series, "/series/one.mkv", jellyfin_item_id="old-ep")
    ep1.file_id = ep1_file.id
    series.jellyfin_item_id = "old-series"
    series.watched_by = ["Old"]
    ep1.watched_by = ["Old"]
    db_session.commit()

    apply_matches(
        db_session,
        {ep1_file.id: "ep-1"},
        {series.id: "series-1"},
        {"u1": {"ep-1"}},
        {"u1": "New"},
    )
    assert ep1_file.jellyfin_item_id == "ep-1"
    assert series.jellyfin_item_id == "series-1"
    assert series.watched_by == ["New"]

    db_session.rollback()
    db_session.expire_all()

    assert db_session.get(MediaFile, ep1_file.id).jellyfin_item_id == "old-ep"
    stored_series = db_session.get(Title, series.id)
    assert stored_series.jellyfin_item_id == "old-series"
    assert stored_series.watched_by == ["Old"]
    stored_ep = db_session.get(Episode, ep1.id)
    assert stored_ep.watched_by == ["Old"]
