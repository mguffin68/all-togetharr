"""Backend review fixes: delete lock/clearing, admin sign-in rule, sync/token safety."""

import sqlite3
import threading
import time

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
from all_togetharr.media_server import jobs as jobs_mod
from all_togetharr.media_server import routes as routes_mod
from all_togetharr.media_server import sync as sync_mod
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.auth.models import AuthSession, AuthSource, Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth, get_silo_auth
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job

MEDIA_URL = "/api/v1/media-server"
PASSWORD = "correct horse battery"
JF_KEY = "jellyfin-key-secret"
SILO_KEY = "sa_silo_key_secret"
SILO_URL = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
JF_URL = "http://jellyfin.test:8096"


def login_admin(client, name="user-admin"):
    with client.app.state.session_factory() as db:
        create_user(db, name, Role.ADMIN, password=PASSWORD)
        db.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200
    return name


def put_server(client, kind=None, **fields):
    params = {"kind": kind} if kind is not None else None
    return client.put(MEDIA_URL, params=params, json=fields)


def silo_fields(**overrides):
    fields = {
        "base_url": SILO_URL,
        "native_url": SILO_NATIVE,
        "api_key": SILO_KEY,
    }
    fields.update(overrides)
    return fields


def _seed_catalog(client):
    with client.app.state.session_factory() as db:
        movie = Title(
            type=TitleType.MOVIE,
            tmdb_id=101,
            name="Film",
            status=TitleStatus.AVAILABLE,
            jellyfin_item_id="silo-movie",
            watched_by=["Alice"],
        )
        series = Title(
            type=TitleType.SERIES,
            tmdb_id=202,
            name="Show",
            status=TitleStatus.AVAILABLE,
            jellyfin_item_id="silo-series",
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
            jellyfin_item_id="silo-movie",
        )
        episode_file = MediaFile(
            title_id=series.id,
            path="/tv/show-s01e01.mkv",
            size=100,
            jellyfin_item_id="silo-episode",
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
        return movie.id, series.id, movie_file.id, episode.id, episode_file.id


def _catalog_state(client, ids):
    movie_id, series_id, movie_file_id, episode_id, episode_file_id = ids
    with client.app.state.session_factory() as db:
        return {
            "movie_item": db.get(Title, movie_id).jellyfin_item_id,
            "movie_watched": db.get(Title, movie_id).watched_by,
            "series_item": db.get(Title, series_id).jellyfin_item_id,
            "series_watched": db.get(Title, series_id).watched_by,
            "movie_file_item": db.get(MediaFile, movie_file_id).jellyfin_item_id,
            "episode_watched": db.get(Episode, episode_id).watched_by,
            "episode_file_item": db.get(MediaFile, episode_file_id).jellyfin_item_id,
        }


def test_delete_active_clears_item_data_and_inactive_delete_does_not(client):
    login_admin(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    assert put_server(client, "silo", **silo_fields()).status_code == 200
    ids = _seed_catalog(client)
    before = _catalog_state(client, ids)

    # The inactive Silo is deleted without touching ids or watched marks.
    assert client.delete(MEDIA_URL, params={"kind": "silo"}).status_code == 204
    assert _catalog_state(client, ids) == before

    # The active Jellyfin keeps its own saved row until deletion clears everything.
    assert client.delete(MEDIA_URL, params={"kind": "jellyfin"}).status_code == 204
    assert _catalog_state(client, ids) == {
        "movie_item": None,
        "movie_watched": [],
        "series_item": None,
        "series_watched": [],
        "movie_file_item": None,
        "episode_watched": [],
        "episode_file_item": None,
    }


def test_put_waits_for_write_lock_before_deciding_is_active(client):
    login_admin(client)
    assert put_server(client, "jellyfin", base_url=JF_URL, api_key=JF_KEY).status_code == 200
    db_path = client.app.state.engine.url.database
    result = {}

    def save_silo():
        response = put_server(client, "silo", **silo_fields())
        result["status"] = response.status_code
        result["is_active"] = response.json().get("is_active")

    import sqlite3

    # While the second save waits for the lock, remove the only server so the
    # new Silo becomes the first server and therefore active.
    connection = sqlite3.connect(db_path, timeout=5, isolation_level=None)
    connection.execute("BEGIN IMMEDIATE")
    worker = threading.Thread(target=save_silo)
    try:
        worker.start()
        # Give the request time to reach the lock (and prove it cannot race
        # the read of saved servers while this long transaction is open).
        time.sleep(0.2)
        connection.execute("DELETE FROM media_servers")
        connection.execute("COMMIT")
    finally:
        connection.close()
    worker.join(timeout=10)

    assert result == {"status": 200, "is_active": True}
    with client.app.state.session_factory() as db:
        rows = db.scalars(select(MediaServer)).all()
        assert [(row.kind, row.is_active) for row in rows] == [("silo", True)]


def _add_server(client, kind, *, active=True, enabled=True, secret_box=None):
    with client.app.state.session_factory() as db:
        server = MediaServer(
            kind=kind,
            base_url=JF_URL if kind == "jellyfin" else SILO_URL,
            native_url=None if kind == "jellyfin" else SILO_NATIVE,
            api_key_encrypted=(
                secret_box.encrypt("server-key") if secret_box else "encrypted-key"
            ),
            enabled=enabled,
            path_mappings=[],
            is_active=active,
        )
        db.add(server)
        db.commit()
        return server.id


def _add_admin(
    client,
    name,
    *,
    password_hash=None,
    auth_source=AuthSource.OIDC,
    silo_user_id=None,
    jellyfin_user_id=None,
):
    with client.app.state.session_factory() as db:
        user = User(
            name=name,
            name_key=name.strip().casefold(),
            role=Role.ADMIN,
            auth_source=auth_source,
            password_hash=password_hash,
            silo_user_id=silo_user_id,
            jellyfin_user_id=jellyfin_user_id,
        )
        db.add(user)
        db.commit()
        return user.id


def _user_role_and_name(client, user_id):
    with client.app.state.session_factory() as db:
        user = db.get(User, user_id)
        if user is None:
            return None
        return user.role, user.name


@pytest.mark.parametrize(
    "active_kind,enabled",
    [("jellyfin", True), ("silo", False)],
)
def test_last_sign_in_capable_admin_cannot_be_demoted_or_deleted(
    client, active_kind, enabled
):
    login_admin(client, "Mike")
    _add_server(client, active_kind, active=True, enabled=enabled)
    # The other admin has only a Silo link: it works only when Silo is the
    # active enabled server, so neither case here lets them sign in.
    other_id = _add_admin(
        client, "Silo Admin", silo_user_id="silo-admin-id"
    )
    with client.app.state.session_factory() as db:
        mike_id = db.scalar(select(User.id).where(User.name == "Mike"))

    patch = client.patch(
        f"/api/v1/users/{mike_id}", json={"role": "viewer"}
    )
    assert patch.status_code == 409
    assert patch.json()["detail"] == "At least one admin must be able to sign in."
    assert _user_role_and_name(client, mike_id)[0] is Role.ADMIN

    delete = client.delete(f"/api/v1/users/{mike_id}")
    assert delete.status_code == 409
    assert delete.json()["detail"] == "At least one admin must be able to sign in."
    assert _user_role_and_name(client, mike_id) is not None
    assert _user_role_and_name(client, other_id)[0] is Role.ADMIN


@pytest.mark.parametrize("reason", ["password", "active-link"])
def test_demote_admin_allowed_when_other_admin_can_sign_in(client, reason):
    login_admin(client, "Mike")
    if reason == "active-link":
        _add_server(client, "silo", active=True, enabled=True)
        _add_admin(client, "Silo Admin", silo_user_id="silo-admin-id")
    else:
        _add_admin(client, "Password Admin", password_hash="hash-other")
    with client.app.state.session_factory() as db:
        mike_id = db.scalar(select(User.id).where(User.name == "Mike"))

    response = client.patch(
        f"/api/v1/users/{mike_id}", json={"role": "viewer"}
    )
    assert response.status_code == 200
    assert response.json()["role"] == "viewer"


@pytest.mark.parametrize(
    "kind,auth_dependency",
    [("silo", get_silo_auth), ("jellyfin", get_jellyfin_auth)],
)
@pytest.mark.parametrize("bad_name", ["x" * 105, "   "])
def test_sign_in_rejects_unusable_server_name_with_502(
    client, kind, auth_dependency, bad_name
):
    _add_server(client, kind, active=True, enabled=True)

    def fake_auth(base_url, username, password):
        return "server-user-id", bad_name, "access-token"

    client.app.dependency_overrides[auth_dependency] = lambda: fake_auth
    try:
        response = client.post(
            f"/api/v1/auth/{kind}",
            json={"username": "someone", "password": "secret-password"},
        )
    finally:
        client.app.dependency_overrides.pop(auth_dependency, None)

    assert response.status_code == 502
    assert response.json()["detail"] == "The server returned a name that cannot be used."
    assert bad_name not in response.text
    with client.app.state.session_factory() as db:
        assert db.query(User).count() == 0
        assert db.query(AuthSession).count() == 0


def test_silo_sync_ignores_injected_jellyfin_factory(client, monkeypatch):
    secret_box = client.app.state.secret_box
    with client.app.state.session_factory() as db:
        db.add(
            MediaServer(
                kind="silo",
                base_url=SILO_URL,
                native_url=SILO_NATIVE,
                api_key_encrypted=secret_box.encrypt(SILO_KEY),
                enabled=True,
                path_mappings=[],
                is_active=True,
            )
        )
        db.commit()

    class FakeAdminSiloClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def list_movies(self):
            return []

        def list_series(self):
            return []

        def list_episodes(self):
            return []

    seen = []

    def fake_build(server, api_key, *, transport=None):
        seen.append((server.kind, api_key, transport))
        return FakeAdminSiloClient()

    def fail_jellyfin_factory(url, key):
        raise AssertionError("jellyfin_factory used for a Silo sync")

    monkeypatch.setattr(sync_mod, "build_client", fake_build)
    with client.app.state.session_factory() as db:
        result = sync_mod.sync_media_server(
            db,
            secret_box=secret_box,
            jellyfin_factory=fail_jellyfin_factory,
        )
    assert result == {"matched": 0, "unmatched": 0, "users": 0, "episodes": 0}
    assert seen == [("silo", SILO_KEY, None)]


def _delete_server_row(client, kind):
    db_path = client.app.state.engine.url.database
    connection = sqlite3.connect(db_path, timeout=5, isolation_level=None)
    try:
        connection.execute("DELETE FROM media_servers WHERE kind = ?", (kind,))
    finally:
        connection.close()


class _DeletingClient:
    def __init__(self, client, kind, error=None):
        self.client = client
        self.kind = kind
        self.error = error

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def _after_network(self):
        _delete_server_row(self.client, self.kind)
        if self.error is not None:
            raise self.error

    def system_info(self):
        self._after_network()
        return "12.1.0"

    def refresh_path(self, path):
        self._after_network()

    def list_movies(self):
        self._after_network()
        return []

    def list_series(self):
        return []

    def list_episodes(self):
        return []

    def list_users(self):
        return []

    def played_item_ids(self, user_id):
        return set()


@pytest.mark.parametrize(
    "kind,fail",
    [
        ("silo", False),
        ("silo", True),
        ("jellyfin", False),
        ("jellyfin", True),
    ],
)
def test_sync_returns_skipped_when_server_deleted_mid_request(
    client, monkeypatch, kind, fail
):
    secret_box = client.app.state.secret_box
    _add_server(client, kind, secret_box=secret_box)
    error = JellyfinError("unreachable") if fail else None
    monkeypatch.setattr(
        sync_mod,
        "build_client",
        lambda server, key, *, transport=None: _DeletingClient(
            client, kind, error
        ),
    )
    with client.app.state.session_factory() as db:
        result = sync_mod.sync_media_server(db, secret_box=secret_box)
    assert result == {"skipped": True}
    with client.app.state.session_factory() as db:
        assert db.scalar(select(MediaServer)) is None


@pytest.mark.parametrize("fail", [False, True])
def test_test_endpoint_returns_normal_answer_when_server_deleted_mid_request(
    client, monkeypatch, fail
):
    login_admin(client)
    _add_server(client, "jellyfin", secret_box=client.app.state.secret_box)
    error = JellyfinError("unreachable") if fail else None
    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: _DeletingClient(client, "jellyfin", error),
    )
    response = client.post(f"{MEDIA_URL}/test")
    assert response.status_code == 200
    if fail:
        assert response.json() == {
            "ok": False,
            "version": None,
            "error_kind": "unreachable",
        }
    else:
        assert response.json() == {
            "ok": True,
            "version": "12.1.0",
            "error_kind": None,
        }
    with client.app.state.session_factory() as db:
        assert db.scalar(select(MediaServer)) is None


@pytest.mark.parametrize("fail", [False, True])
def test_activate_returns_not_configured_when_server_deleted_mid_request(
    client, monkeypatch, fail
):
    login_admin(client)
    secret_box = client.app.state.secret_box
    _add_server(client, "jellyfin", active=True, secret_box=secret_box)
    _add_server(client, "silo", active=False, secret_box=secret_box)
    error = JellyfinError("unreachable") if fail else None
    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: _DeletingClient(client, "silo", error),
    )
    response = client.post(
        f"{MEDIA_URL}/silo/activate", json={"confirmed_account_ids": []}
    )
    assert response.status_code == 404
    assert response.json()["detail"] == "Media server not configured"
    with client.app.state.session_factory() as db:
        kinds = [row.kind for row in db.scalars(select(MediaServer)).all()]
        assert kinds == ["jellyfin"]


