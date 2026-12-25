"""Stage 3 B28: Silo user ids in sessions, and Now Playing with Silo."""

import re

import httpx
import pytest
from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_sessions_factory,
)
from all_togetharr.media_server.silo_native import SiloNativeClient, silo_user_id
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
API_KEY = "SECRETKEY"
HEX32 = re.compile(r"^[0-9a-f]{32}$")


# --- silo_user_id -------------------------------------------------------


def test_string_and_whole_number_give_the_same_hex_id():
    from_string = silo_user_id("7", "p1")
    from_number = silo_user_id(7, "p1")
    assert from_string == from_number
    assert HEX32.fullmatch(from_string)


def test_two_profiles_of_one_account_give_different_ids():
    assert silo_user_id("7", "p1") != silo_user_id("7", "p2")
    assert HEX32.fullmatch(silo_user_id("7", "p2"))


@pytest.mark.parametrize(
    "user_id, profile_id",
    [
        (None, "p1"),
        ("", "p1"),
        (True, "p1"),
        (7.0, "p1"),
        (["7"], "p1"),
        ({"id": 7}, "p1"),
        ("7", None),
        ("7", ""),
        ("7", 1),
        ("7", True),
        ("7", ["p1"]),
        (None, None),
    ],
)
def test_missing_or_wrong_values_give_empty(user_id, profile_id):
    assert silo_user_id(user_id, profile_id) == ""


def test_normalise_uses_the_derived_id_for_a_number_user_id():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "session_id": "s1",
                        "user_id": 7,
                        "profile_id": "p1",
                        "username": "alice",
                        "media_type": "movie",
                        "media_title": "Heat",
                    }
                ],
                "page": {"has_more": False},
            },
        )

    client = SiloNativeClient(
        "http://silo.test:8090", API_KEY, transport=httpx.MockTransport(handler)
    )
    with client:
        result = client.active_sessions()
    assert result[0]["user_id"] == silo_user_id("7", "p1")
    assert HEX32.fullmatch(result[0]["user_id"])


# --- GET /api/v1/sessions with Silo --------------------------------------


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as s:
        if s.scalar(select(User.id).where(User.name_key == name.casefold())) is None:
            create_user(s, name, role, password=PASSWORD)
        s.commit()
    assert (
        client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD}).status_code
        == 200
    )


SESSION = {
    "id": "sess-1",
    "user": "mike",
    "client": "Silo Web",
    "device": "Firefox",
    "kind": "movie",
    "title": "Big Buck Bunny (2008)",
    "position_seconds": 42,
    "runtime_seconds": 596,
    "paused": False,
    "play_method": "direct_play",
    "transcode_reasons": [],
    "video_codec": None,
    "audio_codec": None,
    "user_id": "derived-user-id",
}


class FakeClient:
    def __init__(self, factory, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key
        self._factory = factory

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def active_sessions(self):
        if self._factory.error is not None:
            raise self._factory.error
        return self._factory.result


class FakeFactory:
    """Callable returning FakeClients; records every (base_url, api_key)."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        return FakeClient(self, base_url, api_key)


def _install_factories(client, *, jellyfin=None, silo=None):
    jellyfin_fake = jellyfin if jellyfin is not None else FakeFactory(result=[SESSION])
    silo_fake = silo if silo is not None else FakeFactory(result=[SESSION])
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: jellyfin_fake
    client.app.dependency_overrides[get_silo_sessions_factory] = lambda: silo_fake
    return jellyfin_fake, silo_fake


def _add_silo_config(
    client, *, is_active=True, native_url="http://silo.test:8090", api_key_encrypted=None
):
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                kind="silo",
                base_url="http://silo.test:8098",
                native_url=native_url,
                api_key_encrypted=(
                    api_key_encrypted
                    if api_key_encrypted is not None
                    else client.app.state.secret_box.encrypt(API_KEY)
                ),
                is_active=is_active,
                path_mappings=[],
            )
        )
        s.commit()


def _add_jellyfin_config(client, *, is_active=True, api_key_encrypted=None):
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                kind="jellyfin",
                base_url="http://jf.test",
                api_key_encrypted=(
                    api_key_encrypted
                    if api_key_encrypted is not None
                    else client.app.state.secret_box.encrypt(API_KEY)
                ),
                is_active=is_active,
                path_mappings=[],
            )
        )
        s.commit()


def test_silo_active_uses_only_the_silo_factory_with_the_native_url(client):
    jellyfin_fake, silo_fake = _install_factories(client)
    _add_silo_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert resp.json()["configured"] is True
    assert silo_fake.calls == [("http://silo.test:8090", API_KEY)]
    assert jellyfin_fake.calls == []


def test_jellyfin_active_uses_only_the_jellyfin_factory(client):
    jellyfin_fake, silo_fake = _install_factories(client)
    _add_jellyfin_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert jellyfin_fake.calls == [("http://jf.test", API_KEY)]
    assert silo_fake.calls == []


def test_both_saved_only_the_active_one_is_asked(client):
    jellyfin_fake, silo_fake = _install_factories(client)
    _add_silo_config(client, is_active=False)
    _add_jellyfin_config(client, is_active=True)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert jellyfin_fake.calls == [("http://jf.test", API_KEY)]
    assert silo_fake.calls == []


def test_session_at_position_zero_is_listed(client):
    session = {**SESSION, "position_seconds": 0}
    _install_factories(client, silo=FakeFactory(result=[session]))
    _add_silo_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert resp.json()["items"][0]["position_seconds"] == 0


@pytest.mark.parametrize("kind", ["unauthorized", "key_scope", "unreachable", "bad_response"])
def test_silo_error_maps_to_502_with_silo_name(client, kind):
    _install_factories(client, silo=FakeFactory(error=JellyfinError(kind)))
    _add_silo_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 502
    assert resp.json() == {"detail": f"Silo: {kind}"}
    assert API_KEY not in resp.text


def test_undecryptable_key_maps_to_502_silo_unauthorized(client):
    _, silo_fake = _install_factories(client)
    _add_silo_config(client, api_key_encrypted="garbage")
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Silo: unauthorized"}
    assert silo_fake.calls == []


def test_silo_server_without_native_url_gives_502(client):
    _install_factories(client)
    _add_silo_config(client, native_url=None)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Silo: bad_response"}


def test_requester_and_viewer_are_refused(client):
    _install_factories(client)
    _add_silo_config(client)
    _login(client, role=Role.REQUESTER, name="req")
    assert client.get("/api/v1/sessions").status_code == 403
    _login(client, role=Role.VIEWER, name="view")
    assert client.get("/api/v1/sessions").status_code == 403


def test_key_and_user_id_are_not_in_the_response(client):
    _install_factories(client, silo=FakeFactory(result=[SESSION]))
    _add_silo_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert API_KEY not in resp.text
    assert "derived-user-id" not in resp.text
    assert "user_id" not in resp.json()["items"][0]
