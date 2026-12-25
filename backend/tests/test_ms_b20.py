"""Stage 3 B20/B21: in-app playback for the active media server."""

import logging
from contextlib import contextmanager

import httpx
import pytest
from sqlalchemy import select

from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
)
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
ADMIN_KEY = "SILO-ADMIN-API-KEY-SECRET"
SILO_TOKEN = "silo-person-token-AAA"
SILO_TOKEN_B = "silo-person-token-BBB"
JF_TOKEN = "jellyfin-person-token-CCC"

SILO_COMPAT = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
SILO_PUBLIC = "https://silo.example.test"
JF_URL = "http://jf.test:8096"

# A real Silo item id (plain 32-hex form) whose content id unpacks cleanly.
ITEM_ID = "02c00106e0f50d000000000000000000"
OTHER_ITEM_ID = "f" * 32
SILO_MEDIA_SOURCE_ID = "0" * 30 + "55"
DASHED_ITEM_ID = to_dashed(ITEM_ID)

SILO_USER_ID = "a" * 32
SILO_USER_B = "b" * 32
SAME_ID = "c" * 32
JF_USER_ID = "1" * 32

EVENT_ROUTES = ("start", "progress", "stop")
POSITION_TICKS = 54_000_000_000  # 5400 s
RUNTIME_TICKS = 102_000_000_000  # 10200 s

INFO = f"/api/v1/play/{ITEM_ID}/info"
STREAM = f"/api/v1/play/{ITEM_ID}/stream"


def session_factory(client):
    return client.app.state.session_factory


def add_server(
    client,
    *,
    kind="silo",
    base_url=SILO_COMPAT,
    native_url=SILO_NATIVE,
    public_url=None,
    active=True,
    enabled=True,
    api_key=ADMIN_KEY,
):
    with session_factory(client)() as session:
        if active:
            rows = list(session.scalars(select(MediaServer)))
            for row in rows:
                row.is_active = False
            session.flush()
        session.add(
            MediaServer(
                kind=kind,
                base_url=base_url,
                api_key_encrypted=client.app.state.secret_box.encrypt(api_key),
                enabled=enabled,
                is_active=active,
                public_url=public_url,
                native_url=native_url,
                path_mappings=[],
            )
        )
        session.commit()


def add_user(
    client,
    name,
    *,
    role=Role.VIEWER,
    silo_user_id=None,
    jellyfin_user_id=None,
    silo_token=None,
    jellyfin_token=None,
):
    with session_factory(client)() as session:
        user = create_user(
            session,
            name,
            role,
            password=PASSWORD,
            silo_user_id=silo_user_id,
            jellyfin_user_id=jellyfin_user_id,
        )
        if silo_token is not None:
            user.silo_token_encrypted = client.app.state.secret_box.encrypt(silo_token)
        if jellyfin_token is not None:
            user.jellyfin_token_encrypted = client.app.state.secret_box.encrypt(jellyfin_token)
        session.commit()
        return user.id


def set_encrypted_token(client, name, column, value):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        setattr(user, column, value)
        session.commit()


def login(client, name):
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def add_media_file(client, item_id=ITEM_ID, path="/media/heat.mkv"):
    with session_factory(client)() as session:
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="Heat (1995)",
            year=1995,
            status=TitleStatus.AVAILABLE,
        )
        session.add(title)
        session.flush()
        session.add(
            MediaFile(
                title_id=title.id,
                path=path,
                size=1000,
                jellyfin_item_id=item_id,
            )
        )
        session.commit()


def info_payload(
    *,
    position_ticks=POSITION_TICKS,
    runtime_ticks=RUNTIME_TICKS,
    source_id="src-1",
    container="mp4",
    supports_direct_play=True,
):
    return {
        "PlaySessionId": "sess-1",
        "MediaSources": [
            {
                "Id": source_id,
                "Container": container,
                "SupportsDirectPlay": supports_direct_play,
                "RunTimeTicks": runtime_ticks,
                "MediaStreams": [
                    {"Type": "Video", "Codec": "h264", "Index": 0},
                    {"Type": "Audio", "Codec": "aac", "Index": 1},
                ],
            }
        ],
        "UserData": {"PlaybackPositionTicks": position_ticks},
    }