@pytest.mark.parametrize("fail", [False, True])
def test_refresh_job_skips_health_when_server_deleted_mid_request(
    client, monkeypatch, fail
):
    secret_box = client.app.state.secret_box
    _add_server(client, "silo", secret_box=secret_box)
    error = JellyfinError("unreachable") if fail else None
    monkeypatch.setattr(
        jobs_mod,
        "build_client",
        lambda server, key: _DeletingClient(client, "silo", error),
    )
    with client.app.state.session_factory() as db:
        if fail:
            with pytest.raises(JellyfinError, match="unreachable"):
                jobs_mod.refresh_media_server(
                    db, {"path": "/media/film.mkv"}, secret_box=secret_box
                )
        else:
            jobs_mod.refresh_media_server(
                db, {"path": "/media/film.mkv"}, secret_box=secret_box
            )
        assert db.scalar(select(MediaServer)) is None
        assert db.query(Job).count() == 0


class _RowSwappingClient:
    """Delete the Silo row and save a Jellyfin row with the same id."""

    def __init__(self, client, server_id):
        self.client = client
        self.server_id = server_id

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def system_info(self):
        with self.client.app.state.session_factory() as db:
            db.execute(
                select(MediaServer).where(MediaServer.id == self.server_id)
            )
            db.delete(db.get(MediaServer, self.server_id))
            db.add(
                MediaServer(
                    id=self.server_id,
                    kind="jellyfin",
                    base_url=JF_URL,
                    api_key_encrypted="encrypted-key",
                    enabled=True,
                    path_mappings=[],
                    is_active=False,
                )
            )
            db.commit()
        raise JellyfinError("unreachable")


