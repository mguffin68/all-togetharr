"""Stage 3 B15: setup reply, /auth/me and Silo and Jellyfin sign-in."""

import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import AuthSession, AuthSource, Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth, get_silo_auth
from all_togetharr.platform.auth.sessions import SESSION_COOKIE, create_session
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
SILO_PASSWORD = "silo-secret-password-ABC"
HP_PASSWORD = "jelly-secret-password-DEF"
SILO_TOKEN = "silo-secret-token-XYZ"
HP_TOKEN = "jelly-secret-token-UVW"
SILO_ID = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
OTHER_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
SETUP = "/api/v1/auth/setup"
SILO_SIGNIN = "/api/v1/auth/silo"
HP_SIGNIN = "/api/v1/auth/jellyfin"
ME = "/api/v1/auth/me"
LOGIN = "/api/v1/auth/login"
SILO_URL = "http://silo.test:8098"
HP_URL = "http://jellyfin.test:8096"


class FakeAuth:
    def __init__(
        self,
        user_id=SILO_ID,
        name="Silo Person",
        token=SILO_TOKEN,
        error=None,
        on_call=None,
    ):
        self.user_id = user_id
        self.name = name
        self.token = token
        self.error = error
        self.on_call = on_call
        self.calls = []

    def __call__(self, base_url, username, password):
        self.calls.append((base_url, username, password))
        if self.on_call is not None:
            self.on_call()
        if self.error is not None:
            raise self.error
        return self.user_id, self.name, self.token


def session_factory(client):
    return client.app.state.session_factory


def add_server(
    client,
    kind="jellyfin",
    base_url=HP_URL,
    enabled=True,
    active=True,
):
    with session_factory(client)() as session:
        if active:
            for row in session.scalars(select(MediaServerModel)):
                row.is_active = False
        session.add(
            MediaServerModel(
                kind=kind,
                base_url=base_url,
                api_key_encrypted="fake-key",
                enabled=enabled,
                is_active=active,
                native_url=(SILO_URL.replace("8098", "8090") if kind == "silo" else None),
            )
        )
        session.commit()


def add_user(
    client,
    name="Mike",
    role=Role.ADMIN,
    password=PASSWORD,
    auth_source=AuthSource.LOCAL,
    silo_user_id=None,
    jellyfin_user_id=None,
):
    if auth_source != AuthSource.LOCAL:
        password = None
    with session_factory(client)() as session:
        user = create_user(
            session,
            name,
            role,
            password=password,
            auth_source=auth_source,
            silo_user_id=silo_user_id,
            jellyfin_user_id=jellyfin_user_id,
        )
        session.commit()
        return user.id


def login(client, name="Mike", password=PASSWORD):
    return client.post(LOGIN, json={"name": name, "password": password})


def session_for(client, name):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        token = create_session(session, user)
        session.commit()
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token)


def user_row(client, name):
    with session_factory(client)() as session:
        return session.scalar(select(User).where(User.name == name))


def counts(client):
    with session_factory(client)() as session:
        users = session.scalar(select(func.count()).select_from(User))
        sessions = session.scalar(select(func.count()).select_from(AuthSession))
        return users, sessions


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


def make_client(settings, silo_auth=None, jellyfin_auth=None):
    app = create_app(settings)
    if silo_auth is not None:
        app.dependency_overrides[get_silo_auth] = lambda: silo_auth
    if jellyfin_auth is not None:
        app.dependency_overrides[get_jellyfin_auth] = lambda: jellyfin_auth
    return app


# ---------------------------------------------------------------------------
# GET /auth/setup and GET /auth/me
# ---------------------------------------------------------------------------


def test_setup_no_server_shape_and_no_address(client):
    response = client.get(SETUP)

    assert response.status_code == 200
    data = response.json()
    assert data == {
        "required": True,
        "jellyfin_enabled": False,
        "media_server": None,
    }


