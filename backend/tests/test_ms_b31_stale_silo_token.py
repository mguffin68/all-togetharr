"""Final check fix: never send a stale personal Silo token to a new address."""

import sqlite3
from contextlib import contextmanager
from typing import Annotated

import pytest
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
    get_silo_sessions_factory,
)
from all_togetharr.platform.auth.deps import get_current_user
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import get_session

PASSWORD = "correct horse battery"
ADMIN_KEY = "SILO-ADMIN-API-KEY-SECRET"
OLD_TOKEN = "silo-person-token-OLD"
SILO_USER_ID = "a" * 32
ITEM_ID = "02c00106e0f50d000000000000000000"
OLD_BASE = "http://old-silo.test:8098"
OLD_NATIVE = "http://old-silo.test:8090"
NEW_BASE = "http://new-silo.test:8098"
NEW_NATIVE = "http://new-silo.test:8090"

INFO = f"/api/v1/play/{ITEM_ID}/info"
STREAM = f"/api/v1/play/{ITEM_ID}/stream"
WATCHING = "/api/v1/watching"
OLD_TOKEN_MESSAGE = "Reconnect your Silo account."


def session_factory(client):
    return client.app.state.session_factory


def db_path(client):
    return client.app.state.engine.url.database


def direct_sql(client, statement, *params):
    connection = sqlite3.connect(db_path(client), timeout=0, isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(statement, params)
        connection.execute("COMMIT")
    finally:
        connection.close()


def add_server(client):
    with session_factory(client)() as db:
        db.add(
            MediaServer(
                kind="silo",
                base_url=OLD_BASE,
                native_url=OLD_NATIVE,
                api_key_encrypted=client.app.state.secret_box.encrypt(ADMIN_KEY),
                enabled=True,
                is_active=True,
                path_mappings=[],
            )
        )
        db.commit()


def add_media_file(client):
    with session_factory(client)() as db:
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="Heat (1995)",
            year=1995,
            status=TitleStatus.AVAILABLE,
        )
        db.add(title)
        db.flush()
        db.add(
            MediaFile(
                title_id=title.id,
                path="/media/heat.mkv",
                size=1000,
                jellyfin_item_id=ITEM_ID,
            )
        )
        db.commit()


def add_person(client):
    with session_factory(client)() as db:
        user = create_user(
            db,
            "Person",
            Role.VIEWER,
            password=PASSWORD,
            silo_user_id=SILO_USER_ID,
        )
        user.silo_token_encrypted = client.app.state.secret_box.encrypt(OLD_TOKEN)
        db.commit()
        return user.id


def login(client):
    response = client.post(
        "/api/v1/auth/login", json={"name": "Person", "password": PASSWORD}
    )
    assert response.status_code == 200


class FakeSiloClient:
    def __init__(self, factory, config, token):
        self.factory = factory
        self.config = config
        self.token = token

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def playback_info(self, user_id, item_id):
        self.factory.calls.append(
            ("playback_info", self.config.base_url, self.token, user_id, item_id)
        )
        return {
            "PlaySessionId": "sess-1",
            "MediaSources": [
                {
                    "Id": "src-1",
                    "Container": "mp4",
                    "SupportsDirectPlay": True,
                    "RunTimeTicks": 6000 * 10_000_000,
                    "MediaStreams": [],
                }
            ],
            "UserData": {"PlaybackPositionTicks": 0},
        }

    def report_playback(self, *args, **kwargs):
        self.factory.calls.append(("report_playback", self.config.base_url, self.token))

    @contextmanager
    def stream(self, item_id, media_source_id, range_header):
        self.factory.calls.append(("stream", self.config.base_url, self.token))

        class Upstream:
            status_code = 206
            headers = {
                "Content-Type": "video/mp4",
                "Content-Length": "5",
                "Content-Range": "bytes 0-4/5",
                "Accept-Ranges": "bytes",
            }

            def iter_bytes(self):
                yield b"hello"

        yield Upstream()

    def resume_items(self, user_id, limit=8):
        self.factory.calls.append(
            ("resume_items", self.config.base_url, self.token, user_id)
        )
        return []

    def next_up_items(self, user_id, limit=16):
        return []

    def recent_played_series_dates(self, user_id, limit=24):
        return {}


class FakeSiloFactory:
    def __init__(self):
        self.calls = []

    def __call__(self, config, token):
        self.calls.append((config.base_url, token))
        return FakeSiloClient(self, config, token)


class FakeJellyfinFactory:
    def __init__(self):
        self.calls = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        raise AssertionError("Jellyfin factory must not be called for Silo")


class FakeNativeClient:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def active_sessions(self):
        return []


class FakeNativeFactory:
    def __init__(self):
        self.calls = []

    def __call__(self, native_url, key):
        self.calls.append((native_url, key))
        return FakeNativeClient()


def install_silo_fakes(client):
    silo = FakeSiloFactory()
    jellyfin = FakeJellyfinFactory()
    native = FakeNativeFactory()
    client.app.dependency_overrides[get_silo_client_factory] = lambda: silo
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: jellyfin
    client.app.dependency_overrides[get_silo_sessions_factory] = lambda: native
    return silo, jellyfin, native


def change_address_and_clear_tokens(client):
    direct_sql(
        client,
        "UPDATE media_servers SET base_url = ?, native_url = ? WHERE kind = 'silo'",
        NEW_BASE,
        NEW_NATIVE,
    )
    direct_sql(client, "UPDATE users SET silo_token_encrypted = NULL")


def load_user_then_change(client):
    original = get_current_user

    def dependency(
        request: Request,
        db: Annotated[Session, Depends(get_session)],
    ) -> User:
        user = original(request, db)
        # The admin changes the Silo address and clears saved tokens after
        # the signed-in user for this request has been loaded.
        change_address_and_clear_tokens(client)
        return user

    client.app.dependency_overrides[get_current_user] = dependency


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", INFO, None),
        ("GET", STREAM, None),
        ("POST", f"/api/v1/play/{ITEM_ID}/start", {"position_seconds": 10}),
        ("POST", f"/api/v1/play/{ITEM_ID}/progress", {"position_seconds": 10}),
        ("POST", f"/api/v1/play/{ITEM_ID}/stop", {"position_seconds": 10}),
    ],
)
def test_address_change_clears_old_token_before_play_requests(
    client, method, path, body
):
    add_server(client)
    add_media_file(client)
    add_person(client)
    login(client)
    silo, jellyfin, _native = install_silo_fakes(client)
    load_user_then_change(client)

    response = client.request(method, path, json=body)

    assert response.status_code == 409
    assert response.json() == {"detail": OLD_TOKEN_MESSAGE}
    assert silo.calls == []
    assert jellyfin.calls == []


def test_address_change_clears_old_token_before_watching_resume(client):
    add_server(client)
    add_person(client)
    login(client)
    silo, jellyfin, native = install_silo_fakes(client)
    load_user_then_change(client)

    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["linked"] is True
    assert body["reconnect"] is True
    assert body["resume"] == []
    assert silo.calls == []
    assert jellyfin.calls == []
    # Live sessions use the server's admin key only, at the new address.
    assert native.calls == [(NEW_NATIVE, ADMIN_KEY)]
    assert OLD_TOKEN not in response.text


def test_tokens_are_actually_cleared_by_the_change(client):
    # Sanity check for the test helper: the stored old token is gone.
    add_server(client)
    user_id = add_person(client)
    change_address_and_clear_tokens(client)
    with session_factory(client)() as db:
        assert db.scalar(select(User.silo_token_encrypted).where(User.id == user_id)) is None
