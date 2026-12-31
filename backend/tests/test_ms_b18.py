"""Stage 3 B18: Continue Watching uses the active media server's link and token."""

import logging

import pytest
from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
    get_silo_sessions_factory,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
ADMIN_KEY = "SILO-ADMIN-API-KEY-SECRET"
PERSON_TOKEN_A = "silo-person-token-AAA"
PERSON_TOKEN_B = "silo-person-token-BBB"
JELLYFIN_TOKEN = "jellyfin-person-token-CCC"

SILO_COMPAT = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
SILO_PUBLIC = "https://silo.example.test"
JF_URL = "http://jf.test:8096"

SILO_USER_A = "a" * 32
SILO_USER_B = "b" * 32
SILO_USER_OTHER = "c" * 32
JF_USER_ID = "d" * 32
SAME_ID = "e" * 32

# Valid Silo item ids (plain 32-hex form) that unpack through item_url().
MOVIE_ID = "02c00106e0f50d000000000000000000"
LOCAL_ID = "02c40123456789abcdef0123456789ab"
BAD_SILO_ITEM_ID = "0123456789abcdef0123456789abcdef"

MOVIE_URL = f"{SILO_NATIVE}/item/movie-tmdb-228064"
LOCAL_URL = f"{SILO_NATIVE}/item/local-0123456789abcdef0123456789ab"

WATCHING = "/api/v1/watching"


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
    role=Role.REQUESTER,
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


def login(client, name):
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def set_encrypted_token(client, name, column, value):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        setattr(user, column, value)
        session.commit()


def live_session(session_id, user_id, *, title="Heat"):
    return {
        "id": session_id,
        "user": "person",
        "client": "Silo Web",
        "device": "Firefox",
        "kind": "movie",
        "title": title,
        "position_seconds": 42,
        "runtime_seconds": 596,
        "paused": False,
        "play_method": "direct_play",
        "transcode_reasons": [],
        "video_codec": None,
        "audio_codec": None,
        "user_id": user_id,
        "poster_item_id": None,
    }


def resume_item(item_id, *, title="Heat (1995)", position=5400, runtime=10200):
    return {
        "id": item_id,
        "kind": "movie",
        "title": title,
        "position_seconds": position,
        "runtime_seconds": runtime,
        "poster_item_id": None,
    }


class FakeNativeClient:
    def __init__(self, factory):
        self.factory = factory

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def active_sessions(self):
        if self.factory.error is not None:
            raise self.factory.error
        return self.factory.sessions


class FakeNativeFactory:
    def __init__(self, sessions=None, error=None):
        self.sessions = list(sessions or [])
        self.error = error
        self.calls = []

    def __call__(self, native_url, key):
        self.calls.append((native_url, key))
        return FakeNativeClient(self)


class FakeSiloClient:
    def __init__(self, factory, config, token):
        self.factory = factory
        self.config = config
        self.token = token

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def resume_items(self, user_id, limit=8):
        self.factory.resume_calls.append(
            (self.config.kind, self.config.base_url, self.token, user_id)
        )
        if self.factory.resume_error is not None:
            raise self.factory.resume_error
        if self.token in self.factory.resume_by_token:
            return self.factory.resume_by_token[self.token]
        return self.factory.resume_result

    def next_up_items(self, user_id, limit=16):
        return []

    def recent_played_series_dates(self, user_id, limit=24):
        return {}

    def primary_image(self, item_id, max_height=330):
        self.factory.image_calls.append(
            (self.config.kind, self.config.base_url, self.token, item_id)
        )
        if self.factory.image_error is not None:
            raise self.factory.image_error
        return self.factory.image_result


class FakeSiloFactory:
    def __init__(
        self,
        *,
        resume_result=None,
        resume_by_token=None,
        resume_error=None,
        image_result=None,
        image_error=None,
    ):
        self.resume_result = list(resume_result or [resume_item(MOVIE_ID)])
        self.resume_by_token = dict(resume_by_token or {})
        self.resume_error = resume_error
        self.image_result = image_result or (b"webp-bytes", "image/webp")
        self.image_error = image_error
        self.calls = []
        self.resume_calls = []
        self.image_calls = []

    def __call__(self, config, token):
        self.calls.append((config, token))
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

    def active_sessions(self):
        if self.factory.sessions_error is not None:
            raise self.factory.sessions_error
        return self.factory.sessions

    def resume_items(self, user_id, limit=8):
        self.factory.resume_calls.append((self.base_url, self.api_key, user_id))
        if self.factory.resume_error is not None:
            raise self.factory.resume_error
        return self.factory.resume_result

    def next_up_items(self, user_id, limit=16):
        return []

    def recent_played_series_dates(self, user_id, limit=24):
        return {}

    def primary_image(self, item_id, max_height=330):
        self.factory.image_calls.append((self.base_url, self.api_key, item_id))
        if self.factory.image_error is not None:
            raise self.factory.image_error
        return self.factory.image_result