class FakeUpstream:
    def __init__(self, *, status_code=206, body=b"hello", headers=None):
        self.status_code = status_code
        self._body = body
        if headers is None:
            headers = {
                "Content-Type": "video/mp4",
                "Content-Length": str(len(body)),
                "Content-Range": "bytes 0-4/1000",
                "Accept-Ranges": "bytes",
            }
        self.headers = headers
        self.closed = False

    def iter_bytes(self):
        yield self._body


class FakeSiloClient:
    def __init__(self, factory, config, token):
        self.factory = factory
        self.config = config
        self.token = token

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def list_users(self):
        self.factory.list_users_calls.append(self.token)
        raise AssertionError("list_users must not be called")

    def playback_info(self, user_id, item_id):
        self.factory.info_calls.append(
            (self.config.kind, self.config.base_url, self.token, user_id, item_id)
        )
        if self.factory.info_error is not None:
            raise self.factory.info_error
        if self.token in self.factory.info_by_token:
            return self.factory.info_by_token[self.token]
        return self.factory.info_result

    def report_playback(
        self,
        event,
        item_id,
        *,
        position_ticks,
        play_session_id,
        media_source_id,
        is_paused=False,
    ):
        self.factory.report_calls.append(
            {
                "event": event,
                "item_id": item_id,
                "position_ticks": position_ticks,
                "play_session_id": play_session_id,
                "media_source_id": media_source_id,
                "is_paused": is_paused,
                "config": self.config,
                "token": self.token,
            }
        )
        if self.factory.report_errors:
            raise self.factory.report_errors.pop(0)

    @contextmanager
    def stream(self, item_id, media_source_id, range_header):
        self.factory.stream_calls.append(
            (
                self.config.kind,
                self.config.base_url,
                self.token,
                item_id,
                media_source_id,
                range_header,
            )
        )
        if self.factory.stream_error is not None:
            raise self.factory.stream_error
        upstream = self.factory.stream_response
        try:
            yield upstream
        finally:
            upstream.closed = True


class FakeSiloFactory:
    def __init__(
        self,
        *,
        info_result=None,
        info_error=None,
        info_by_token=None,
        report_errors=None,
        stream_response=None,
        stream_error=None,
    ):
        self.info_result = info_result or info_payload()
        self.info_error = info_error
        self.info_by_token = dict(info_by_token or {})
        self.report_errors = list(report_errors or [])
        self.stream_response = stream_response or FakeUpstream()
        self.stream_error = stream_error
        self.calls = []
        self.info_calls = []
        self.report_calls = []
        self.stream_calls = []
        self.list_users_calls = []

    def __call__(self, config, token):
        self.calls.append((config.kind, config.base_url, token))
        return FakeSiloClient(self, config, token)


class FakeJellyfinClient:
    def __init__(self, factory, base_url, api_key):
        self.factory = factory
        self.base_url = base_url
        self.api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def list_users(self):
        self.factory.list_users_calls.append(self.api_key)
        return self.factory.users

    def playback_info(self, user_id, item_id):
        self.factory.info_calls.append((self.base_url, self.api_key, user_id, item_id))
        if self.factory.info_error is not None:
            raise self.factory.info_error
        return self.factory.info_result

    def report_playback(
        self,
        event,
        item_id,
        *,
        position_ticks,
        play_session_id,
        media_source_id,
        is_paused=False,
    ):
        self.factory.report_calls.append(
            {
                "event": event,
                "item_id": item_id,
                "position_ticks": position_ticks,
                "play_session_id": play_session_id,
                "media_source_id": media_source_id,
                "is_paused": is_paused,
                "base_url": self.base_url,
                "api_key": self.api_key,
            }
        )
        if self.factory.report_errors:
            raise self.factory.report_errors.pop(0)

    @contextmanager
    def stream(self, item_id, media_source_id, range_header):
        self.factory.stream_calls.append(
            (
                self.base_url,
                self.api_key,
                item_id,
                media_source_id,
                range_header,
            )
        )
        if self.factory.stream_error is not None:
            raise self.factory.stream_error
        upstream = self.factory.stream_response
        try:
            yield upstream
        finally:
            upstream.closed = True


