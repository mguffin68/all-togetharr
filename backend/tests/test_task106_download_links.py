"""Task 106: files and episodes carry their linked completed download id."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import event

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleType,
)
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


def create_movie(db, tmdb_id, name):
    title = Title(type=TitleType.MOVIE, tmdb_id=tmdb_id, name=name)
    db.add(title)
    db.commit()
    db.refresh(title)
    return title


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


def create_file(db, title, path, size, **extra):
    media_file = MediaFile(title_id=title.id, path=path, size=size, **extra)
    db.add(media_file)
    db.flush()
    return media_file


def link_episodes(db, download, episodes):
    for episode in episodes:
        db.add(DownloadEpisode(download_id=download.id, episode_id=episode.id))
    db.flush()


def completed_download(db, title, tag, name, grabbed_at, imported_at=None, **extra):
    return create_download(
        db, title, tag, name, grabbed_at,
        state="completed",
        imported_at=imported_at if imported_at is not None else grabbed_at,
        **extra,
    )


def count_statements(client, url, needle):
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


def test_movie_file_reports_completed_download_id(session, admin):
    title = create_movie(session, 1, "Arrival")
    download = completed_download(
        session, title, "tag-1", "Arrival.2016.1080p",
        datetime(2026, 3, 1, tzinfo=UTC),
        imported_at=datetime(2026, 3, 2, tzinfo=UTC),
    )
    media_file = create_file(session, title, "/movies/Arrival.2016.1080p.mkv", 1_000_000)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")

    assert response.status_code == 200
    items = response.json()["items"]
    assert items[0]["id"] == media_file.id
    assert items[0]["download_id"] == download.id


def test_movie_file_reports_none_for_in_progress_download(session, admin):
    title = create_movie(session, 2, "Arrival")
    create_download(
        session, title, "tag-1", "Arrival.2016.1080p",
        datetime(2026, 3, 1, tzinfo=UTC), state="downloading",
    )
    create_file(session, title, "/movies/Arrival.2016.1080p.mkv", 1_000_000)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")

    assert response.status_code == 200
    assert response.json()["items"][0]["download_id"] is None


def test_series_episode_and_file_report_pack_download_id(session, admin):
    series = create_series(session, 3, "Severance", episode_count=3)
    episodes = series_episodes(session, series)
    download = completed_download(
        session, series, "tag-1", "Severance.S01E01-E03.1080p",
        datetime(2026, 3, 1, tzinfo=UTC),
        imported_at=datetime(2026, 3, 2, tzinfo=UTC),
    )
    link_episodes(session, download, episodes)
    media_file = create_file(session, series, "/tv/Severance/S01E01-E03.mkv", 3_000_000)
    for episode in episodes:
        episode.file_id = media_file.id
    session.commit()

    response = admin.get(f"/api/v1/titles/{series.id}/files")

    assert response.status_code == 200
    items = response.json()["items"]
    assert items[0]["id"] == media_file.id
    assert items[0]["download_id"] == download.id

    detail = admin.get(f"/api/v1/titles/{series.id}")
    assert detail.status_code == 200
    season_episodes = detail.json()["seasons"][0]["episodes"]
    assert [ep["download_id"] for ep in season_episodes] == [download.id] * 3


def test_library_imported_title_reports_none(session, admin):
    series = create_series(session, 4, "Severance", episode_count=2)
    episodes = series_episodes(session, series)
    media_file = create_file(session, series, "/tv/Severance/S01E01-E02.mkv", 2_000_000)
    for episode in episodes:
        episode.file_id = media_file.id
    session.commit()

    files = admin.get(f"/api/v1/titles/{series.id}/files")
    assert files.status_code == 200
    assert files.json()["items"][0]["download_id"] is None

    detail = admin.get(f"/api/v1/titles/{series.id}")
    assert detail.status_code == 200
    season_episodes = detail.json()["seasons"][0]["episodes"]
    assert [ep["download_id"] for ep in season_episodes] == [None, None]


def test_failed_and_paused_downloads_never_win_over_completed(session, admin):
    title = create_movie(session, 5, "Arrival")
    failed = create_download(
        session, title, "tag-failed", "Arrival.failed",
        datetime(2026, 3, 5, tzinfo=UTC), state="failed",
        imported_at=datetime(2026, 3, 6, tzinfo=UTC),
    )
    paused = create_download(
        session, title, "tag-paused", "Arrival.paused",
        datetime(2026, 3, 4, tzinfo=UTC), state="paused",
        imported_at=datetime(2026, 3, 5, tzinfo=UTC),
    )
    completed = completed_download(
        session, title, "tag-completed", "Arrival.completed",
        datetime(2026, 3, 1, tzinfo=UTC),
        imported_at=datetime(2026, 3, 2, tzinfo=UTC),
    )
    create_file(session, title, "/movies/Arrival.mkv", 1_000_000)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")

    assert response.status_code == 200
    assert response.json()["items"][0]["download_id"] == completed.id
    assert failed.id != completed.id
    assert paused.id != completed.id


def test_most_recent_completed_download_wins(session, admin):
    title = create_movie(session, 6, "Arrival")
    older = completed_download(
        session, title, "tag-older", "Arrival.older",
        datetime(2026, 2, 1, tzinfo=UTC),
        imported_at=datetime(2026, 2, 2, tzinfo=UTC),
    )
    newer = completed_download(
        session, title, "tag-newer", "Arrival.newer",
        datetime(2026, 3, 1, tzinfo=UTC),
        imported_at=datetime(2026, 3, 2, tzinfo=UTC),
    )
    create_file(session, title, "/movies/Arrival.mkv", 1_000_000)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/files")

    assert response.status_code == 200
    assert response.json()["items"][0]["download_id"] == newer.id
    assert older.id != newer.id


def test_files_endpoint_query_count_does_not_grow_with_files(session, admin):
    title = create_movie(session, 7, "Arrival")
    completed_download(
        session, title, "tag-1", "Arrival.2016.1080p",
        datetime(2026, 3, 1, tzinfo=UTC),
        imported_at=datetime(2026, 3, 2, tzinfo=UTC),
    )
    create_file(session, title, "/movies/Arrival.1.mkv", 1_000_000)
    session.commit()

    one_file = count_statements(admin, f"/api/v1/titles/{title.id}/files", "media_files")

    for index in range(2, 7):
        create_file(session, title, f"/movies/Arrival.{index}.mkv", 1_000_000)
    session.commit()

    many_files = count_statements(admin, f"/api/v1/titles/{title.id}/files", "media_files")

    assert many_files == one_file


def test_detail_endpoint_query_count_does_not_grow_with_episodes(session, admin):
    small = create_series(session, 8, "Small", episode_count=2)
    large = create_series(session, 9, "Large", episode_count=8)
    for series in (small, large):
        download = completed_download(
            session, series, f"tag-{series.id}", "Series.1080p",
            datetime(2026, 3, 1, tzinfo=UTC),
            imported_at=datetime(2026, 3, 2, tzinfo=UTC),
        )
        link_episodes(session, download, series_episodes(session, series))
    session.commit()

    small_count = count_statements(admin, f"/api/v1/titles/{small.id}", "episodes")
    large_count = count_statements(admin, f"/api/v1/titles/{large.id}", "episodes")

    assert small_count == large_count
