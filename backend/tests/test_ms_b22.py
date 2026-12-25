"""Stage 3 B22: catalog title and episode links use the active server."""

import pytest

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
MOVIE_UUID = "02c00106-e0f5-0d00-0000-000000000000"
MOVIE_CONTENT_ID = "movie-tmdb-228064"
EPISODE_UUID = "02c30207-b3d6-3901-0200-000000000000"
EPISODE_CONTENT_ID = "episode-imdb-tt0944947-1-2"
SERIES_UUID = "02c10306-ba8e-1200-0000-000000000000"
SERIES_CONTENT_ID = "series-tvdb-296762"


@pytest.fixture
def logged_in(client):
    client.app.state.job_runner.stop()
    with client.app.state.session_factory() as db:
        create_user(db, "Viewer", Role.VIEWER, password=PASSWORD)
        db.commit()
    resp = client.post("/api/v1/auth/login", json={"name": "Viewer", "password": PASSWORD})
    assert resp.status_code == 200
    return client


def _add_server(db, kind, *, active, base_url, public_url=None, native_url=None, enabled=True):
    row = MediaServer(
        kind=kind,
        base_url=base_url,
        public_url=public_url,
        native_url=native_url,
        api_key_encrypted="enc-key",
        enabled=enabled,
        path_mappings=[],
        is_active=active,
    )
    db.add(row)
    db.flush()
    return row


def _add_content(db, *, series_id, movie_file_id, episode_file_id):
    series = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Show",
        status=TitleStatus.AVAILABLE,
        monitored=True,
        jellyfin_item_id=series_id,
    )
    db.add(series)
    db.flush()
    season = Season(title_id=series.id, season_number=1)
    db.add(season)
    db.flush()
    episode_file = MediaFile(
        title_id=series.id,
        path="/tv/show/s01e01.mkv",
        size=10,
        jellyfin_item_id=episode_file_id,
    )
    db.add(episode_file)
    db.flush()
    db.add(
        Episode(
            title_id=series.id,
            season_number=1,
            episode_number=1,
            name="Pilot",
            file_id=episode_file.id,
        )
    )
    movie = Title(
        type=TitleType.MOVIE,
        tmdb_id=228064,
        name="Movie",
        status=TitleStatus.AVAILABLE,
        monitored=True,
    )
    db.add(movie)
    db.flush()
    movie_file = MediaFile(
        title_id=movie.id,
        path="/movies/movie.mkv",
        size=10,
        jellyfin_item_id=movie_file_id,
    )
    db.add(movie_file)
    db.flush()
    return series.id, movie.id


def _urls(client, series_id, movie_id):
    detail = client.get(f"/api/v1/titles/{series_id}").json()
    season = detail["seasons"][0]
    episode = season["episodes"][0]
    movie_detail = client.get(f"/api/v1/titles/{movie_id}").json()
    listing = client.get("/api/v1/titles").json()["items"]
    by_id = {item["id"]: item for item in listing}
    return {
        "series_detail": detail["jellyfin_url"],
        "episode": episode["jellyfin_url"],
        "movie_detail": movie_detail["jellyfin_url"],
        "movie_list": by_id[movie_id]["jellyfin_url"],
        "series_list": by_id[series_id]["jellyfin_url"],
        "season_episode_key": "jellyfin_url" in episode,
    }


def test_jellyfin_links_unchanged_and_trailing_slash_fixed(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096/",
            public_url="https://jf.public.test/",
        )
        series_id, movie_id = _add_content(
            db,
            series_id="ser-1",
            movie_file_id="mov-1",
            episode_file_id="ep-1",
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] == "https://jf.public.test/web/#/details?id=ser-1"
    assert urls["series_list"] == "https://jf.public.test/web/#/details?id=ser-1"
    assert urls["movie_detail"] == "https://jf.public.test/web/#/details?id=mov-1"
    assert urls["movie_list"] == "https://jf.public.test/web/#/details?id=mov-1"
    assert urls["episode"] == "https://jf.public.test/web/#/details?id=ep-1"
    assert urls["season_episode_key"] is True


def test_jellyfin_base_url_trailing_slash_has_single_slash_on_episode(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096/",
            public_url=None,
        )
        series_id, movie_id = _add_content(
            db,
            series_id="ser-2",
            movie_file_id="mov-2",
            episode_file_id="ep-2",
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] == "http://jf.internal:8096/web/#/details?id=ser-2"
    assert urls["episode"] == "http://jf.internal:8096/web/#/details?id=ep-2"
    assert "//web" not in urls["episode"]


def test_silo_active_uses_native_url_content_ids_and_field_names(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        # Inactive Jellyfin row has the lower id; Silo is active.
        _add_server(
            db,
            "jellyfin",
            active=False,
            base_url="http://jf.internal:8096",
            public_url="https://jf.public.test",
        )
        _add_server(
            db,
            "silo",
            active=True,
            base_url="http://silo-compat.test:8098",
            public_url=None,
            native_url="http://silo.test:8090/",
        )
        series_id, movie_id = _add_content(
            db,
            series_id=SERIES_UUID,
            movie_file_id=MOVIE_UUID,
            episode_file_id=EPISODE_UUID,
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] == f"http://silo.test:8090/item/{SERIES_CONTENT_ID}"
    assert urls["series_list"] == f"http://silo.test:8090/item/{SERIES_CONTENT_ID}"
    assert urls["movie_detail"] == f"http://silo.test:8090/item/{MOVIE_CONTENT_ID}"
    assert urls["movie_list"] == f"http://silo.test:8090/item/{MOVIE_CONTENT_ID}"
    assert urls["episode"] == f"http://silo.test:8090/item/{EPISODE_CONTENT_ID}"
    assert urls["season_episode_key"] is True
    for value in urls.values():
        if isinstance(value, str):
            assert "8098" not in value
            assert "jf." not in value


def test_nothing_saved_and_disabled_give_no_links(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        series_id, movie_id = _add_content(
            db,
            series_id="ser-3",
            movie_file_id="mov-3",
            episode_file_id="ep-3",
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] is None
    assert urls["series_list"] is None
    assert urls["movie_detail"] is None
    assert urls["movie_list"] is None
    assert urls["episode"] is None

    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096",
            enabled=False,
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] is None
    assert urls["series_list"] is None
    assert urls["movie_detail"] is None
    assert urls["movie_list"] is None
    assert urls["episode"] is None


def test_silo_bad_item_ids_give_no_links_and_never_base_url(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "silo",
            active=True,
            base_url="http://silo-compat.test:8098",
            native_url=None,
        )
        series_id, movie_id = _add_content(
            db,
            series_id=SERIES_UUID,
            movie_file_id=MOVIE_UUID,
            episode_file_id=EPISODE_UUID,
        )
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] is None
    assert urls["movie_detail"] is None
    assert urls["episode"] is None

    # Add native_url but use malformed ids.
    with client.app.state.session_factory() as db:
        db.query(MediaServer).filter_by(kind="silo").update({"native_url": "http://silo.test:8090"})
        db.query(Title).filter_by(type=TitleType.SERIES).update(
            {"jellyfin_item_id": "not-a-silo-id"}
        )
        for file in db.query(MediaFile).all():
            file.jellyfin_item_id = "not-a-silo-id"
        db.commit()

    urls = _urls(client, series_id, movie_id)
    assert urls["series_detail"] is None
    assert urls["movie_detail"] is None
    assert urls["episode"] is None
