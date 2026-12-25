"""Task 86: the title downloads endpoint lists each download's episode ids."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event

from all_togetharr.catalog.models import Episode, Season, Title, TitleType
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def create_series(db, tmdb_id, name, episode_count=3):
    title = Title(type=TitleType.SERIES, tmdb_id=tmdb_id, name=name)
    db.add(title)
    db.flush()
    season = Season(season_number=1, title_id=title.id)
    for number in range(1, episode_count + 1):
        season.episodes.append(Episode(season_number=1, episode_number=number, monitored=True))
    db.add(season)
    db.commit()
    db.refresh(title)
    return title


def create_movie(db, tmdb_id, name):
    title = Title(type=TitleType.MOVIE, tmdb_id=tmdb_id, name=name)
    db.add(title)
    db.commit()
    db.refresh(title)
    return title


def series_episodes(db, series):
    return (
        db.query(Episode)
        .filter(Episode.title_id == series.id)
        .order_by(Episode.episode_number)
        .all()
    )


def create_download(db, title, client_tag, release_name, grabbed_at, **extra):
    download = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=client_tag,
        release_name=release_name,
        indexer_id=1,
        indexer_name="Test Indexer",
        size_bytes=1_000_000,
        grabbed_at=grabbed_at,
        **extra,
    )
    db.add(download)
    db.flush()
    return download


def link_episodes(db, download, episodes):
    for episode in episodes:
        db.add(DownloadEpisode(download_id=download.id, episode_id=episode.id))
    db.flush()


def count_statements_mentioning(client, url, needle):
    statements = []

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = client.app.state.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        assert client.get(url).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    return len([statement for statement in statements if needle in statement])


def test_series_download_lists_its_episode_ids(session, admin):
    series = create_series(session, tmdb_id=1, name="Breaking Bad")
    episodes = series_episodes(session, series)
    download = create_download(
        session, series, "tag-1", "Breaking.Bad.S01E01-E02.1080p",
        datetime(2026, 3, 1, tzinfo=UTC), state="downloading",
    )
    link_episodes(session, download, episodes[:2])
    session.commit()

    response = admin.get(f"/api/v1/titles/{series.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["episode_ids"] == [episodes[0].id, episodes[1].id]
    assert items[0]["episode_label"] == "S01E01-E02"


def test_movie_download_has_empty_episode_ids(session, admin):
    movie = create_movie(session, tmdb_id=2, name="Arrival")
    create_download(
        session, movie, "tag-2", "Arrival.2016.1080p", datetime(2026, 3, 1, tzinfo=UTC),
        state="completed",
    )
    session.commit()

    response = admin.get(f"/api/v1/titles/{movie.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert items[0]["episode_ids"] == []


def test_each_download_keeps_its_own_episode_ids(session, admin):
    series = create_series(session, tmdb_id=3, name="Severance", episode_count=4)
    episodes = series_episodes(session, series)
    first = create_download(
        session, series, "tag-3", "Severance.S01E01.1080p", datetime(2026, 3, 1, tzinfo=UTC)
    )
    second = create_download(
        session, series, "tag-4", "Severance.S01E02-E03.1080p", datetime(2026, 3, 2, tzinfo=UTC)
    )
    link_episodes(session, first, episodes[:1])
    link_episodes(session, second, episodes[1:3])
    session.commit()

    response = admin.get(f"/api/v1/titles/{series.id}/downloads")
    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["id"] for item in items] == [second.id, first.id]
    assert items[0]["episode_ids"] == [episodes[1].id, episodes[2].id]
    assert items[1]["episode_ids"] == [episodes[0].id]


def test_episode_ids_do_not_cost_a_query_per_download(session, admin):
    series = create_series(session, tmdb_id=4, name="The Big Bang Theory", episode_count=6)
    episodes = series_episodes(session, series)
    first = create_download(
        session, series, "tag-many-0", "The.Big.Bang.Theory.S01E01.1080p",
        datetime(2026, 3, 1, tzinfo=UTC),
    )
    link_episodes(session, first, episodes[0:2])
    session.commit()

    url = f"/api/v1/titles/{series.id}/downloads"
    one_download = count_statements_mentioning(admin, url, "download_episodes")

    for number in (1, 2):
        download = create_download(
            session, series, f"tag-many-{number}",
            f"The.Big.Bang.Theory.S01E0{number + 1}.1080p",
            datetime(2026, 3, 1 + number, tzinfo=UTC),
        )
        link_episodes(session, download, episodes[number:number + 2])
    session.commit()

    three_downloads = count_statements_mentioning(admin, url, "download_episodes")
    # The episode labels and the episode ids each cost one query, whatever the
    # number of downloads.
    assert one_download == 2
    assert three_downloads == one_download
