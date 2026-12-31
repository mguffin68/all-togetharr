"""Task 168d — GET /api/v1/watching (#113)."""

from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import get_jellyfin_factory
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"

A = "a" * 32
B = "b" * 32
C = "c" * 32
D = "d" * 32


def _login(client, role=Role.ADMIN, name="admin", jellyfin_user_id=None):
    with client.app.state.session_factory() as s:
        if s.scalar(select(User.id).where(User.name_key == name.casefold())) is None:
            create_user(
                s,
                name,
                role,
                password=PASSWORD,
                jellyfin_user_id=jellyfin_user_id,
            )
        s.commit()
    assert (
        client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD}).status_code
        == 200
    )


def _session(sid, uid):
    return {
        "id": sid,
        "user": uid[:8],
        "client": "Jellyfin Web",
        "device": "Firefox",
        "kind": "movie",
        "title": f"Movie {sid}",
        "position_seconds": 42,
        "runtime_seconds": 596,
        "paused": False,
        "play_method": "direct_play",
        "transcode_reasons": [],
        "video_codec": None,
        "audio_codec": None,
        "user_id": uid,
    }


SESSIONS = [_session("sess-a", A), _session("sess-c", C)]

RESUME_ITEM = {
    "id": "r1",
    "kind": "movie",
    "title": "Heat (1995)",
    "position_seconds": 5400,
    "runtime_seconds": 10200,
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
        return self._factory.sessions

    def resume_items(self, user_id, limit=8):
        self._factory.resume_calls.append(user_id)
        if self._factory.resume_error is not None:
            raise self._factory.resume_error
        return self._factory.resume_result

    def next_up_items(self, user_id, limit=16):
        return []

    def recent_played_series_dates(self, user_id, limit=24):
        return {}


class FakeFactory:
    """Callable returning FakeClients; records every (base_url, api_key)."""

    def __init__(self, sessions=None, error=None, resume_result=None, resume_error=None):
        self.sessions = sessions if sessions is not None else SESSIONS
        self.error = error
        self.resume_result = (
            resume_result if resume_result is not None else [RESUME_ITEM]
        )
        self.resume_error = resume_error
        self.calls = []
        self.resume_calls = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        return FakeClient(self, base_url, api_key)


def _install_factory(client, **kwargs):
    """Override the factory; returns the FakeFactory that records the calls."""
    fake = FakeFactory(**kwargs)
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: fake
    return fake


def _add_config(client, *, enabled=True, api_key_encrypted=None, public_url=None):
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
                public_url=public_url,
                path_mappings=[],
            )
        )
        s.commit()


def test_admin_and_manager_unlinked_see_all_sessions_and_no_resume(client):
    _install_factory(client)
    _add_config(client)
    _login(client, role=Role.ADMIN, name="admin")
    body = client.get("/api/v1/watching").json()
    assert body["configured"] is True
    assert body["linked"] is False
    assert [item["id"] for item in body["live"]] == ["sess-a", "sess-c"]
    assert body["resume"] == []

    _login(client, role=Role.MANAGER, name="mgr")
    body = client.get("/api/v1/watching").json()
    assert body["linked"] is False
    assert [item["id"] for item in body["live"]] == ["sess-a", "sess-c"]
    assert body["resume"] == []


def test_linked_admin_see_all_sessions_and_own_resume(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.ADMIN, name="admin", jellyfin_user_id=D)
    body = client.get("/api/v1/watching").json()
    assert body["linked"] is True
    assert [item["id"] for item in body["live"]] == ["sess-a", "sess-c"]
    assert body["resume"][0]["jellyfin_url"] == "http://jf.test/web/#/details?id=r1"
    assert fake.resume_calls == [D]


