"""Final check fix: refusing to leave no admin with a password to sign in."""

import pytest
from sqlalchemy import select

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.users import create_user

MEDIA_URL = "/api/v1/media-server"
PASSWORD = "correct horse battery"
JF_KEY = "jellyfin-key-secret"
SILO_KEY = "sa_silo_key_secret"
SILO_URL = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
JF_URL = "http://jellyfin.test:8096"
NEW_SILO_URL = "http://new-silo.test:8098"
NEW_JF_URL = "http://new-jf.test:8096"
MESSAGE = "No admin would be able to sign in. Add an admin with a password first."


def session_factory(client):
    return client.app.state.session_factory


def login_admin(client, *, with_password=True, linked_kind=None):
    with session_factory(client)() as db:
        admin = create_user(db, "user-admin", Role.ADMIN, password=PASSWORD)
        db.commit()
        admin_id = admin.id
    resp = client.post(
        "/api/v1/auth/login", json={"name": "user-admin", "password": PASSWORD}
    )
    assert resp.status_code == 200
    if not with_password:
        with session_factory(client)() as db:
            admin = db.get(User, admin_id)
            admin.password_hash = None
            admin.auth_source = AuthSource.OIDC
            if linked_kind == "silo":
                admin.silo_user_id = "admin-silo-id"
            elif linked_kind == "jellyfin":
                admin.jellyfin_user_id = "admin-jellyfin-id"
            db.commit()


def add_server(client, kind, *, active=True, enabled=True):
    with session_factory(client)() as db:
        server = MediaServer(
            kind=kind,
            base_url=JF_URL if kind == "jellyfin" else SILO_URL,
            native_url=None if kind == "jellyfin" else SILO_NATIVE,
            api_key_encrypted=client.app.state.secret_box.encrypt(
                JF_KEY if kind == "jellyfin" else SILO_KEY
            ),
            enabled=enabled,
            is_active=active,
            path_mappings=[],
        )
        db.add(server)
        db.commit()
        return server.id


def add_linked_user(client):
    with session_factory(client)() as db:
        box = client.app.state.secret_box
        user = User(
            name="Linked Person",
            name_key="linked person",
            role=Role.REQUESTER,
            auth_source=AuthSource.OIDC,
            password_hash=None,
            silo_user_id="person-silo-id",
            silo_token_encrypted=box.encrypt("person-silo-token"),
            jellyfin_user_id="person-jellyfin-id",
            jellyfin_token_encrypted=box.encrypt("person-jellyfin-token"),
        )
        db.add(user)
        db.commit()
        return user.id


def add_requester_with_password(client):
    with session_factory(client)() as db:
        user = create_user(db, "Requester Password", Role.REQUESTER, password=PASSWORD)
        db.commit()
        return user.id


def seed_catalog(client):
    with session_factory(client)() as db:
        movie = Title(
            type=TitleType.MOVIE,
            tmdb_id=301,
            name="Film",
            status=TitleStatus.AVAILABLE,
            jellyfin_item_id="linked-movie-id",
            watched_by=["Alice"],
        )
        series = Title(
            type=TitleType.SERIES,
            tmdb_id=302,
            name="Show",
            status=TitleStatus.AVAILABLE,
            jellyfin_item_id="linked-series-id",
            watched_by=["Alice"],
        )
        db.add_all([movie, series])
        db.flush()
        db.add(Season(title_id=series.id, season_number=1))
        db.flush()
        movie_file = MediaFile(
            title_id=movie.id,
            path="/movies/film.mkv",
            size=100,
            jellyfin_item_id="linked-file-id",
        )
        episode_file = MediaFile(
            title_id=series.id,
            path="/tv/show-s01e01.mkv",
            size=100,
            jellyfin_item_id="linked-episode-file-id",
        )
        db.add_all([movie_file, episode_file])
        db.flush()
        episode = Episode(
            title_id=series.id,
            season_number=1,
            episode_number=1,
            name="Pilot",
            file_id=episode_file.id,
            watched_by=["Alice"],
        )
        db.add(episode)
        db.commit()
        return (
            movie.id,
            series.id,
            movie_file.id,
            episode.id,
            episode_file.id,
        )