def test_setup_reports_active_enabled_jellyfin_only(client):
    add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=True)
    add_server(client, kind="silo", base_url=SILO_URL, enabled=True, active=False)

    data = client.get(SETUP).json()

    assert data["jellyfin_enabled"] is True
    assert data["media_server"] == {"kind": "jellyfin", "name": "Jellyfin"}
    assert "Silo" not in client.get(SETUP).text
    assert SILO_URL not in client.get(SETUP).text
    assert HP_URL not in client.get(SETUP).text


def test_setup_reports_active_enabled_silo_and_hides_inactive_jellyfin(client):
    add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=False)
    add_server(client, kind="silo", base_url=SILO_URL, enabled=True, active=True)

    response = client.get(SETUP)

    data = response.json()
    assert data["jellyfin_enabled"] is False
    assert data["media_server"] == {"kind": "silo", "name": "Silo"}
    assert "Jellyfin" not in response.text
    assert HP_URL not in response.text
    assert SILO_URL not in response.text


@pytest.mark.parametrize("kind", ["jellyfin", "silo"])
def test_setup_active_disabled_server_is_null_and_hides_inactive(client, kind):
    other = "silo" if kind == "jellyfin" else "jellyfin"
    add_server(client, kind=other, base_url="http://other.test", active=False)
    add_server(client, kind=kind, base_url="http://active.test", enabled=False, active=True)

    response = client.get(SETUP)

    data = response.json()
    assert data["jellyfin_enabled"] is False
    assert data["media_server"] is None
    assert "active.test" not in response.text
    assert "other.test" not in response.text
    assert ("Silo" not in response.text) and ("Jellyfin" not in response.text)


def test_me_adds_silo_linked_and_enabled_linkable_servers(client):
    add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=True)
    add_server(client, kind="silo", base_url=SILO_URL, enabled=True, active=False)
    add_user(client, name="Mike", silo_user_id=SILO_ID)
    login(client)

    response = client.get(ME)

    assert response.status_code == 200
    data = response.json()
    assert data["silo_linked"] is True
    assert data["jellyfin_linked"] is False
    assert data["linkable_servers"] == [
        {"kind": "jellyfin", "name": "Jellyfin", "active": True},
        {"kind": "silo", "name": "Silo", "active": False},
    ]
    assert SILO_ID not in response.text
    assert HP_URL not in response.text


def test_me_omits_disabled_servers_from_linkable_servers(client):
    add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=True)
    add_server(client, kind="silo", base_url=SILO_URL, enabled=False, active=False)
    add_user(client, name="Mike")
    login(client)

    data = client.get(ME).json()

    assert data["silo_linked"] is False
    assert data["linkable_servers"] == [
        {"kind": "jellyfin", "name": "Jellyfin", "active": True},
    ]
    assert "Silo" not in client.get(ME).text


# ---------------------------------------------------------------------------
# Silo sign-in
# ---------------------------------------------------------------------------


def test_first_silo_sign_in_creates_requester_and_stores_encrypted_token(settings):
    fake = FakeAuth(user_id=SILO_ID, name="Silo Person", token=SILO_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)

        response = client.post(
            SILO_SIGNIN,
            json={"username": "silo.person@example.com", "password": SILO_PASSWORD},
        )

        assert response.status_code == 200
        assert SESSION_COOKIE in response.cookies
        data = response.json()
        assert data["name"] == "Silo Person"
        assert data["role"] == "requester"
        assert data["auth_source"] == "silo"
        assert data["silo_linked"] is True
        assert data["jellyfin_linked"] is False
        assert SILO_TOKEN not in response.text
        assert SILO_PASSWORD not in response.text
        assert SILO_ID not in response.text

        row = user_row(client, "Silo Person")
        assert row.auth_source is AuthSource.SILO
        assert row.silo_user_id == SILO_ID
        assert row.password_hash is None
        assert row.jellyfin_user_id is None
        assert row.silo_token_encrypted != SILO_TOKEN
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == SILO_TOKEN

    assert fake.calls == [(SILO_URL, "silo.person@example.com", SILO_PASSWORD)]


