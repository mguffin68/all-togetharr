"""Stage 3 B23: calendar episode and movie links use the active server."""

from datetime import date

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
START = "2025-06-01"
END = "2025-06-30"
AIR_DATE = date(2025, 6, 10)
MOVIE_UUID = "02c00106-e0f5-0d00-0000-000000000000"
MOVIE_CONTENT_ID = "movie-tmdb-228064"
EPISODE_UUID = "02c30207-b3d6-3901-0200-000000000000"
EPISODE_CONTENT_ID = "episode-imdb-tt0944947-1-2"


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


def _add_content(db, *, episode_file_id, movie_file_id):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Show",
        status=TitleStatus.AVAILABLE,
        monitored=True,
        year=2020,
    )
    db.add(title)
    db.flush()
    season = Season(title_id=title.id, season_number=1)
    db.add(season)
    db.flush()
    episode_file = MediaFile(
        title_id=title.id,
        path="/tv/show/s01e01.mkv",
        size=10,
        jellyfin_item_id=episode_file_id,
    )
    db.add(episode_file)
    db.flush()
    db.add(
        Episode(
            title_id=title.id,
            season_number=1,
            episode_number=1,
            name="Pilot",
            monitored=True,
            air_date=AIR_DATE,
            file_id=episode_file.id,
        )
    )
    movie = Title(
        type=TitleType.MOVIE,
        tmdb_id=228064,
        name="Movie",
        status=TitleStatus.AVAILABLE,
        monitored=True,
        year=2020,
        in_cinemas_at=AIR_DATE,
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


def _calendar_urls(client):
    resp = client.get(f"/api/v1/calendar?start={START}&end={END}")
    assert resp.status_code == 200
    items = resp.json()["items"]
    by_type = {item["type"]: item for item in items}
    return by_type["episode"]["jellyfin_url"], by_type["movie"]["jellyfin_url"]


def test_jellyfin_links_keep_shape_and_trailing_slash_episode_is_clean(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096/",
            public_url=None,
        )
        _add_content(db, episode_file_id="ep-1", movie_file_id="mov-1")
        db.commit()

    episode_url, movie_url = _calendar_urls(client)
    assert episode_url == "http://jf.internal:8096/web/#/details?id=ep-1"
    assert "//web" not in episode_url
    assert movie_url == "http://jf.internal:8096/web/#/details?id=mov-1"


def test_jellyfin_public_url_used_for_calendar_links(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096",
            public_url="https://jf.public.test/",
        )
        _add_content(db, episode_file_id="ep-2", movie_file_id="mov-2")
        db.commit()

    episode_url, movie_url = _calendar_urls(client)
    assert episode_url == "https://jf.public.test/web/#/details?id=ep-2"
    assert movie_url == "https://jf.public.test/web/#/details?id=mov-2"


def test_silo_active_uses_native_url_and_content_ids(logged_in):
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
        _add_content(db, episode_file_id=EPISODE_UUID, movie_file_id=MOVIE_UUID)
        db.commit()

    episode_url, movie_url = _calendar_urls(client)
    assert episode_url == f"http://silo.test:8090/item/{EPISODE_CONTENT_ID}"
    assert movie_url == f"http://silo.test:8090/item/{MOVIE_CONTENT_ID}"
    assert "8098" not in episode_url
    assert "8098" not in movie_url


def test_nothing_saved_and_disabled_give_no_calendar_links(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_content(db, episode_file_id="ep-3", movie_file_id="mov-3")
        db.commit()

    assert _calendar_urls(client) == (None, None)

    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "jellyfin",
            active=True,
            base_url="http://jf.internal:8096",
            enabled=False,
        )
        db.commit()

    assert _calendar_urls(client) == (None, None)


def test_silo_bad_ids_and_missing_native_url_give_no_calendar_links(logged_in):
    client = logged_in
    with client.app.state.session_factory() as db:
        _add_server(
            db,
            "silo",
            active=True,
            base_url="http://silo-compat.test:8098",
            native_url=None,
        )
        _add_content(db, episode_file_id=EPISODE_UUID, movie_file_id=MOVIE_UUID)
        db.commit()

    assert _calendar_urls(client) == (None, None)

    with client.app.state.session_factory() as db:
        db.query(MediaServer).filter_by(kind="silo").update({"native_url": "http://silo.test:8090"})
        for file in db.query(MediaFile).all():
            file.jellyfin_item_id = "not-a-silo-id"
        db.commit()

    assert _calendar_urls(client) == (None, None)