def test_linked_requester_sees_only_own_session_and_resume(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert body["linked"] is True
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert body["resume"] == [
        {
            "id": "r1",
            "kind": "movie",
            "title": "Heat (1995)",
            "position_seconds": 5400,
            "runtime_seconds": 10200,
            "jellyfin_url": "http://jf.test/web/#/details?id=r1",
            "poster_url": None,
            "next_up": False,
        }
    ]
    assert fake.resume_calls == [A]


def test_live_filter_normalises_user_ids_on_both_sides(client):
    _install_factory(
        client,
        sessions=[_session("sess-a", "AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA-AAAA")],
    )
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert [item["id"] for item in body["live"]] == ["sess-a"]

    _login(
        client,
        role=Role.REQUESTER,
        name="req2",
        jellyfin_user_id="aaaa-aaaa-aaaa-aaaa-aaaa-aaaa-aaaa-aaaa",
    )
    body = client.get("/api/v1/watching").json()
    assert [item["id"] for item in body["live"]] == ["sess-a"]


def test_public_url_is_used_for_jellyfin_url_without_double_slash(client):
    _install_factory(client)
    _add_config(client, public_url="https://jf.example.com/")
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    url = body["resume"][0]["jellyfin_url"]
    assert url.startswith("https://jf.example.com/web/#/details?id=")
    assert "//web" not in url


def test_unlinked_requester_gets_nothing_and_resume_is_not_fetched(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req")
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "configured": True,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": {"kind": "jellyfin", "name": "Jellyfin"},
        "live": [],
        "resume": [],
    }
    assert fake.resume_calls == []


def test_empty_stored_jellyfin_user_id_gets_no_sessions_or_resume(client):
    fake = _install_factory(
        client, sessions=SESSIONS + [_session("sess-anon", "")]
    )
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id="")
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "configured": True,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": {"kind": "jellyfin", "name": "Jellyfin"},
        "live": [],
        "resume": [],
    }
    assert fake.resume_calls == []


def test_dash_stored_jellyfin_user_id_gets_no_sessions_or_resume(client):
    fake = _install_factory(
        client, sessions=SESSIONS + [_session("sess-anon", "")]
    )
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id="-")
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "configured": True,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": {"kind": "jellyfin", "name": "Jellyfin"},
        "live": [],
        "resume": [],
    }
    assert fake.resume_calls == []


def test_whitespace_stored_jellyfin_user_id_gets_no_sessions_or_resume(client):
    fake = _install_factory(
        client, sessions=SESSIONS + [_session("sess-anon", "")]
    )
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id="  ")
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    body = resp.json()
    assert body == {
        "configured": True,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": {"kind": "jellyfin", "name": "Jellyfin"},
        "live": [],
        "resume": [],
    }
    assert fake.resume_calls == []


def test_disabled_config_linked_requester_unconfigured_and_never_calls_jellyfin(client):
    fake = _install_factory(client)
    _add_config(client, enabled=False)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    assert resp.json() == {
        "configured": False,
        "linked": True,
        "reconnect": False,
        "live_unavailable": False,
        "server": None,
        "live": [],
        "resume": [],
    }
    assert fake.calls == []


def test_success_path_enters_exactly_one_client_context(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert body["live"] and body["resume"]
    assert len(fake.calls) == 1


def test_viewer_linked_without_session_gets_empty_live_but_resume(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    body = client.get("/api/v1/watching").json()
    assert body["linked"] is True
    assert body["live"] == []
    assert body["resume"][0]["id"] == "r1"
    assert fake.resume_calls == [B]


def test_resume_value_error_maps_to_empty_resume(client):
    _install_factory(client, resume_error=ValueError("bad user id"))
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert body["resume"] == []


def test_no_config_returns_unconfigured_and_never_calls_jellyfin(client):
    fake = _install_factory(client)
    _login(client)
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 200
    assert resp.json() == {
        "configured": False,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": None,
        "live": [],
        "resume": [],
    }
    assert fake.calls == []


def test_jellyfin_error_maps_to_502_and_leaks_nothing(client):
    _install_factory(client, error=JellyfinError("unreachable"))
    _add_config(client)
    _login(client)
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}
    assert "SECRETKEY" not in resp.text


def test_undecryptable_key_maps_to_502_unauthorized(client):
    fake = _install_factory(client)
    _add_config(client, api_key_encrypted="garbage")
    _login(client)
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
    assert fake.calls == []


def test_anonymous_gets_401(client):
    _install_factory(client)
    resp = client.get("/api/v1/watching")
    assert resp.status_code == 401


def test_live_items_never_carry_the_jellyfin_user_id(client):
    _install_factory(client)
    _add_config(client)
    _login(client, role=Role.ADMIN, name="admin")
    body = client.get("/api/v1/watching").json()
    assert body["live"], "expected sessions in live"
    for item in body["live"]:
        assert "user_id" not in item