def test_second_silo_sign_in_reuses_account_and_refreshes_token(settings):
    tokens = iter(["token-one", "token-two"])

    def handler(base_url, username, password):
        call_token = next(tokens)
        handler.calls.append((base_url, username, password))
        return SILO_ID, "Silo Person", call_token

    handler.calls = []
    with TestClient(make_client(settings, silo_auth=handler)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        first = client.post(SILO_SIGNIN, json={"username": "sp", "password": SILO_PASSWORD})
        first_id = first.json()["id"]
        client.cookies.clear()

        second = client.post(SILO_SIGNIN, json={"username": "sp2", "password": SILO_PASSWORD})

        assert second.status_code == 200
        assert second.json()["id"] == first_id
        row = user_row(client, "Silo Person")
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == "token-two"
        assert counts(client) == (1, 2)


def test_silo_sign_in_never_links_by_jellyfin_id_or_looks_up_other_column(settings):
    fake = FakeAuth(user_id=OTHER_ID, name="Fresh Silo", token=SILO_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        jelly = add_user(
            client,
            name="Jelly Owner",
            password=None,
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id=OTHER_ID,
        )

        response = client.post(SILO_SIGNIN, json={"username": "someone", "password": SILO_PASSWORD})

        assert response.status_code == 200
        assert response.json()["id"] != jelly
        with session_factory(client)() as session:
            jelly_user = session.get(User, jelly)
            assert jelly_user.silo_user_id is None
            assert jelly_user.silo_token_encrypted is None
            assert jelly_user.jellyfin_user_id == OTHER_ID
        assert user_row(client, "Fresh Silo").silo_user_id == OTHER_ID


def test_same_id_string_in_both_columns_never_crosses_over(settings):
    silo_fake = FakeAuth(user_id=OTHER_ID, name="Silo Name", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly Name", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        silo_user = add_user(
            client,
            name="Silo Owner",
            password=None,
            auth_source=AuthSource.SILO,
            silo_user_id=OTHER_ID,
        )
        jelly_user = add_user(
            client,
            name="Jelly Owner",
            password=None,
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id=OTHER_ID,
        )

        silo_resp = client.post(SILO_SIGNIN, json={"username": "s", "password": SILO_PASSWORD})
        assert silo_resp.status_code == 200
        assert silo_resp.json()["id"] == silo_user
        client.cookies.clear()

        with session_factory(client)() as session:
            session.query(MediaServerModel).filter_by(kind="silo").update({"is_active": False})
            session.query(MediaServerModel).filter_by(kind="jellyfin").update({"is_active": True})
            session.commit()

        jelly_resp = client.post(HP_SIGNIN, json={"username": "j", "password": HP_PASSWORD})
        assert jelly_resp.status_code == 200
        assert jelly_resp.json()["id"] == jelly_user

        with session_factory(client)() as session:
            silo_row = session.get(User, silo_user)
            jelly_row = session.get(User, jelly_user)
            assert silo_row.silo_token_encrypted is not None
            assert silo_row.jellyfin_token_encrypted is None
            assert jelly_row.jellyfin_token_encrypted is not None
            assert jelly_row.silo_token_encrypted is None


@pytest.mark.parametrize(
    ("existing_name", "auth_source", "role"),
    [
        ("Alice", AuthSource.LOCAL, Role.VIEWER),
        ("Jelly Person", AuthSource.JELLYFIN, Role.REQUESTER),
        ("Root", AuthSource.LOCAL, Role.ADMIN),
    ],
)
def test_silo_name_taken_is_409_and_never_links(settings, existing_name, auth_source, role):
    fake = FakeAuth(user_id=SILO_ID, name=existing_name, token=SILO_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        existing_id = add_user(
            client,
            name=existing_name,
            role=role,
            password=(PASSWORD if auth_source == AuthSource.LOCAL else None),
            auth_source=auth_source,
        )
        before_users, before_sessions = counts(client)

        response = client.post(SILO_SIGNIN, json={"username": "x", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert response.json()["detail"] == (
            f"An account named {existing_name} already exists. Ask an admin."
        )
        assert SESSION_COOKIE not in response.cookies
        assert counts(client) == (before_users, before_sessions)
        with session_factory(client)() as session:
            existing = session.get(User, existing_id)
            assert existing.silo_user_id is None
            assert existing.silo_token_encrypted is None


@pytest.mark.parametrize("name", ["alice", "  ALICE  "])
def test_silo_name_taken_ignores_case_and_spaces(settings, name):
    fake = FakeAuth(user_id=SILO_ID, name=name)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Alice", role=Role.MANAGER)

        response = client.post(SILO_SIGNIN, json={"username": "x", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert counts(client)[0] == 1


def test_silo_and_jellyfin_sign_in_body_limits_match(settings):
    silo_fake = FakeAuth()
    jelly_fake = FakeAuth(user_id=SILO_ID, name="Jelly", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        bad_bodies = [
            {"username": "", "password": "x"},
            {"username": "x" * 101, "password": "x"},
            {"username": "x", "password": "x" * 1001},
            {"username": 5, "password": "x"},
            {"password": "x"},
        ]
        for body in bad_bodies:
            assert client.post(SILO_SIGNIN, json=body).status_code == 422
            assert client.post(HP_SIGNIN, json=body).status_code == 422
        assert silo_fake.calls == []
        assert jelly_fake.calls == []


# ---------------------------------------------------------------------------
# Both sign-in routes only work for the active, enabled server
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("active_kind", "active_enabled", "route", "fake_attr", "detail"),
    [
        ("silo", True, HP_SIGNIN, "jellyfin", "Jellyfin sign-in isn't available."),
        ("jellyfin", True, SILO_SIGNIN, "silo", "Silo sign-in isn't available."),
        ("jellyfin", False, HP_SIGNIN, "jellyfin", "Jellyfin sign-in isn't available."),
        ("silo", False, SILO_SIGNIN, "silo", "Silo sign-in isn't available."),
    ],
)
def test_sign_in_refused_without_active_enabled_own_server_and_no_password_sent(
    settings, active_kind, active_enabled, route, fake_attr, detail
):
    silo_fake = FakeAuth(name="New Silo")
    jelly_fake = FakeAuth(name="New Jelly", token=HP_TOKEN)
    app = make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)
    with TestClient(app) as client:
        add_server(
            client,
            kind=active_kind,
            base_url=(SILO_URL if active_kind == "silo" else HP_URL),
            enabled=active_enabled,
            active=True,
        )
        if active_kind == "silo":
            add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=False)
        else:
            add_server(client, kind="silo", base_url=SILO_URL, enabled=True, active=False)

        response = client.post(route, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 404
        assert response.json()["detail"] == detail
        assert SESSION_COOKIE not in response.cookies
        assert silo_fake.calls == []
        assert jelly_fake.calls == []
        assert counts(client) == (0, 0)


@pytest.mark.parametrize("route", [SILO_SIGNIN, HP_SIGNIN])
def test_sign_in_with_no_saved_server_is_404_and_sends_no_password(settings, route):
    silo_fake = FakeAuth()
    jelly_fake = FakeAuth()
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        response = client.post(route, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 404
        assert silo_fake.calls == []
        assert jelly_fake.calls == []
        assert counts(client) == (0, 0)


# ---------------------------------------------------------------------------
# Error mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "status", "detail"),
    [
        ("unauthorized", 401, "Invalid name or password"),
        (
            "login_rejected",
            400,
            "Silo rejected these sign-in details. Check the name, password and profile.",
        ),
        ("rate_limited", 429, "Silo is limiting sign-ins. Wait a moment and try again."),
        ("unreachable", 502, "Couldn't reach Silo."),
        ("bad_response", 502, "Silo sent an unexpected response."),
        ("not_silo", 502, "Silo sent an unexpected response."),
    ],
)
def test_silo_sign_in_error_mapping(settings, kind, status, detail):
    fake = FakeAuth(error=JellyfinError(kind))
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)

        response = client.post(SILO_SIGNIN, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == status
        assert response.json()["detail"] == detail
        assert SESSION_COOKIE not in response.cookies
        assert counts(client) == (0, 0)


@pytest.mark.parametrize(
    ("kind", "status", "detail"),
    [
        ("unauthorized", 401, "Invalid name or password"),
        ("unreachable", 502, "Couldn't reach Jellyfin."),
        ("bad_response", 502, "Jellyfin sent an unexpected response."),
    ],
)
def test_jellyfin_sign_in_messages_stay(settings, kind, status, detail):
    fake = FakeAuth(error=JellyfinError(kind))
    with TestClient(make_client(settings, jellyfin_auth=fake)) as client:
        add_server(client, kind="jellyfin", base_url=HP_URL, active=True)

        response = client.post(HP_SIGNIN, json={"username": "person", "password": HP_PASSWORD})

        assert response.status_code == status
        assert response.json()["detail"] == detail
        assert counts(client) == (0, 0)


# ---------------------------------------------------------------------------
# Write lock and active server recheck after sign-in
# ---------------------------------------------------------------------------


def test_silo_sign_in_switch_mid_request_409_creates_nothing(settings):
    def switch():
        direct_sql(
            client_ref[0],
            "UPDATE media_servers SET is_active = 0 WHERE kind = 'silo'",
        )
        direct_sql(
            client_ref[0],
            "UPDATE media_servers SET is_active = 1 WHERE kind = 'jellyfin'",
        )

    client_ref = []
    fake = FakeAuth(user_id=SILO_ID, name="New Silo", on_call=switch)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)

        response = client.post(SILO_SIGNIN, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert SESSION_COOKIE not in response.cookies
        assert counts(client) == (0, 0)
        assert user_row(client, "New Silo") is None


def test_silo_sign_in_address_change_mid_request_409_stores_nothing(settings):
    def change_address():
        direct_sql(
            client_ref[0],
            "UPDATE media_servers SET base_url = 'http://new-silo.test:8098' WHERE kind = 'silo'",
        )

    client_ref = []
    fake = FakeAuth(user_id=SILO_ID, name="New Silo", token="new-token", on_call=change_address)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=True)

        response = client.post(SILO_SIGNIN, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert SESSION_COOKIE not in response.cookies
        assert counts(client) == (0, 0)
        assert user_row(client, "New Silo") is None


def test_existing_silo_user_token_not_stored_after_address_change(settings):
    def change_address():
        direct_sql(
            client_ref[0],
            "UPDATE media_servers SET base_url = 'http://new-silo.test:8098' WHERE kind = 'silo'",
        )

    client_ref = []
    fake = FakeAuth(user_id=SILO_ID, name="Silo Person", token="new-token", on_call=change_address)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(
            client,
            name="Silo Person",
            password=None,
            auth_source=AuthSource.SILO,
            silo_user_id=SILO_ID,
        )
        with session_factory(client)() as session:
            row = session.scalar(select(User).where(User.name == "Silo Person"))
            row.silo_token_encrypted = client.app.state.secret_box.encrypt("old-token")
            session.commit()

        response = client.post(SILO_SIGNIN, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert counts(client) == (1, 0)
        row = user_row(client, "Silo Person")
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == "old-token"


def test_silo_sign_in_disabled_mid_request_409(settings):
    def disable():
        direct_sql(
            client_ref[0],
            "UPDATE media_servers SET enabled = 0 WHERE kind = 'silo'",
        )

    client_ref = []
    fake = FakeAuth(user_id=SILO_ID, name="New Silo", on_call=disable)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=True)

        response = client.post(SILO_SIGNIN, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert counts(client) == (0, 0)
        assert SESSION_COOKIE not in response.cookies


@pytest.mark.parametrize(
    "change_sql",
    [
        "UPDATE media_servers SET enabled = 0 WHERE kind = 'jellyfin'",
        "UPDATE media_servers SET base_url = 'http://new-jf.test:8096' WHERE kind = 'jellyfin'",
        "UPDATE media_servers SET is_active = 0 WHERE kind = 'jellyfin'",
    ],
)
def test_jellyfin_sign_in_rechecked_under_lock(settings, change_sql):
    def change():
        direct_sql(client_ref[0], change_sql)

    client_ref = []
    fake = FakeAuth(user_id=OTHER_ID, name="New Jelly", token=HP_TOKEN, on_call=change)
    with TestClient(make_client(settings, jellyfin_auth=fake)) as client:
        client_ref.append(client)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=True)

        response = client.post(HP_SIGNIN, json={"username": "person", "password": HP_PASSWORD})

        assert response.status_code == 409
        assert counts(client) == (0, 0)
        assert SESSION_COOKIE not in response.cookies


# ---------------------------------------------------------------------------
# Secrets absent from responses and logs
# ---------------------------------------------------------------------------


def test_tokens_and_passwords_never_in_responses_or_logs(settings, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    silo_fake = FakeAuth(user_id=SILO_ID, name="Silo Person", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly Person", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        responses = [
            client.get(SETUP),
            client.get(ME),
            client.post(
                SILO_SIGNIN,
                json={"username": "person", "password": SILO_PASSWORD},
            ),
            client.get(ME),
        ]
        silo_fake.error = JellyfinError("unauthorized")
        responses.append(
            client.post(
                SILO_SIGNIN,
                json={"username": "person", "password": SILO_PASSWORD},
            )
        )
        silo_fake.error = JellyfinError("unreachable")
        responses.append(
            client.post(
                SILO_SIGNIN,
                json={"username": "person", "password": SILO_PASSWORD},
            )
        )

        with session_factory(client)() as session:
            session.query(MediaServerModel).filter_by(kind="silo").update({"is_active": False})
            session.query(MediaServerModel).filter_by(kind="jellyfin").update({"is_active": True})
            session.commit()
        responses.append(
            client.post(HP_SIGNIN, json={"username": "person", "password": HP_PASSWORD})
        )

        for response in responses:
            for secret in (SILO_TOKEN, HP_TOKEN, SILO_PASSWORD, HP_PASSWORD):
                assert secret not in response.text
        for secret in (SILO_TOKEN, HP_TOKEN, SILO_PASSWORD, HP_PASSWORD):
            assert secret not in caplog.text


def test_silo_sign_in_uses_authenticate_silo_with_mock_transport(settings):
    import httpx

    from all_togetharr.media_server import silo as silo_mod
    from all_togetharr.platform.settings import Settings

    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, request.url.path, request.content))
        return httpx.Response(
            200,
            json={
                "User": {"Id": SILO_ID, "Name": "Mock Silo"},
                "AccessToken": "mock-token",
            },
        )

    app = create_app(Settings(config_dir=settings.config_dir, data_dir=settings.data_dir))
    app.dependency_overrides[get_silo_auth] = lambda: (
        lambda base_url, username, password: silo_mod.authenticate_silo(
            base_url,
            username,
            password,
            transport=httpx.MockTransport(handler),
        )
    )
    with TestClient(app) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        response = client.post(
            SILO_SIGNIN,
            json={"username": "mock", "password": SILO_PASSWORD},
        )
        assert response.status_code == 200
        assert response.json()["name"] == "Mock Silo"
    assert captured[0][0] == "POST"
    assert captured[0][1] == "/Users/AuthenticateByName"
