"""Task 97b: SeasonResponse.size_bytes — sum of MediaFile.size per season."""

from datetime import date

import pytest

from all_togetharr.catalog.models import Episode, MediaFile, Season, Title, TitleType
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


def create_series(session, tmdb_id=1, name="Test Series"):
    title = Title(type=TitleType.SERIES, tmdb_id=tmdb_id, name=name)
    session.add(title)
    session.commit()
    return title


def create_season(session, title, season_number, episode_numbers):
    season = Season(season_number=season_number)
    for n in episode_numbers:
        season.episodes.append(Episode(
            episode_number=n,
            name=f"Episode {n}",
            air_date=date(2022, 2, 18),
            monitored=True,
        ))
    title.seasons.append(season)
    session.commit()
    return season


def create_file(session, title, path, size):
    media_file = MediaFile(title_id=title.id, path=path, size=size)
    session.add(media_file)
    session.commit()
    return media_file


def get_detail(admin, title_id):
    response = admin.get(f"/api/v1/titles/{title_id}")
    assert response.status_code == 200
    return response.json()


def season_by_number(detail, season_number):
    return next(s for s in detail["seasons"] if s["season_number"] == season_number)


def test_season_size_sums_distinct_files_per_season(session, admin):
    title = create_series(session)
    season = create_season(session, title, 1, [1, 2, 3])
    file_a = create_file(session, title, "/shows/t/s01e01.mkv", 1_000_000)
    file_b = create_file(session, title, "/shows/t/s01e02.mkv", 2_000_000)
    file_c = create_file(session, title, "/shows/t/s01e03.mkv", 3_000_000)
    season.episodes[0].file = file_a
    season.episodes[1].file = file_b
    season.episodes[2].file = file_c
    session.commit()

    detail = get_detail(admin, title.id)
    assert season_by_number(detail, 1)["size_bytes"] == 6_000_000


def test_file_covering_several_episodes_counts_once(session, admin):
    title = create_series(session)
    season = create_season(session, title, 1, [1, 2])
    shared = create_file(session, title, "/shows/t/s01.mkv", 5_000_000)
    season.episodes[0].file = shared
    season.episodes[1].file = shared
    session.commit()

    detail = get_detail(admin, title.id)
    assert season_by_number(detail, 1)["size_bytes"] == 5_000_000


def test_season_size_is_zero_without_files(session, admin):
    title = create_series(session)
    create_season(session, title, 1, [1, 2])

    detail = get_detail(admin, title.id)
    assert season_by_number(detail, 1)["size_bytes"] == 0


def test_season_size_excludes_other_seasons(session, admin):
    title = create_series(session)
    season1 = create_season(session, title, 1, [1])
    season2 = create_season(session, title, 2, [1])
    file_1 = create_file(session, title, "/shows/t/s01e01.mkv", 1_500_000)
    file_2 = create_file(session, title, "/shows/t/s02e01.mkv", 2_500_000)
    season1.episodes[0].file = file_1
    season2.episodes[0].file = file_2
    session.commit()

    detail = get_detail(admin, title.id)
    assert season_by_number(detail, 1)["size_bytes"] == 1_500_000
    assert season_by_number(detail, 2)["size_bytes"] == 2_500_000


def test_season_size_excludes_files_of_other_titles(session, admin):
    title = create_series(session, tmdb_id=1, name="Test Series")
    other = create_series(session, tmdb_id=2, name="Other Series")
    season = create_season(session, title, 1, [1])
    own = create_file(session, title, "/shows/t/s01e01.mkv", 1_000_000)
    create_file(session, other, "/shows/o/s01e01.mkv", 9_000_000)
    season.episodes[0].file = own
    session.commit()

    detail = get_detail(admin, title.id)
    assert season_by_number(detail, 1)["size_bytes"] == 1_000_000


def test_patch_season_returns_size_bytes(session, admin):
    title = create_series(session)
    season = create_season(session, title, 1, [1, 2])
    file_a = create_file(session, title, "/shows/t/s01e01.mkv", 1_000_000)
    file_b = create_file(session, title, "/shows/t/s01e02.mkv", 2_000_000)
    season.episodes[0].file = file_a
    season.episodes[1].file = file_b
    session.commit()

    response = admin.patch(
        f"/api/v1/titles/{title.id}/seasons/1",
        json={"monitored": False},
    )
    assert response.status_code == 200
    assert response.json()["size_bytes"] == 3_000_000