def catalog_state(client, ids):
    movie_id, series_id, movie_file_id, episode_id, episode_file_id = ids
    with session_factory(client)() as db:
        return {
            "movie_item": db.get(Title, movie_id).jellyfin_item_id,
            "movie_watched": list(db.get(Title, movie_id).watched_by),
            "series_item": db.get(Title, series_id).jellyfin_item_id,
            "series_watched": list(db.get(Title, series_id).watched_by),
            "movie_file_item": db.get(MediaFile, movie_file_id).jellyfin_item_id,
            "episode_watched": list(db.get(Episode, episode_id).watched_by),
            "episode_file_item": db.get(MediaFile, episode_file_id).jellyfin_item_id,
        }


def server_state(client, kind):
    with session_factory(client)() as db:
        row = db.scalar(select(MediaServer).where(MediaServer.kind == kind))
        if row is None:
            return None
        return {
            "kind": row.kind,
            "base_url": row.base_url,
            "native_url": row.native_url,
            "api_key_encrypted": row.api_key_encrypted,
            "enabled": row.enabled,
            "is_active": row.is_active,
            "path_mappings": row.path_mappings,
        }


def user_state(client, user_id):
    with session_factory(client)() as db:
        user = db.get(User, user_id)
        return {
            "silo_user_id": user.silo_user_id,
            "silo_token_encrypted": user.silo_token_encrypted,
            "jellyfin_user_id": user.jellyfin_user_id,
            "jellyfin_token_encrypted": user.jellyfin_token_encrypted,
        }


def disable_request(client, kind):
    if kind == "silo":
        body = {
            "base_url": NEW_SILO_URL,
            "native_url": SILO_NATIVE,
            "api_key": "new-silo-key",
            "enabled": False,
        }
    else:
        body = {
            "base_url": NEW_JF_URL,
            "api_key": "new-jellyfin-key",
            "enabled": False,
        }
    return client.put(MEDIA_URL, params={"kind": kind}, json=body)


def same_server_disable_request(client, kind):
    if kind == "silo":
        body = {"base_url": SILO_URL, "native_url": SILO_NATIVE, "enabled": False}
    else:
        body = {"base_url": JF_URL, "enabled": False}
    return client.put(MEDIA_URL, params={"kind": kind}, json=body)


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize("action", ["remove", "disable"])
def test_refusal_changes_nothing(client, kind, action):
    login_admin(client, with_password=False, linked_kind=kind)
    add_server(client, kind, active=True, enabled=True)
    catalog_ids = seed_catalog(client)
    linked_user_id = add_linked_user(client)
    add_requester_with_password(client)

    before_server = server_state(client, kind)
    before_catalog = catalog_state(client, catalog_ids)
    before_user = user_state(client, linked_user_id)

    if action == "remove":
        response = client.delete(MEDIA_URL, params={"kind": kind})
    else:
        response = disable_request(client, kind)

    assert response.status_code == 409
    assert response.json()["detail"] == MESSAGE
    assert server_state(client, kind) == before_server
    assert catalog_state(client, catalog_ids) == before_catalog
    assert user_state(client, linked_user_id) == before_user


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize("action", ["remove", "disable"])
def test_allowed_when_an_admin_has_a_password(client, kind, action):
    login_admin(client, with_password=True)
    add_server(client, kind, active=True, enabled=True)

    if action == "remove":
        response = client.delete(MEDIA_URL, params={"kind": kind})
        assert response.status_code == 204
        assert server_state(client, kind) is None
    else:
        response = disable_request(client, kind)
        assert response.status_code == 200
        assert response.json()["enabled"] is False
        assert server_state(client, kind)["enabled"] is False


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
@pytest.mark.parametrize("state", ["inactive", "already_disabled"])
@pytest.mark.parametrize("action", ["remove", "disable"])
def test_allowed_for_inactive_or_already_disabled_without_password_admin(
    client, kind, state, action
):
    login_admin(client, with_password=False)
    add_server(
        client,
        kind,
        active=(state == "already_disabled"),
        enabled=(state == "inactive"),
    )

    if action == "remove":
        response = client.delete(MEDIA_URL, params={"kind": kind})
        assert response.status_code == 204
        assert server_state(client, kind) is None
    else:
        response = same_server_disable_request(client, kind)
        assert response.status_code == 200
        assert response.json()["enabled"] is False
        assert server_state(client, kind)["enabled"] is False