class FakeJellyfinFactory:
    def __init__(
        self,
        *,
        sessions=None,
        sessions_error=None,
        resume_result=None,
        resume_error=None,
        image_result=None,
        image_error=None,
    ):
        self.sessions = list(sessions or [])
        self.sessions_error = sessions_error
        self.resume_result = list(resume_result or [resume_item("r1")])
        self.resume_error = resume_error
        self.image_result = image_result or (b"jpeg-bytes", "image/jpeg")
        self.image_error = image_error
        self.calls = []
        self.resume_calls = []
        self.image_calls = []

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        return FakeJellyfinClient(self, base_url, api_key)


def install_fakes(client, *, native=None, silo=None, jellyfin=None):
    native = native if native is not None else FakeNativeFactory()
    silo = silo if silo is not None else FakeSiloFactory()
    jellyfin = jellyfin if jellyfin is not None else FakeJellyfinFactory()
    client.app.dependency_overrides[get_silo_sessions_factory] = lambda: native
    client.app.dependency_overrides[get_silo_client_factory] = lambda: silo
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: jellyfin
    return native, silo, jellyfin


def assert_absent(text, secrets):
    for secret in secrets:
        assert secret not in text


# ---------------------------------------------------------------------------
# Per-person Silo lists, positions and token choices
# ---------------------------------------------------------------------------


def test_two_people_on_silo_each_see_their_own_live_and_resume_position(client, caplog):
    caplog.set_level(logging.DEBUG)
    native, silo, jellyfin = install_fakes(
        client,
        native=FakeNativeFactory(
            sessions=[
                live_session("sess-a", SILO_USER_A, title="Heat"),
                live_session("sess-b", SILO_USER_B, title="Local"),
                live_session("sess-other", SILO_USER_OTHER, title="Other"),
            ]
        ),
        silo=FakeSiloFactory(
            resume_by_token={
                PERSON_TOKEN_A: [resume_item(MOVIE_ID, title="Heat", position=5400, runtime=10200)],
                PERSON_TOKEN_B: [resume_item(LOCAL_ID, title="Local", position=123, runtime=None)],
            }
        ),
    )
    add_server(client)
    add_user(
        client,
        "Alice",
        silo_user_id=SILO_USER_A,
        silo_token=PERSON_TOKEN_A,
    )
    add_user(
        client,
        "Bob",
        silo_user_id=SILO_USER_B,
        silo_token=PERSON_TOKEN_B,
    )

    login(client, "Alice")
    alice_response = client.get(WATCHING)
    assert alice_response.status_code == 200
    body = alice_response.json()
    assert body["configured"] is True
    assert body["linked"] is True
    assert body["reconnect"] is False
    assert body["live_unavailable"] is False
    assert body["server"] == {"kind": "silo", "name": "Silo"}
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert [item["title"] for item in body["resume"]] == ["Heat"]
    assert body["resume"][0]["position_seconds"] == 5400
    assert body["resume"][0]["jellyfin_url"] == MOVIE_URL
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_A, SILO_USER_A)]
    assert silo.calls[-1][0].base_url == SILO_COMPAT
    assert_absent(
        alice_response.text + caplog.text,
        [ADMIN_KEY, PERSON_TOKEN_A, PERSON_TOKEN_B, SILO_USER_A, SILO_USER_B],
    )

    native.calls.clear()
    silo.calls.clear()
    silo.resume_calls.clear()
    client.cookies.clear()
    login(client, "Bob")
    bob_response = client.get(WATCHING)
    assert bob_response.status_code == 200
    body = bob_response.json()
    assert body["linked"] is True
    assert [item["id"] for item in body["live"]] == ["sess-b"]
    assert [item["title"] for item in body["resume"]] == ["Local"]
    assert body["resume"][0]["position_seconds"] == 123
    assert body["resume"][0]["runtime_seconds"] is None
    assert body["resume"][0]["jellyfin_url"] == LOCAL_URL
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_B, SILO_USER_B)]
    assert_absent(
        bob_response.text + caplog.text,
        [ADMIN_KEY, PERSON_TOKEN_A, PERSON_TOKEN_B, SILO_USER_A, SILO_USER_B],
    )
    assert jellyfin.calls == []