class FakeJellyfinFactory:
    def __init__(
        self,
        *,
        users=None,
        info_result=None,
        info_error=None,
        report_errors=None,
        stream_response=None,
        stream_error=None,
    ):
        self.users = list(users if users is not None else [{"id": JF_USER_ID, "name": "jf"}])
        self.info_result = info_result or info_payload()
        self.info_error = info_error
        self.report_errors = list(report_errors or [])
        self.stream_response = stream_response or FakeUpstream()
        self.stream_error = stream_error
        self.calls = []
        self.info_calls = []
        self.report_calls = []
        self.stream_calls = []
        self.list_users_calls = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        return FakeJellyfinClient(self, base_url, api_key)


def install_fakes(client, *, silo=None, jellyfin=None):
    silo = silo if silo is not None else FakeSiloFactory()
    jellyfin = jellyfin if jellyfin is not None else FakeJellyfinFactory()
    client.app.dependency_overrides[get_silo_client_factory] = lambda: silo
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: jellyfin
    return silo, jellyfin


def assert_absent(text, secrets):
    for secret in secrets:
        assert secret not in text


def play(client, route, item_id=ITEM_ID, **payload):
    return client.post(f"/api/v1/play/{item_id}/{route}", json=payload)


# ---------------------------------------------------------------------------
# Silo playback info
# ---------------------------------------------------------------------------


def test_silo_info_uses_person_token_and_id_with_saved_position(client, caplog):
    caplog.set_level(logging.DEBUG)
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(info_result=info_payload(source_id=SILO_MEDIA_SOURCE_ID)),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.post(INFO)

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "playable": True,
        "reason": None,
        "stream_url": f"/api/v1/play/{ITEM_ID}/stream?media_source_id={SILO_MEDIA_SOURCE_ID}",
        "fallback_url": f"{SILO_NATIVE}/item/movie-tmdb-228064",
        "position_seconds": 5400,
        "runtime_seconds": 10200,
        "play_session_id": "sess-1",
        "media_source_id": SILO_MEDIA_SOURCE_ID,
        "can_report": True,
    }
    assert silo.calls == [("silo", SILO_COMPAT, SILO_TOKEN)]
    assert silo.info_calls == [("silo", SILO_COMPAT, SILO_TOKEN, SILO_USER_ID, ITEM_ID)]
    assert silo.list_users_calls == []
    assert jellyfin.calls == []
    assert_absent(
        response.text + caplog.text,
        [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID],
    )


def test_silo_info_prefers_saved_public_url_in_item_url(client):
    install_fakes(client)
    add_server(client, public_url=SILO_PUBLIC + "/")
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.post(INFO)

    assert response.status_code == 200
    assert response.json()["fallback_url"] == f"{SILO_PUBLIC}/item/movie-tmdb-228064"


def test_silo_two_people_each_get_their_own_position(client):
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(
            info_by_token={
                SILO_TOKEN: info_payload(position_ticks=123 * 10_000_000),
                SILO_TOKEN_B: info_payload(position_ticks=456 * 10_000_000),
            }
        ),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Alice", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    add_user(client, "Bob", silo_user_id=SILO_USER_B, silo_token=SILO_TOKEN_B)

    login(client, "Alice")
    alice = client.post(INFO)
    assert alice.status_code == 200
    assert alice.json()["position_seconds"] == 123
    assert alice.json()["can_report"] is True
    assert silo.info_calls == [("silo", SILO_COMPAT, SILO_TOKEN, SILO_USER_ID, ITEM_ID)]
    assert_absent(alice.text, [ADMIN_KEY, SILO_TOKEN, SILO_TOKEN_B, SILO_USER_ID, SILO_USER_B])

    silo.calls.clear()
    silo.info_calls.clear()
    client.cookies.clear()
    login(client, "Bob")
    bob = client.post(INFO)
    assert bob.status_code == 200
    assert bob.json()["position_seconds"] == 456
    assert silo.info_calls == [("silo", SILO_COMPAT, SILO_TOKEN_B, SILO_USER_B, ITEM_ID)]
    assert_absent(bob.text, [ADMIN_KEY, SILO_TOKEN, SILO_TOKEN_B, SILO_USER_ID, SILO_USER_B])
    assert jellyfin.calls == []


