"""Task 182a: expose the movie's Jellyfin item id on the title detail."""

from all_togetharr.catalog.models import MediaFile, Title, TitleType
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def create_title(db, tmdb_id, name, type=TitleType.MOVIE):
    title = Title(type=type, tmdb_id=tmdb_id, name=name)
    db.add(title)
    db.flush()
    return title


def create_file(db, title, path, size=1, **extra):
    media_file = MediaFile(title_id=title.id, path=path, size=size, **extra)
    db.add(media_file)
    db.flush()
    return media_file


def test_movie_detail_exposes_jellyfin_item_id(client):
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        title = create_title(db, tmdb_id=1, name="Movie")
        create_file(db, title, "/media/a.mkv", jellyfin_item_id="a" * 32)
        db.commit()
        title_id = title.id

    response = client.get(f"/api/v1/titles/{title_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] == "a" * 32


def test_lowest_file_id_wins(client):
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        title = create_title(db, tmdb_id=2, name="Movie")
        # null id first, so the null-id file has the lowest file id and must
        # be skipped by the source when picking the id
        create_file(db, title, "/media/null.mkv", jellyfin_item_id=None)
        lower = create_file(db, title, "/media/low.mkv", jellyfin_item_id="a" * 32)
        higher = create_file(db, title, "/media/high.mkv", jellyfin_item_id="b" * 32)
        db.commit()
        title_id = title.id
        assert higher.id > lower.id

    response = client.get(f"/api/v1/titles/{title_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] == "a" * 32


def test_movie_without_files_or_id_is_null(client):
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        no_files = create_title(db, tmdb_id=3, name="No Files")
        no_id = create_title(db, tmdb_id=4, name="No Id")
        blank_id = create_title(db, tmdb_id=6, name="Blank Id")
        blank_then_real = create_title(db, tmdb_id=7, name="Blank Then Real")
        create_file(db, no_id, "/media/no-id.mkv", jellyfin_item_id=None)
        create_file(db, blank_id, "/media/blank.mkv", jellyfin_item_id="")
        create_file(db, blank_then_real, "/media/blank2.mkv", jellyfin_item_id="")
        create_file(db, blank_then_real, "/media/real.mkv", jellyfin_item_id="d" * 32)
        db.commit()
        no_files_id = no_files.id
        no_id_id = no_id.id
        blank_id_id = blank_id.id
        blank_then_real_id = blank_then_real.id

    response = client.get(f"/api/v1/titles/{no_files_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] is None

    response = client.get(f"/api/v1/titles/{no_id_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] is None

    response = client.get(f"/api/v1/titles/{blank_id_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] is None

    response = client.get(f"/api/v1/titles/{blank_then_real_id}")
    assert response.status_code == 200
    assert response.json()["jellyfin_item_id"] == "d" * 32


def test_series_detail_is_null(client):
    from all_togetharr.catalog.models import Episode, Season

    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        title = create_title(db, tmdb_id=5, name="Series", type=TitleType.SERIES)
        season = Season(title_id=title.id, season_number=1)
        db.add(season)
        db.flush()
        file = create_file(db, title, "/media/ep.mkv", jellyfin_item_id="c" * 32)
        episode = Episode(
            title_id=title.id,
            season_number=1,
            episode_number=1,
            file_id=file.id,
        )
        db.add(episode)
        db.commit()
        title_id = title.id

    response = client.get(f"/api/v1/titles/{title_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["jellyfin_item_id"] is None


def test_list_items_do_not_contain_jellyfin_item_id(client):
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        title = create_title(db, tmdb_id=6, name="Movie")
        create_file(db, title, "/media/list.mkv", jellyfin_item_id="d" * 32)
        db.commit()

    response = client.get("/api/v1/titles")
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert "jellyfin_item_id" not in items[0]