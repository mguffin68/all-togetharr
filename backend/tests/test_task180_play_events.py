"""Task 180 (Gitea #81): playback event routes.

POST /api/v1/play/{item_id}/start    -- report playback start.
POST /api/v1/play/{item_id}/progress -- report playback progress.
POST /api/v1/play/{item_id}/stop     -- report playback stop.
"""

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

EVENT_ROUTES = ("start", "progress", "stop")


class FakeClient:
    """Stands in for JellyfinClient; records report_playback calls."""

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
        self._factory.report_calls.append(
            {
                "event": event,
                "item_id": item_id,
                "position_ticks": position_ticks,
                "play_session_id": play_session_id,
                "media_source_id": media_source_id,
                "is_paused": is_paused,
                "api_key": self.api_key,
            }
        )
        if self._factory.errors:
            raise self._factory.errors.pop(0)


class FakeFactory:
    """Callable standing in for JellyfinClient; records every construction."""

    def __init__(self, errors=None):
        self.errors = list(errors or [])
        self.calls = []
        self.report_calls = []
        self.clients = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        client = FakeClient(self, base_url, api_key)
        self.clients.append(client)
        return client


def _report(client, route, item_id=ITEM_ID, **payload):
    return client.post(f"/api/v1/play/{item_id}/{route}", json=payload)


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


def _linked_login(client, name="linked"):
    _login(
        client,
        role=Role.VIEWER,
        name=name,
        jellyfin_user_id=JF_USER_ID,
        token=USER_TOKEN,
    )


def _add_config(client, *, enabled=True):
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                kind="jellyfin",
                base_url=BASE_URL,
                api_key_encrypted=client.app.state.secret_box.encrypt(SERVER_KEY),
                enabled=enabled,
                public_url=None,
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


# --- happy paths ----------------------------------------------------------