def test_silo_info_unplayable_still_names_silo_and_can_report(client):
    install_fakes(
        client,
        silo=FakeSiloFactory(info_result=info_payload(supports_direct_play=False)),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.post(INFO)

    assert response.status_code == 200
    body = response.json()
    assert body["playable"] is False
    assert body["reason"] == "Silo can't direct-play this file."
    assert body["stream_url"] is None
    assert body["can_report"] is True


def test_silo_info_error_maps_with_silo_name(client):
    install_fakes(
        client,
        silo=FakeSiloFactory(info_error=JellyfinError("unreachable")),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.post(INFO)

    assert response.status_code == 502
    assert response.json() == {"detail": "Silo: unreachable"}
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])


def test_silo_not_linked_refused_on_every_play_route(client):
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Admin", role=Role.ADMIN)
    login(client, "Admin")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Link your Silo account to play this."}
        assert_absent(response.text, [ADMIN_KEY, SILO_USER_ID])
    assert silo.calls == []
    assert silo.list_users_calls == []
    assert jellyfin.calls == []


def test_silo_ignores_jellyfin_link_and_token_on_every_play_route(client):
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(
        client,
        "OnlyJellyfin",
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JF_TOKEN,
    )
    login(client, "OnlyJellyfin")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Link your Silo account to play this."}
        assert_absent(response.text, [ADMIN_KEY, JF_TOKEN, SAME_ID])
    assert silo.calls == []
    assert jellyfin.calls == []


def test_silo_never_uses_jellyfin_token_when_silo_token_is_missing(client):
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(
        client,
        "JellyfinTokenOnly",
        silo_user_id=SILO_USER_ID,
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JF_TOKEN,
    )
    login(client, "JellyfinTokenOnly")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Reconnect your Silo account."}
        assert_absent(response.text, [ADMIN_KEY, JF_TOKEN, SAME_ID])
    assert silo.calls == []
    assert jellyfin.calls == []


def test_silo_linked_without_token_refused_reconnect_on_every_route(client):
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID)
    login(client, "Person")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Reconnect your Silo account."}
        assert_absent(response.text, [ADMIN_KEY, SILO_USER_ID])
    assert silo.calls == []
    assert jellyfin.calls == []


def test_silo_undecryptable_token_refused_reconnect_on_every_route(client, caplog):
    caplog.set_level(logging.DEBUG)
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID)
    set_encrypted_token(client, "Person", "silo_token_encrypted", "not-a-valid-cipher-token")
    login(client, "Person")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Reconnect your Silo account."}
        assert_absent(
            response.text + caplog.text,
            [ADMIN_KEY, "not-a-valid-cipher-token", SILO_USER_ID],
        )
    assert silo.calls == []
    assert jellyfin.calls == []


def test_silo_unauthorized_answer_is_reconnect_and_never_admin_fallback(client):
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(
            info_error=JellyfinError("unauthorized"),
            report_errors=[
                JellyfinError("unauthorized"),
                JellyfinError("unauthorized"),
                JellyfinError("unauthorized"),
            ],
            stream_error=JellyfinError("unauthorized"),
        ),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 409
        assert response.json() == {"detail": "Reconnect your Silo account."}
        assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])
    assert [token for _, _, token in silo.calls] == [SILO_TOKEN] * 5
    assert ADMIN_KEY not in [token for _, _, token in silo.calls]
    assert silo.list_users_calls == []
    assert jellyfin.calls == []


# ---------------------------------------------------------------------------
# Silo reports
# ---------------------------------------------------------------------------