def test_unlinked_admin_on_silo_sees_all_live_but_no_resume_request(client):
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(
            sessions=[
                live_session("sess-a", SILO_USER_A),
                live_session("sess-b", SILO_USER_B),
            ]
        ),
    )
    add_server(client)
    add_user(client, "Admin", role=Role.ADMIN)

    login(client, "Admin")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["linked"] is False
    assert body["reconnect"] is False
    assert body["live_unavailable"] is False
    assert body["server"] == {"kind": "silo", "name": "Silo"}
    assert [item["id"] for item in body["live"]] == ["sess-a", "sess-b"]
    assert body["resume"] == []
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, SILO_USER_A, SILO_USER_B])


def test_silo_ignores_jellyfin_link_and_token(client):
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(sessions=[live_session("sess-a", SILO_USER_A)]),
    )
    add_server(client)
    add_user(
        client,
        "OnlyJellyfin",
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JELLYFIN_TOKEN,
    )

    login(client, "OnlyJellyfin")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is False
    assert body["reconnect"] is False
    assert body["live"] == []
    assert body["resume"] == []
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, JELLYFIN_TOKEN, SAME_ID])


def test_jellyfin_active_ignores_silo_link_and_token(client):
    native, silo, jellyfin = install_fakes(
        client,
        native=FakeNativeFactory(sessions=[live_session("sess-a", SILO_USER_A)]),
        silo=FakeSiloFactory(),
        jellyfin=FakeJellyfinFactory(resume_result=[resume_item("r1")]),
    )
    add_server(
        client,
        kind="jellyfin",
        base_url=JF_URL,
        native_url=None,
        active=True,
    )
    add_user(
        client,
        "OnlySilo",
        silo_user_id=SILO_USER_A,
        silo_token=PERSON_TOKEN_A,
    )

    login(client, "OnlySilo")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is False
    assert body["reconnect"] is False
    assert body["live_unavailable"] is False
    assert body["server"] == {"kind": "jellyfin", "name": "Jellyfin"}
    assert body["live"] == []
    assert body["resume"] == []
    assert jellyfin.calls == [(JF_URL, ADMIN_KEY)]
    assert jellyfin.resume_calls == []
    assert native.calls == []
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A])


def test_same_id_string_in_both_columns_uses_only_active_server_columns(client):
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(sessions=[live_session("sess-a", SAME_ID)]),
        silo=FakeSiloFactory(
            resume_by_token={
                PERSON_TOKEN_A: [resume_item(MOVIE_ID, title="Silo item", position=321)],
                JELLYFIN_TOKEN: [resume_item(LOCAL_ID, title="Wrong token item", position=99)],
            }
        ),
    )
    add_server(client)
    add_user(
        client,
        "Both",
        silo_user_id=SAME_ID,
        silo_token=PERSON_TOKEN_A,
        jellyfin_user_id=SAME_ID,
        jellyfin_token=JELLYFIN_TOKEN,
    )

    login(client, "Both")
    response = client.get(WATCHING)
    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert [item["title"] for item in body["resume"]] == ["Silo item"]
    assert body["resume"][0]["position_seconds"] == 321
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_A, SAME_ID)]
    assert_absent(
        response.text,
        [ADMIN_KEY, PERSON_TOKEN_A, JELLYFIN_TOKEN, SAME_ID],
    )
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]


# ---------------------------------------------------------------------------
# Reconnect state on Silo and never on Jellyfin
# ---------------------------------------------------------------------------


def test_silo_linked_without_saved_token_sets_reconnect_and_empty_resume(client):
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(sessions=[live_session("sess-a", SILO_USER_A)]),
    )
    add_server(client)
    add_user(client, "NoToken", silo_user_id=SILO_USER_A)

    login(client, "NoToken")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert body["reconnect"] is True
    assert body["live_unavailable"] is False
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert body["resume"] == []
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, SILO_USER_A])


