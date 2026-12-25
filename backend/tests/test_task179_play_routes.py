"""Task 179 (Gitea #81): the play routes.

POST /api/v1/play/{item_id}/info   -- playback info + plan for the player.
GET  /api/v1/play/{item_id}/stream -- proxied media stream (Range passthrough).
"""

from contextlib import contextmanager

from sqlalchemy import select

from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import get_jellyfin_factory
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"

BASE_URL = "http://jf.test"
SERVER_KEY = "SECRETKEY"
USER_TOKEN = "USERTOKEN"

ITEM_ID = "a" * 32
OTHER_ID = "f" * 32
JF_USER_ID = "1" * 32

POSITION_TICKS = 54_000_000_000  # 5400 s
RUNTIME_TICKS = 102_000_000_000  # 10200 s


def _info_payload(*, container="mp4", source_id="src-1"):
    """A Jellyfin PlaybackInfo payload that plan_playback can direct-play."""
    return {
        "PlaySessionId": "sess-1",
        "MediaSources": [
            {
                "Id": source_id,
                "Container": container,
                "SupportsDirectPlay": True,
                "RunTimeTicks": RUNTIME_TICKS,
                "MediaStreams": [
                    {"Type": "Video", "Codec": "h264", "Index": 0},
                    {"Type": "Audio", "Codec": "aac", "Index": 1},
                ],
            }
        ],
        "UserData": {"PlaybackPositionTicks": POSITION_TICKS},
    }


class FakeUpstream:
    """Stands in for the httpx.Response yielded by JellyfinClient.stream."""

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


class FakeClient:
    def __init__(self, factory, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key
        self._factory = factory
        self.exited = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.exited = True
        return False

    def list_users(self):
        if self._factory.list_users_error is not None:
            raise self._factory.list_users_error
        return self._factory.users

    def playback_info(self, user_id, item_id):
        self._factory.info_calls.append((user_id, item_id, self.api_key))
        if self._factory.info_error_for is not None:
            error = self._factory.info_error_for(self.api_key)
            if error is not None:
                raise error
        if self._factory.info_error is not None:
            raise self._factory.info_error
        return self._factory.info_result

    @contextmanager
    def stream(self, item_id, media_source_id, range_header):
        self._factory.stream_calls.append(
            (item_id, media_source_id, range_header, self.api_key)
        )
        if self._factory.stream_error is not None:
            raise self._factory.stream_error
        upstream = self._factory.stream_response
        try:
            yield upstream
        finally:
            upstream.closed = True


class FakeFactory:
    """Callable standing in for JellyfinClient; records every construction."""

    def __init__(self, **kwargs):
        self.users = kwargs.get("users", [{"id": JF_USER_ID, "name": "alice"}])
        self.list_users_error = kwargs.get("list_users_error")
        self.info_result = kwargs.get("info_result", _info_payload())
        self.info_error = kwargs.get("info_error")
        self.info_error_for = kwargs.get("info_error_for")
        self.stream_response = kwargs.get("stream_response", FakeUpstream())
        self.stream_error = kwargs.get("stream_error")
        self.calls = []
        self.info_calls = []
        self.stream_calls = []
        self.clients = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        client = FakeClient(self, base_url, api_key)
        self.clients.append(client)
        return client


def _install_factory(client, **kwargs):
    fake = FakeFactory(**kwargs)
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: fake
    return fake


def _login(client, role=Role.VIEWER, name="viewer", jellyfin_user_id=None, token=None):
    with client.app.state.session_factory() as s:
        if s.scalar(select(User.id).where(User.name_key == name.casefold())) is None:
            user = create_user(
                s, name, role, password=PASSWORD, jellyfin_user_id=jellyfin_user_id
            )
            if token is not None:
                user.jellyfin_token_encrypted = client.app.state.secret_box.encrypt(token)
        s.commit()
    resp = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert resp.status_code == 200


def _add_config(client, *, enabled=True, api_key_encrypted=None, public_url=None):
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                kind="jellyfin",
                base_url=BASE_URL,
                api_key_encrypted=(
                    api_key_encrypted
                    if api_key_encrypted is not None
                    else client.app.state.secret_box.encrypt(SERVER_KEY)
                ),
                enabled=enabled,
                public_url=public_url,
                path_mappings=[],
            )
        )
        s.commit()


def _add_file(client, jellyfin_item_id=ITEM_ID, path="/media/heat.mp4"):
    with client.app.state.session_factory() as s:
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="Heat (1995)",
            year=1995,
            status=TitleStatus.AVAILABLE,
        )
        s.add(title)
        s.flush()
        s.add(
            MediaFile(
                title_id=title.id,
                path=path,
                size=1000,
                jellyfin_item_id=jellyfin_item_id,
            )
        )
        s.commit()


