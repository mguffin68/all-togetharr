"""Task 170b — poster URLs and GET /api/v1/watching/posters/{item_id} (#116)."""

from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import get_jellyfin_factory
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
API_KEY = "SECRETKEY"

A = "a" * 32
B = "b" * 32
C = "c" * 32
D = "d" * 32

POSTER_URL = f"/api/v1/watching/posters/{C}"
IMAGE = b"\xff\xd8jpeg"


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


def _session(sid, uid, poster_item_id=C):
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
        "poster_item_id": poster_item_id,
    }


SESSIONS = [_session("sess-a", A), _session("sess-c", C)]

RESUME_ITEM = {
    "id": "r1",
    "kind": "movie",
    "title": "Heat (1995)",
    "position_seconds": 5400,
    "runtime_seconds": 10200,
    "poster_item_id": C,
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

    def primary_image(self, item_id, max_height=330):
        self._factory.image_calls.append(item_id)
        if self._factory.image_error is not None:
            raise self._factory.image_error
        return IMAGE, "image/jpeg"


class FakeFactory:
    """Callable returning FakeClients; records every (base_url, api_key)."""

    def __init__(
        self,
        sessions=None,
        error=None,
        resume_result=None,
        resume_error=None,
        image_error=None,
    ):
        self.sessions = sessions if sessions is not None else SESSIONS
        self.error = error
        self.resume_result = (
            resume_result if resume_result is not None else [RESUME_ITEM]
        )
        self.resume_error = resume_error
        self.image_error = image_error
        self.calls = []
        self.resume_calls = []
        self.image_calls = []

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
                    else client.app.state.secret_box.encrypt(API_KEY)
                ),
                enabled=enabled,
                public_url=public_url,
                path_mappings=[],
            )
        )
        s.commit()


def _poster(client, item_id=C):
    return client.get(f"/api/v1/watching/posters/{item_id}")


# --- 1. poster_url on live and resume items -------------------------------


def test_admin_live_and_resume_items_carry_poster_url_and_never_the_item_id(client):
    _install_factory(client)
    _add_config(client)
    _login(client, role=Role.ADMIN, name="admin", jellyfin_user_id=D)
    body = client.get("/api/v1/watching").json()
    assert [item["poster_url"] for item in body["live"]] == [POSTER_URL, POSTER_URL]
    assert body["resume"][0]["poster_url"] == POSTER_URL
    for item in body["live"] + body["resume"]:
        assert "poster_item_id" not in item


def test_linked_requester_live_and_resume_items_carry_poster_url(client):
    _install_factory(client)
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert body["live"][0]["poster_url"] == POSTER_URL
    assert body["resume"][0]["poster_url"] == POSTER_URL
    for item in body["live"] + body["resume"]:
        assert "poster_item_id" not in item


def test_null_poster_item_id_gives_null_poster_url(client):
    _install_factory(
        client,
        sessions=[_session("sess-a", A, poster_item_id=None)],
        resume_result=[dict(RESUME_ITEM, poster_item_id=None)],
    )
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert body["live"][0]["poster_url"] is None
    assert body["resume"][0]["poster_url"] is None


def test_missing_poster_item_id_key_gives_null_poster_url(client):
    session = _session("sess-a", A)
    del session["poster_item_id"]
    resume = dict(RESUME_ITEM)
    del resume["poster_item_id"]
    _install_factory(client, sessions=[session], resume_result=[resume])
    _add_config(client)
    _login(client, role=Role.REQUESTER, name="req", jellyfin_user_id=A)
    body = client.get("/api/v1/watching").json()
    assert body["live"][0]["poster_url"] is None
    assert body["resume"][0]["poster_url"] is None


# --- 2. the poster route itself -------------------------------------------


def test_viewer_gets_the_poster_bytes_with_cache_and_sniff_headers(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 200
    assert resp.content == IMAGE
    assert resp.headers["content-type"].startswith("image/jpeg")
    assert resp.headers["cache-control"] == "private, max-age=86400"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert fake.image_calls == [C]


def test_poster_route_never_leaks_the_api_key_or_jellyfin_url(client):
    _install_factory(client)
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert API_KEY not in resp.text
    assert "jf.test" not in resp.text
    assert resp.headers.get("location") is None


# --- 3. bad ids never reach Jellyfin --------------------------------------


def test_bad_ids_are_404_and_never_reach_jellyfin(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    for bad in ("C" * 32, "c" * 31, "c" * 33, "not-an-id", "0" * 31 + "g"):
        resp = _poster(client, bad)
        assert resp.status_code == 404, bad
        assert resp.json() == {"detail": "Not found"}, bad
    assert fake.image_calls == []


def test_encoded_path_traversal_id_is_404_and_never_reaches_jellyfin(client):
    fake = _install_factory(client)
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    for bad in ("..%2F" + "c" * 28, "%2e%2e%2f" + "c" * 28, "c" * 28 + "%2F..%2F"):
        resp = _poster(client, bad)
        assert resp.status_code == 404, bad
        assert API_KEY not in resp.text, bad
    assert fake.image_calls == []


# --- 4. Jellyfin failures -------------------------------------------------


def test_unconfigured_server_poster_is_404_and_never_calls_jellyfin(client):
    fake = _install_factory(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not found"}
    assert fake.calls == []


def test_disabled_server_poster_is_404(client):
    fake = _install_factory(client)
    _add_config(client, enabled=False)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not found"}
    assert fake.calls == []


def test_jellyfin_not_found_maps_to_404_not_502(client):
    _install_factory(client, image_error=JellyfinError("not_found"))
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not found"}
    assert API_KEY not in resp.text


def test_jellyfin_unreachable_maps_to_502_without_leaking_the_key(client):
    _install_factory(client, image_error=JellyfinError("unreachable"))
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}
    assert API_KEY not in resp.text


def test_value_error_from_the_client_maps_to_404(client):
    _install_factory(client, image_error=ValueError("bad item id"))
    _add_config(client)
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Not found"}


def test_undecryptable_key_maps_to_502_unauthorized(client):
    fake = _install_factory(client)
    _add_config(client, api_key_encrypted="garbage")
    _login(client, role=Role.VIEWER, name="view", jellyfin_user_id=B)
    resp = _poster(client)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
    assert fake.calls == []


# --- 5. auth --------------------------------------------------------------


def test_anonymous_poster_request_is_401(client):
    fake = _install_factory(client)
    _add_config(client)
    resp = _poster(client)
    assert resp.status_code == 401
    assert fake.image_calls == []


def test_bad_id_is_rejected_before_any_auth_free_jellyfin_call(client):
    # Even an unauthenticated caller gets 401, not the image or a Jellyfin call.
    fake = _install_factory(client)
    _add_config(client)
    assert _poster(client, "C" * 32).status_code == 401
    assert fake.image_calls == []