def test_silo_undecryptable_token_sets_reconnect_and_empty_resume(client):
    native, silo, _ = install_fakes(client)
    add_server(client)
    add_user(client, "BadToken", silo_user_id=SILO_USER_A)
    set_encrypted_token(client, "BadToken", "silo_token_encrypted", "not-a-valid-cipher-token")

    login(client, "BadToken")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert body["reconnect"] is True
    assert body["live_unavailable"] is False
    assert body["resume"] == []
    assert silo.calls == []
    assert_absent(response.text, [ADMIN_KEY, "not-a-valid-cipher-token", SILO_USER_A])


def test_silo_resume_unauthorized_sets_reconnect_and_empty_resume(client):
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(sessions=[live_session("sess-a", SILO_USER_A)]),
        silo=FakeSiloFactory(resume_error=JellyfinError("unauthorized")),
    )
    add_server(client)
    add_user(client, "Expired", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)

    login(client, "Expired")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert body["reconnect"] is True
    assert body["live_unavailable"] is False
    assert [item["id"] for item in body["live"]] == ["sess-a"]
    assert body["resume"] == []
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_A, SILO_USER_A)]
    assert_absent(response.text, [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A])


def test_jellyfin_reconnect_is_always_false_even_without_a_token(client):
    _, silo, jellyfin = install_fakes(
        client,
        jellyfin=FakeJellyfinFactory(resume_result=[resume_item("r1")]),
    )
    add_server(client, kind="jellyfin", base_url=JF_URL, native_url=None)
    add_user(client, "JfLinked", jellyfin_user_id=JF_USER_ID)

    login(client, "JfLinked")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert body["reconnect"] is False
    assert body["server"] == {"kind": "jellyfin", "name": "Jellyfin"}
    assert body["resume"][0]["jellyfin_url"] == f"{JF_URL}/web/#/details?id=r1"
    assert jellyfin.calls == [(JF_URL, ADMIN_KEY)]
    assert jellyfin.resume_calls == [(JF_URL, ADMIN_KEY, JF_USER_ID)]
    assert silo.calls == []


# ---------------------------------------------------------------------------
# Separate live and resume failures on Silo
# ---------------------------------------------------------------------------


def test_silo_live_failure_alone_returns_resume_and_logs_kind_only(client, caplog):
    caplog.set_level(logging.DEBUG)
    native, silo, _ = install_fakes(
        client,
        native=FakeNativeFactory(error=JellyfinError("unreachable")),
        silo=FakeSiloFactory(resume_result=[resume_item(MOVIE_ID, title="Heat", position=5400)]),
    )
    add_server(client)
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)

    login(client, "Person")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["configured"] is True
    assert body["linked"] is True
    assert body["reconnect"] is False
    assert body["live_unavailable"] is True
    assert body["server"] == {"kind": "silo", "name": "Silo"}
    assert body["live"] == []
    assert [item["title"] for item in body["resume"]] == ["Heat"]
    assert body["resume"][0]["position_seconds"] == 5400
    assert native.calls == [(SILO_NATIVE, ADMIN_KEY)]
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_A, SILO_USER_A)]
    assert "unreachable" in caplog.text
    assert SILO_COMPAT not in caplog.text
    assert SILO_NATIVE not in caplog.text
    assert_absent(
        response.text + caplog.text,
        [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A],
    )


def test_silo_admin_key_decrypt_failure_still_returns_person_resume(client, caplog):
    caplog.set_level(logging.DEBUG)
    native, silo, _ = install_fakes(client)
    add_server(client, api_key="unused")
    with session_factory(client)() as session:
        row = session.scalar(select(MediaServer))
        row.api_key_encrypted = "not-a-valid-cipher-key"
        session.commit()
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)

    login(client, "Person")
    response = client.get(WATCHING)

    assert response.status_code == 200
    body = response.json()
    assert body["linked"] is True
    assert body["live_unavailable"] is True
    assert body["reconnect"] is False
    assert body["live"] == []
    assert [item["id"] for item in body["resume"]] == [MOVIE_ID]
    assert native.calls == []
    assert silo.resume_calls == [("silo", SILO_COMPAT, PERSON_TOKEN_A, SILO_USER_A)]
    assert_absent(
        response.text + caplog.text,
        [
            "not-a-valid-cipher-key",
            PERSON_TOKEN_A,
            SILO_USER_A,
        ],
    )