def test_failure_not_recorded_on_replacement_server_with_same_id(
    client, monkeypatch
):
    login_admin(client)
    server_id = _add_server(
        client, "silo", secret_box=client.app.state.secret_box
    )
    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: _RowSwappingClient(client, server_id),
    )
    response = client.post(f"{MEDIA_URL}/test")
    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "version": None,
        "error_kind": "unreachable",
    }
    with client.app.state.session_factory() as db:
        replacement = db.get(MediaServer, server_id)
        assert replacement is not None
        assert replacement.kind == "jellyfin"
        assert replacement.consecutive_failures == 0
        assert replacement.last_error_kind is None


class _BumpingClient:
    """Raise the stored failure count in another session, then fail."""

    def __init__(self, client, server_id):
        self.client = client
        self.server_id = server_id

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def system_info(self):
        with self.client.app.state.session_factory() as db:
            row = db.get(MediaServer, self.server_id)
            row.consecutive_failures = 3
            db.commit()
        raise JellyfinError("unreachable")


def test_failure_builds_on_count_raised_by_another_session(client, monkeypatch):
    login_admin(client)
    server_id = _add_server(
        client, "jellyfin", secret_box=client.app.state.secret_box
    )
    monkeypatch.setattr(
        routes_mod,
        "build_client",
        lambda server, key: _BumpingClient(client, server_id),
    )
    response = client.post(f"{MEDIA_URL}/test")
    assert response.status_code == 200
    assert response.json() == {
        "ok": False,
        "version": None,
        "error_kind": "unreachable",
    }
    with client.app.state.session_factory() as db:
        row = db.get(MediaServer, server_id)
        assert row.consecutive_failures == 4
        assert row.last_error_kind == "unreachable"