def test_silo_reports_use_person_token_and_send_event_data(client, caplog):
    caplog.set_level(logging.DEBUG)
    silo, jellyfin = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    payloads = [
        {
            "position_seconds": 0,
            "play_session_id": "sess-1",
            "media_source_id": SILO_MEDIA_SOURCE_ID,
            "is_paused": False,
        },
        {
            "position_seconds": 120,
            "play_session_id": "sess-2",
            "media_source_id": SILO_MEDIA_SOURCE_ID,
            "is_paused": True,
        },
        {
            "position_seconds": 240,
            "play_session_id": "sess-3",
            "media_source_id": None,
            "is_paused": False,
        },
    ]
    responses = [
        play(client, route, **payload)
        for route, payload in zip(EVENT_ROUTES, payloads, strict=True)
    ]

    for response in responses:
        assert response.status_code == 204
        assert response.content == b""
        assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])
    assert silo.calls == [
        ("silo", SILO_COMPAT, SILO_TOKEN),
        ("silo", SILO_COMPAT, SILO_TOKEN),
        ("silo", SILO_COMPAT, SILO_TOKEN),
    ]
    assert [call["event"] for call in silo.report_calls] == list(EVENT_ROUTES)
    assert [call["position_ticks"] for call in silo.report_calls] == [
        0,
        120 * 10_000_000,
        240 * 10_000_000,
    ]
    assert [call["play_session_id"] for call in silo.report_calls] == [
        "sess-1",
        "sess-2",
        "sess-3",
    ]
    assert [call["media_source_id"] for call in silo.report_calls] == [
        SILO_MEDIA_SOURCE_ID,
        SILO_MEDIA_SOURCE_ID,
        None,
    ]
    assert [call["is_paused"] for call in silo.report_calls] == [
        False,
        True,
        False,
    ]
    assert all(call["item_id"] == ITEM_ID for call in silo.report_calls)
    assert all(call["token"] == SILO_TOKEN for call in silo.report_calls)
    assert all(call["config"].base_url == SILO_COMPAT for call in silo.report_calls)
    assert silo.list_users_calls == []
    assert jellyfin.calls == []
    assert_absent(caplog.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])


@pytest.mark.parametrize("kind", ["unauthorized", "unreachable", "bad_response"])
def test_silo_report_error_mapping(client, kind):
    install_fakes(
        client,
        silo=FakeSiloFactory(report_errors=[JellyfinError(kind)]),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = play(client, "progress", position_seconds=10)

    if kind == "unauthorized":
        assert response.status_code == 409
        assert response.json() == {"detail": "Reconnect your Silo account."}
    else:
        assert response.status_code == 502
        assert response.json() == {"detail": f"Silo: {kind}"}
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])


@pytest.mark.parametrize("route", EVENT_ROUTES)
def test_silo_report_rejects_too_long_ids_and_media_source_id(client, route):
    silo, _ = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    too_long = play(
        client,
        route,
        position_seconds=10,
        play_session_id="p" * 201,
        media_source_id=SILO_MEDIA_SOURCE_ID,
    )
    assert too_long.status_code == 422
    too_long_source = play(
        client,
        route,
        position_seconds=10,
        media_source_id="m" * 201,
    )
    assert too_long_source.status_code == 422
    at_limit = play(
        client,
        route,
        position_seconds=10,
        media_source_id="m" * 200,
    )
    assert at_limit.status_code == 204
    assert silo.report_calls[-1]["media_source_id"] == "m" * 200


# ---------------------------------------------------------------------------
# Silo stream
# ---------------------------------------------------------------------------


def test_silo_stream_range_206_headers_and_person_token(client, caplog):
    caplog.set_level(logging.DEBUG)
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(stream_response=FakeUpstream(status_code=206, body=b"hello")),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.get(
        STREAM,
        params={"media_source_id": SILO_MEDIA_SOURCE_ID},
        headers={"Range": "bytes=0-4"},
    )

    assert response.status_code == 206
    assert response.content == b"hello"
    assert response.headers["content-type"].startswith("video/mp4")
    assert response.headers["content-length"] == "5"
    assert response.headers["content-range"] == "bytes 0-4/1000"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert silo.stream_calls == [
        (
            "silo",
            SILO_COMPAT,
            SILO_TOKEN,
            ITEM_ID,
            SILO_MEDIA_SOURCE_ID,
            "bytes=0-4",
        )
    ]
    assert silo.calls == [("silo", SILO_COMPAT, SILO_TOKEN)]
    assert silo.stream_response.closed is True
    assert silo.list_users_calls == []
    assert jellyfin.calls == []
    assert_absent(
        response.text + caplog.text,
        [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID],
    )