@pytest.mark.parametrize("kind", ["unreachable", "bad_response", "not_found"])
def test_silo_resume_error_is_502_with_server_name(client, kind):
    _, silo, _ = install_fakes(
        client,
        silo=FakeSiloFactory(resume_error=JellyfinError(kind)),
    )
    add_server(client)
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)

    login(client, "Person")
    response = client.get(WATCHING)

    assert response.status_code == 502
    assert response.json() == {"detail": f"Silo: {kind}"}
    assert_absent(response.text, [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A])


def test_jellyfin_live_error_stays_502_with_same_message(client):
    install_fakes(
        client,
        jellyfin=FakeJellyfinFactory(sessions_error=JellyfinError("unreachable")),
    )
    add_server(client, kind="jellyfin", base_url=JF_URL, native_url=None)
    add_user(client, "Person", jellyfin_user_id=JF_USER_ID)

    login(client, "Person")
    response = client.get(WATCHING)

    assert response.status_code == 502
    assert response.json() == {"detail": "Jellyfin: unreachable"}
    assert_absent(response.text, [ADMIN_KEY, JF_USER_ID])


# ---------------------------------------------------------------------------
# Links, poster proxy and server naming
# ---------------------------------------------------------------------------


def test_silo_links_come_from_item_url_and_linkless_item_may_be_null(client):
    _, silo, _ = install_fakes(
        client,
        silo=FakeSiloFactory(
            resume_result=[
                resume_item(MOVIE_ID, title="With link"),
                resume_item(BAD_SILO_ITEM_ID, title="No link"),
            ]
        ),
    )
    add_server(client, public_url=SILO_PUBLIC + "/")
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)

    login(client, "Person")
    response = client.get(WATCHING)

    assert response.status_code == 200
    resume = response.json()["resume"]
    assert [item["title"] for item in resume] == ["With link", "No link"]
    assert resume[0]["jellyfin_url"] == f"{SILO_PUBLIC}/item/movie-tmdb-228064"
    assert resume[1]["jellyfin_url"] is None


def test_silo_poster_uses_silo_client_with_admin_key(client, caplog):
    caplog.set_level(logging.DEBUG)
    _, silo, jellyfin = install_fakes(
        client,
        silo=FakeSiloFactory(image_result=(b"webp-bytes", "image/webp")),
    )
    add_server(client)
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)
    login(client, "Person")

    response = client.get(f"{WATCHING}/posters/{MOVIE_ID}")

    assert response.status_code == 200
    assert response.content == b"webp-bytes"
    assert response.headers["content-type"].startswith("image/webp")
    assert response.headers["cache-control"] == "private, max-age=86400"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert silo.image_calls == [("silo", SILO_COMPAT, ADMIN_KEY, MOVIE_ID)]
    assert jellyfin.calls == []
    assert_absent(
        response.text + caplog.text,
        [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A],
    )


def test_silo_poster_error_maps_with_silo_name_and_no_secrets(client):
    install_fakes(
        client,
        silo=FakeSiloFactory(image_error=JellyfinError("unreachable")),
    )
    add_server(client)
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)
    login(client, "Person")

    response = client.get(f"{WATCHING}/posters/{MOVIE_ID}")

    assert response.status_code == 502
    assert response.json() == {"detail": "Silo: unreachable"}
    assert_absent(response.text, [ADMIN_KEY, PERSON_TOKEN_A, SILO_USER_A])


def test_silo_poster_undecryptable_key_maps_to_502_with_silo_name(client):
    _, silo, _ = install_fakes(client)
    add_server(client, api_key="unused")
    with session_factory(client)() as session:
        row = session.scalar(select(MediaServer))
        row.api_key_encrypted = "garbage"
        session.commit()
    add_user(client, "Person", silo_user_id=SILO_USER_A)
    login(client, "Person")

    response = client.get(f"{WATCHING}/posters/{MOVIE_ID}")

    assert response.status_code == 502
    assert response.json() == {"detail": "Silo: unauthorized"}
    assert silo.image_calls == []


def test_silo_not_configured_response_has_null_server_and_no_requests(client):
    native, silo, jellyfin = install_fakes(client)
    add_user(client, "Person", silo_user_id=SILO_USER_A, silo_token=PERSON_TOKEN_A)
    login(client, "Person")

    response = client.get(WATCHING)

    assert response.status_code == 200
    assert response.json() == {
        "configured": False,
        "linked": False,
        "reconnect": False,
        "live_unavailable": False,
        "server": None,
        "live": [],
        "resume": [],
    }
    assert native.calls == []
    assert silo.calls == []
    assert jellyfin.calls == []