def test_start_reports_start_event(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(
        client,
        "start",
        position_seconds=0,
        play_session_id="sess-1",
        media_source_id="src-1",
    )
    assert resp.status_code == 204
    assert resp.content == b""
    assert fake.report_calls == [
        {
            "event": "start",
            "item_id": ITEM_ID,
            "position_ticks": 0,
            "play_session_id": "sess-1",
            "media_source_id": "src-1",
            "is_paused": False,
            "api_key": USER_TOKEN,
        }
    ]


def test_progress_converts_seconds_to_ticks_and_forwards_ids(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(
        client,
        "progress",
        position_seconds=5400,
        play_session_id="sess-2",
        media_source_id="src-9",
        is_paused=True,
    )
    assert resp.status_code == 204
    assert fake.report_calls == [
        {
            "event": "progress",
            "item_id": ITEM_ID,
            "position_ticks": 5400 * 10_000_000,
            "play_session_id": "sess-2",
            "media_source_id": "src-9",
            "is_paused": True,
            "api_key": USER_TOKEN,
        }
    ]


def test_stop_reports_stop_event(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(client, "stop", position_seconds=120)
    assert resp.status_code == 204
    assert fake.report_calls == [
        {
            "event": "stop",
            "item_id": ITEM_ID,
            "position_ticks": 120 * 10_000_000,
            "play_session_id": None,
            "media_source_id": None,
            "is_paused": False,
            "api_key": USER_TOKEN,
        }
    ]


def test_all_three_routes_report_their_own_event(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    for route in EVENT_ROUTES:
        resp = _report(client, route, position_seconds=10)
        assert resp.status_code == 204
    assert [call["event"] for call in fake.report_calls] == list(EVENT_ROUTES)
    assert all(call["item_id"] == ITEM_ID for call in fake.report_calls)


def test_linked_user_stored_token_is_the_client_key(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(client, "progress", position_seconds=30)
    assert resp.status_code == 204
    # The factory was built with the decrypted user token, not the server key.
    assert fake.calls == [(BASE_URL, USER_TOKEN)]
    assert fake.report_calls[-1]["api_key"] == USER_TOKEN


# --- auth and token states ------------------------------------------------


def test_unlinked_user_is_409_and_factory_never_built(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _login(client, role=Role.VIEWER, name="viewer")

    for route in EVENT_ROUTES:
        resp = _report(client, route, position_seconds=10)
        assert resp.status_code == 409
        assert resp.json() == {
            "detail": "Link your Jellyfin account to save playback progress."
        }
    assert fake.calls == []
    assert fake.report_calls == []


def test_undecryptable_stored_token_is_409_and_no_client(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    with client.app.state.session_factory() as s:
        user = create_user(
            s, "bad", Role.VIEWER, password=PASSWORD, jellyfin_user_id=JF_USER_ID
        )
        user.jellyfin_token_encrypted = "garbage"
        s.commit()
    login = client.post("/api/v1/auth/login", json={"name": "bad", "password": PASSWORD})
    assert login.status_code == 200

    resp = _report(client, "progress", position_seconds=10)
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Reconnect your Jellyfin account."}
    assert fake.calls == []
    assert fake.report_calls == []


# --- Jellyfin errors ------------------------------------------------------


def test_unauthorized_is_409_reconnect(client):
    _install_factory(client, errors=[JellyfinError("unauthorized")])
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(client, "progress", position_seconds=10)
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Reconnect your Jellyfin account."}


def test_unreachable_is_502(client):
    _install_factory(client, errors=[JellyfinError("unreachable")])
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    resp = _report(client, "stop", position_seconds=10)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unreachable"}


def test_queued_errors_are_consumed_in_order(client):
    fake = _install_factory(
        client, errors=[JellyfinError("unauthorized"), JellyfinError("unreachable")]
    )
    _add_config(client)
    _add_file(client)
    _linked_login(client)

    first = _report(client, "start", position_seconds=1)
    assert first.status_code == 409
    second = _report(client, "progress", position_seconds=2)
    assert second.status_code == 502
    # Both attempts reached Jellyfin; the errors were queued per call.
    assert len(fake.calls) == 2
    assert [call["event"] for call in fake.report_calls] == ["start", "progress"]


# --- input and lookup guards ---------------------------------------------


def test_malformed_id_is_400(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "progress", item_id="not-a-valid-id", position_seconds=1)
    assert resp.status_code == 400
    assert resp.json() == {"detail": "Invalid media id"}
    assert fake.calls == []


def test_unknown_item_is_404(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "stop", item_id=OTHER_ID, position_seconds=1)
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Media file not found"}
    assert fake.calls == []


def test_no_config_is_503(client):
    fake = _install_factory(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "start", position_seconds=1)
    assert resp.status_code == 503
    assert resp.json() == {"detail": "Jellyfin isn't set up."}
    assert fake.calls == []


def test_disabled_config_is_503(client):
    fake = _install_factory(client)
    _add_config(client, enabled=False)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "progress", position_seconds=1)
    assert resp.status_code == 503
    assert resp.json() == {"detail": "Jellyfin isn't set up."}
    assert fake.calls == []


def test_negative_position_seconds_is_422(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "progress", position_seconds=-1)
    assert resp.status_code == 422
    assert fake.calls == []


def test_position_seconds_above_the_cap_is_422(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "progress", position_seconds=10_000_001)
    assert resp.status_code == 422
    assert fake.calls == []
    assert fake.report_calls == []


def test_play_session_id_too_long_is_422(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(
        client,
        "progress",
        position_seconds=1,
        play_session_id="x" * 201,
    )
    assert resp.status_code == 422
    assert fake.calls == []
    assert fake.report_calls == []


def test_media_source_id_too_long_is_422(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(
        client,
        "progress",
        position_seconds=1,
        media_source_id="x" * 201,
    )
    assert resp.status_code == 422
    assert fake.calls == []
    assert fake.report_calls == []


def test_is_paused_defaults_to_false(client):
    fake = _install_factory(client)
    _add_config(client)
    _add_file(client)
    _linked_login(client)
    resp = _report(client, "progress", position_seconds=7)
    assert resp.status_code == 204
    assert fake.report_calls[-1]["is_paused"] is False


# --- anonymous ------------------------------------------------------------


def test_anonymous_is_rejected_on_all_three_routes(client):
    _install_factory(client)
    _add_config(client)
    _add_file(client)
    for route in EVENT_ROUTES:
        resp = _report(client, route, position_seconds=1)
        assert resp.status_code == 401