def test_silo_stream_media_source_id_existing_limits(client):
    silo, _ = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    too_long = client.get(STREAM, params={"media_source_id": "m" * 201})
    assert too_long.status_code == 422
    at_limit = client.get(STREAM, params={"media_source_id": "m" * 200})
    assert at_limit.status_code == 206
    assert silo.stream_calls[-1][4] == "m" * 200
    silo_id = client.get(STREAM, params={"media_source_id": SILO_MEDIA_SOURCE_ID})
    assert silo_id.status_code == 206
    assert silo.stream_calls[-1][4] == SILO_MEDIA_SOURCE_ID


@pytest.mark.parametrize("kind", ["unreachable", "bad_response", "not_found"])
def test_silo_stream_error_mapping_names_silo(client, kind):
    install_fakes(
        client,
        silo=FakeSiloFactory(stream_error=JellyfinError(kind)),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.get(STREAM)

    if kind == "not_found":
        assert response.status_code == 404
        assert response.json() == {"detail": "Media file not found"}
    else:
        assert response.status_code == 502
        assert response.json() == {"detail": f"Silo: {kind}"}
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])


@pytest.mark.parametrize("status_code", [301, 302, 307])
def test_silo_stream_never_follows_redirect_or_leaks_token(client, status_code):
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status_code,
            headers={"Location": "http://evil.test:9999/steal"},
        )

    def factory(config, token):
        return SiloClient(
            config.base_url,
            token,
            native_url=config.native_url,
            transport=httpx.MockTransport(handler),
        )

    client.app.dependency_overrides[get_silo_client_factory] = lambda: factory
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.get(
        STREAM,
        params={"media_source_id": SILO_MEDIA_SOURCE_ID},
        headers={"Range": "bytes=0-1023"},
    )

    assert response.status_code == 502
    assert response.json() == {"detail": "Silo: bad_response"}
    assert len(requests) == 1
    request = requests[0]
    assert request.url.host == "silo.test"
    assert request.url.port == 8098
    assert request.url.path == f"/Videos/{DASHED_ITEM_ID}/stream"
    assert SILO_TOKEN in request.headers["authorization"]
    assert ADMIN_KEY not in request.headers["authorization"]
    assert SILO_TOKEN not in request.url.path
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])


# ---------------------------------------------------------------------------
# Server messages, disabled server and Jellyfin behaviour
# ---------------------------------------------------------------------------


def test_disabled_silo_messages_name_silo_on_every_route(client):
    silo, jellyfin = install_fakes(client)
    add_server(client, enabled=False)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    responses = [client.post(INFO), client.get(STREAM)]
    responses += [play(client, route, position_seconds=10) for route in EVENT_ROUTES]
    for response in responses:
        assert response.status_code == 503
        assert response.json() == {"detail": "Silo isn't set up."}
        assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID])
    assert silo.calls == []
    assert jellyfin.calls == []


def test_silo_bad_item_id_and_unknown_item_do_not_call_silo(client):
    silo, _ = install_fakes(client)
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    bad = client.post("/api/v1/play/not-an-id/info")
    assert bad.status_code == 400
    assert bad.json() == {"detail": "Invalid media id"}
    bad_stream = client.get("/api/v1/play/not-an-id/stream")
    assert bad_stream.status_code == 400
    missing = client.post(f"/api/v1/play/{OTHER_ITEM_ID}/info")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Media file not found"}
    missing_stream = client.get(f"/api/v1/play/{OTHER_ITEM_ID}/stream")
    assert missing_stream.status_code == 404
    assert silo.calls == []


