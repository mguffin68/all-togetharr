"""Task 167b — GET /api/v1/sessions (Gitea #80)."""

from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import get_jellyfin_factory
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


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
    "client": "Jellyfin Web",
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


def _install_factory(client, result=None, error=None):
    """Override the factory; returns the FakeFactory that records the calls."""
    fake = FakeFactory(result=result, error=error)
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: fake
    return fake


def _add_config(client, *, enabled=True, api_key_encrypted=None):
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                kind="jellyfin",
                base_url="http://jf.test",
                api_key_encrypted=(
                    api_key_encrypted
                    if api_key_encrypted is not None
                    else client.app.state.secret_box.encrypt("SECRETKEY")
                ),
                enabled=enabled,
                path_mappings=[],
            )
        )
        s.commit()


def test_no_config_returns_unconfigured_and_never_calls_jellyfin(client):
    fake = _install_factory(client, result=[SESSION])
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert resp.json() == {"configured": False, "items": []}
    assert fake.calls == []


def test_disabled_config_returns_unconfigured_and_never_calls_jellyfin(client):
    fake = _install_factory(client, result=[SESSION])
    _add_config(client, enabled=False)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    assert resp.json() == {"configured": False, "items": []}
    assert fake.calls == []


def test_configured_round_trips_one_session_with_decrypted_key(client):
    fake = _install_factory(client, result=[SESSION])
    _add_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 200
    body = resp.json()
    assert body["configured"] is True
    assert body["items"] == [SESSION]
    assert fake.calls == [("http://jf.test", "SECRETKEY")]


def test_manager_allowed_requester_and_viewer_forbidden_anonymous_unauthorized(client):
    _install_factory(client, result=[SESSION])
    _add_config(client)
    _login(client, role=Role.MANAGER, name="mgr")
    assert client.get("/api/v1/sessions").status_code == 200

    _login(client, role=Role.REQUESTER, name="req")
    assert client.get("/api/v1/sessions").status_code == 403

    _login(client, role=Role.VIEWER, name="view")
    assert client.get("/api/v1/sessions").status_code == 403


def test_anonymous_gets_401(client):
    _install_factory(client, result=[SESSION])
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 401


def test_jellyfin_error_maps_to_502_and_leaks_nothing(client):
    _install_factory(client, error=JellyfinError("unreachable"))
    _add_config(client)
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}
    assert "SECRETKEY" not in resp.text
    assert "jf.test" not in resp.text


def test_undecryptable_key_maps_to_502_unauthorized(client):
    fake = _install_factory(client, result=[SESSION])
    _add_config(client, api_key_encrypted="garbage")
    _login(client)
    resp = client.get("/api/v1/sessions")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
    assert fake.calls == []