# --- info route -----------------------------------------------------------


def test_unlinked_viewer_playable_mp4(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["playable"] is True
    assert body["reason"] is None
    assert body["stream_url"] == f"/api/v1/play/{ITEM_ID}/stream?media_source_id=src-1"
    assert body["fallback_url"] == f"{BASE_URL}/web/#/details?id={ITEM_ID}"
    assert body["can_report"] is False
    # The payload carries a 5400 s position, but an unlinked viewer is forced to 0.
    assert body["position_seconds"] == 0
    assert body["runtime_seconds"] == 10200
    assert body["play_session_id"] == "sess-1"
    assert body["media_source_id"] == "src-1"
    # Unlinked: the server key is used and the first list_users id is borrowed.
    assert fake.calls == [(BASE_URL, SERVER_KEY)]
    assert fake.info_calls == [(JF_USER_ID, ITEM_ID, SERVER_KEY)]


def test_linked_user_with_stored_token_reports_and_keeps_position(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="linked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["can_report"] is True
    assert body["position_seconds"] == 5400
    assert body["playable"] is True
    # The factory was built with the decrypted user token, not the server key.
    assert fake.calls == [(BASE_URL, USER_TOKEN)]
    assert fake.info_calls == [(JF_USER_ID, ITEM_ID, USER_TOKEN)]


def test_linked_token_rejected_retries_with_server_key(client):
    fake = _install_factory(
        client,
        info_error_for=lambda key: (
            JellyfinError("unauthorized") if key == USER_TOKEN else None
        ),
    )
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="revoked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["playable"] is True
    assert body["can_report"] is False
    assert body["position_seconds"] == 0
    # First the user token, then a single retry with the server key.
    assert fake.calls == [(BASE_URL, USER_TOKEN), (BASE_URL, SERVER_KEY)]
    assert fake.info_calls == [
        (JF_USER_ID, ITEM_ID, USER_TOKEN),
        (JF_USER_ID, ITEM_ID, SERVER_KEY),
    ]


def test_mkv_is_unplayable_with_container_reason(client):
    _install_factory(client, info_result=_info_payload(container="mkv"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 200
    body = resp.json()
    assert body["playable"] is False
    assert "container" in body["reason"]
    assert body["stream_url"] is None
    assert body["fallback_url"] == f"{BASE_URL}/web/#/details?id={ITEM_ID}"


def test_malformed_id_is_400(client):
    _install_factory(client)
    _login(client)
    resp = client.post("/api/v1/play/not-a-valid-id/info")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid media id"}


def test_unknown_id_is_404(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{OTHER_ID}/info")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Media file not found"}
    assert fake.calls == []


def test_no_config_is_503(client):
    fake = _install_factory(client)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "Jellyfin isn't set up."}
    assert fake.calls == []


def test_disabled_config_is_503(client):
    fake = _install_factory(client)
    _add_config(client, enabled=False)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "Jellyfin isn't set up."}
    assert fake.calls == []


def test_info_unlinked_server_key_unauthorized_is_502(client):
    _install_factory(client, info_error=JellyfinError("unauthorized"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}


def test_info_not_found_is_404(client):
    _install_factory(client, info_error=JellyfinError("not_found"))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Media file not found"}


def test_info_unreachable_is_502(client):
    _install_factory(client, info_error=JellyfinError("unreachable"))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}


def test_info_bad_response_is_502(client):
    _install_factory(client, info_error=JellyfinError("bad_response"))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: bad_response"}


def test_info_unlinked_with_no_jellyfin_users_is_bad_response(client):
    _install_factory(client, users=[])
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: bad_response"}


def test_info_undecryptable_user_token_is_409(client):
    _install_factory(client)
    _add_config(client)
    _add_file(client)
    with client.app.state.session_factory() as s:
        user = create_user(s, "bad", Role.VIEWER, password=PASSWORD, jellyfin_user_id=JF_USER_ID)
        user.jellyfin_token_encrypted = "garbage"
        s.commit()
    login = client.post("/api/v1/auth/login", json={"name": "bad", "password": PASSWORD})
    assert login.status_code == 200
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Reconnect your Jellyfin account."}


def test_info_undecryptable_server_key_is_502(client):
    fake = _install_factory(client)
    _add_config(client, api_key_encrypted="garbage")
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
    assert fake.calls == []


def test_linked_unreachable_does_not_retry(client):
    fake = _install_factory(client, info_error_for=lambda key: JellyfinError("unreachable"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="linked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}
    # An unreachable server is not retried with the server key.
    assert fake.calls == [(BASE_URL, USER_TOKEN)]


def test_failed_retry_is_502_unauthorized(client):
    fake = _install_factory(
        client,
        info_error_for=lambda key: JellyfinError("unauthorized"),
    )
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="linked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)

    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
    # The retry with the server key ran and also failed.
    assert [key for _, key in fake.calls] == [USER_TOKEN, SERVER_KEY]


def test_fallback_uses_public_url_when_set(client):
    _install_factory(client)
    _add_config(client, public_url="https://jf.example.com")
    _add_file(client)
    _login(client)
    resp = client.post(f"/api/v1/play/{ITEM_ID}/info")
    assert resp.status_code == 200
    assert resp.json()["fallback_url"] == "https://jf.example.com/web/#/details?id=" + ITEM_ID


# --- stream route ---------------------------------------------------------


def test_stream_206_passes_headers_range_and_body(client):
    fake = _install_factory(client, stream_response=FakeUpstream(status_code=206, body=b"hello"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")

    resp = client.get(
        f"/api/v1/play/{ITEM_ID}/stream",
        params={"media_source_id": "src-1"},
        headers={"Range": "bytes=0-4"},
    )
    assert resp.status_code == 206
    assert resp.content == b"hello"
    assert resp.headers["Content-Type"] == "video/mp4"
    assert resp.headers["Content-Length"] == "5"
    assert resp.headers["Content-Range"] == "bytes 0-4/1000"
    assert resp.headers["Accept-Ranges"] == "bytes"
    assert resp.headers["Cache-Control"] == "no-store"
    assert resp.headers["X-Content-Type-Options"] == "nosniff"
    # The Range header reached the fake client verbatim, with the server key.
    assert fake.stream_calls == [(ITEM_ID, "src-1", "bytes=0-4", SERVER_KEY)]
    # Both the client and the upstream were closed when the body ended.
    assert fake.clients[0].exited is True
    assert fake.stream_response.closed is True


def test_stream_without_media_source_id_passes_none(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 206
    assert fake.stream_calls == [(ITEM_ID, None, None, SERVER_KEY)]


def test_stream_media_source_id_too_long_is_422(client):
    _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.get(
        f"/api/v1/play/{ITEM_ID}/stream", params={"media_source_id": "x" * 201}
    )
    assert resp.status_code == 422


def test_stream_revoked_linked_token_is_409(client):
    _install_factory(client, stream_error=JellyfinError("unauthorized"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="revoked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Reconnect your Jellyfin account."}


def test_stream_server_key_unauthorized_is_502(client):
    _install_factory(client, stream_error=JellyfinError("unauthorized"))
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}


def test_stream_upstream_404_is_404(client):
    _install_factory(client, stream_error=JellyfinError("not_found"))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Media file not found"}


def test_stream_upstream_500_is_502(client):
    # The real client maps an upstream 5xx to kind "unreachable".
    _install_factory(client, stream_error=JellyfinError("unreachable"))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}


def test_stream_200_stays_200(client):
    _install_factory(client, stream_response=FakeUpstream(status_code=200))
    _add_config(client)
    _add_file(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream", params={"media_source_id": "src-1"})
    assert resp.status_code == 200


def test_stream_unknown_id_is_404(client):
    _install_factory(client)
    _add_config(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{OTHER_ID}/stream")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Media file not found"}


def test_stream_no_config_is_503(client):
    _install_factory(client)
    _add_file(client)
    _login(client)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 503
    assert resp.json() == {"detail": "Jellyfin isn't set up."}


def test_stream_uses_the_stored_user_token(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="linked", jellyfin_user_id=JF_USER_ID, token=USER_TOKEN)
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream", params={"media_source_id": "src-1"})
    assert resp.status_code == 206
    assert fake.stream_calls[-1][3] == USER_TOKEN


def test_stream_undecryptable_user_token_is_409(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    with client.app.state.session_factory() as s:
        user = create_user(s, "bad", Role.VIEWER, password=PASSWORD, jellyfin_user_id=JF_USER_ID)
        user.jellyfin_token_encrypted = "not-a-fernet-token"
        s.commit()
    login = client.post("/api/v1/auth/login", json={"name": "bad", "password": PASSWORD})
    assert login.status_code == 200
    resp = client.get(f"/api/v1/play/{ITEM_ID}/stream")
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Reconnect your Jellyfin account."}
    assert fake.calls == []


def test_stream_malformed_id_is_400(client):
    _install_factory(client)
    _login(client)
    resp = client.get("/api/v1/play/nope/stream")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid media id"}


# --- anonymous ------------------------------------------------------------


def test_anonymous_is_rejected_on_both_routes(client):
    _install_factory(client)
    _add_config(client)
    _add_file(client)
    assert client.post(f"/api/v1/play/{ITEM_ID}/info").status_code == 401
    assert client.get(f"/api/v1/play/{ITEM_ID}/stream").status_code == 401