def test_jellyfin_active_ignores_silo_columns_and_keeps_server_key_fallback(client):
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(),
        jellyfin=FakeJellyfinFactory(
            info_result=info_payload(position_ticks=POSITION_TICKS),
            stream_response=FakeUpstream(status_code=206, body=b"jf"),
        ),
    )
    add_server(
        client,
        kind="jellyfin",
        base_url=JF_URL,
        native_url=None,
        active=True,
    )
    add_media_file(client)
    add_user(
        client,
        "OnlySilo",
        silo_user_id=SILO_USER_ID,
        silo_token=SILO_TOKEN,
    )
    login(client, "OnlySilo")

    info = client.post(INFO)
    assert info.status_code == 200
    body = info.json()
    assert body["can_report"] is False
    assert body["position_seconds"] == 0
    assert body["fallback_url"] == f"{JF_URL}/web/#/details?id={ITEM_ID}"
    assert jellyfin.calls == [(JF_URL, ADMIN_KEY)]
    assert jellyfin.info_calls == [(JF_URL, ADMIN_KEY, JF_USER_ID, ITEM_ID)]
    assert silo.calls == []

    stream = client.get(STREAM)
    assert stream.status_code == 206
    assert stream.content == b"jf"
    assert jellyfin.stream_calls == [(JF_URL, ADMIN_KEY, ITEM_ID, None, None)]
    assert silo.calls == []

    report = play(client, "progress", position_seconds=10)
    assert report.status_code == 409
    assert report.json() == {"detail": "Link your Jellyfin account to save playback progress."}
    assert silo.calls == []
    assert_absent(
        info.text + stream.text + report.text,
        [ADMIN_KEY, SILO_TOKEN, SILO_USER_ID],
    )


def test_jellyfin_active_with_same_id_in_both_columns_uses_jellyfin_token(client):
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(),
        jellyfin=FakeJellyfinFactory(info_result=info_payload(position_ticks=POSITION_TICKS)),
    )
    add_server(
        client,
        kind="jellyfin",
        base_url=JF_URL,
        native_url=None,
        active=True,
    )
    add_media_file(client)
    add_user(
        client,
        "Both",
        silo_user_id=SAME_ID,
        silo_token=SILO_TOKEN,
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JF_TOKEN,
    )
    login(client, "Both")

    response = client.post(INFO)

    assert response.status_code == 200
    body = response.json()
    assert body["can_report"] is True
    assert body["position_seconds"] == 5400
    assert jellyfin.calls == [(JF_URL, JF_TOKEN)]
    assert jellyfin.info_calls == [(JF_URL, JF_TOKEN, SAME_ID, ITEM_ID)]
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, JF_TOKEN, SAME_ID])


def test_silo_same_id_in_both_columns_uses_silo_token_and_id(client):
    silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(info_result=info_payload()),
    )
    add_server(client)
    add_media_file(client)
    add_user(
        client,
        "Both",
        silo_user_id=SAME_ID,
        silo_token=SILO_TOKEN,
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JF_TOKEN,
    )
    login(client, "Both")

    response = client.post(INFO)

    assert response.status_code == 200
    assert response.json()["can_report"] is True
    assert response.json()["position_seconds"] == 5400
    assert silo.calls == [("silo", SILO_COMPAT, SILO_TOKEN)]
    assert silo.info_calls == [("silo", SILO_COMPAT, SILO_TOKEN, SAME_ID, ITEM_ID)]
    assert jellyfin.calls == []
    assert_absent(response.text, [ADMIN_KEY, SILO_TOKEN, JF_TOKEN, SAME_ID])


def test_silo_missing_media_source_uses_silo_name_in_reason(client):
    install_fakes(
        client,
        silo=FakeSiloFactory(info_result={"MediaSources": []}),
    )
    add_server(client)
    add_media_file(client)
    add_user(client, "Person", silo_user_id=SILO_USER_ID, silo_token=SILO_TOKEN)
    login(client, "Person")

    response = client.post(INFO)

    assert response.status_code == 200
    body = response.json()
    assert body["playable"] is False
    assert body["reason"] == "Silo did not return a playable source."
    assert body["can_report"] is True
