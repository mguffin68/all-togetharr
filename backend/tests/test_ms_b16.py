"""Stage 3 B16: link and unlink Jellyfin and Silo accounts."""

import logging
import sqlite3
import threading

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from all_togetharr.main import create_app
from all_togetharr.media_server import silo as silo_mod
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth import linking as linking_mod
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
SILO_URL = "http://silo.test:8098"
HP_URL = "http://jellyfin.test:8096"
SILO_LINK = "/api/v1/auth/me/silo-link"
HP_LINK = "/api/v1/auth/me/jellyfin-link"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"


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


@pytest.fixture(autouse=True)
def sign_out_calls(monkeypatch):
    calls = []

    def fake_sign_out(base_url, token):
        calls.append((base_url, token))
        return True

    monkeypatch.setattr(linking_mod, "sign_out_silo", fake_sign_out)
    return calls


def session_factory(client):
    return client.app.state.session_factory


def add_server(client, kind="silo", base_url=SILO_URL, enabled=True, active=True):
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
    role=Role.REQUESTER,
    password=PASSWORD,
    auth_source=AuthSource.LOCAL,
    silo_user_id=None,
    jellyfin_user_id=None,
    silo_token=None,
    jellyfin_token=None,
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
        if silo_token is not None:
            user.silo_token_encrypted = client.app.state.secret_box.encrypt(silo_token)
        if jellyfin_token is not None:
            user.jellyfin_token_encrypted = client.app.state.secret_box.encrypt(jellyfin_token)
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
    return token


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
# POST links use their own saved, enabled server and never create accounts
# ---------------------------------------------------------------------------


def test_silo_link_with_inactive_silo_saves_link_and_token_only(settings):
    fake = FakeAuth(user_id=SILO_ID, name="Silo Person", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
        add_server(client, kind="silo", base_url=SILO_URL, active=False)
        add_user(client, name="Mike")
        login(client)
        before_counts = counts(client)

        response = client.post(
            SILO_LINK,
            json={"username": "silo.person", "password": SILO_PASSWORD},
        )

        assert response.status_code == 200
        data = response.json()
        assert data["silo_linked"] is True
        assert data["jellyfin_linked"] is False
        assert SILO_ID not in response.text
        assert SILO_TOKEN not in response.text
        assert SILO_PASSWORD not in response.text
        assert "set-cookie" not in response.headers
        assert counts(client) == before_counts

        row = user_row(client, "Mike")
        assert row.silo_user_id == SILO_ID
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == SILO_TOKEN
        assert row.jellyfin_user_id is None

    assert fake.calls == [(SILO_URL, "silo.person", SILO_PASSWORD)]
    assert jelly_fake.calls == []


def test_jellyfin_link_with_inactive_jellyfin_uses_only_its_address(settings):
    silo_fake = FakeAuth(user_id=SILO_ID, name="Silo Person", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jellyfin Person", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        add_user(client, name="Mike")
        login(client)
        before_counts = counts(client)

        response = client.post(
            HP_LINK,
            json={"username": "jelly.person", "password": HP_PASSWORD},
        )

        assert response.status_code == 200
        assert response.json()["jellyfin_linked"] is True
        assert response.json()["silo_linked"] is False
        assert HP_TOKEN not in response.text
        assert HP_PASSWORD not in response.text
        assert "set-cookie" not in response.headers
        assert counts(client) == before_counts
        row = user_row(client, "Mike")
        assert row.jellyfin_user_id == OTHER_ID
        assert client.app.state.secret_box.decrypt(row.jellyfin_token_encrypted) == HP_TOKEN

    assert jelly_fake.calls == [(HP_URL, "jelly.person", HP_PASSWORD)]
    assert silo_fake.calls == []


@pytest.mark.parametrize(
    ("kind", "route", "detail"),
    [
        ("silo", SILO_LINK, "Silo isn't set up."),
        ("jellyfin", HP_LINK, "Jellyfin isn't set up."),
    ],
)
def test_link_refused_when_own_server_missing_or_disabled_no_password_sent(
    settings, kind, route, detail
):
    silo_fake = FakeAuth()
    jelly_fake = FakeAuth(user_id=OTHER_ID)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        active_kind = "jellyfin" if kind == "silo" else "silo"
        add_server(
            client,
            kind=active_kind,
            base_url=(HP_URL if active_kind == "jellyfin" else SILO_URL),
            active=True,
        )
        add_user(client, name="Mike")
        login(client)

        # The other server saved and enabled must not stand in.
        add_server(
            client,
            kind=kind,
            base_url=(SILO_URL if kind == "silo" else HP_URL),
            enabled=False,
            active=False,
        )
        disabled = client.post(route, json={"username": "person", "password": SILO_PASSWORD})
        assert disabled.status_code == 404
        assert disabled.json()["detail"] == detail

        with session_factory(client)() as session:
            session.query(MediaServerModel).filter_by(kind=kind).delete()
            session.commit()
        missing = client.post(route, json={"username": "person", "password": SILO_PASSWORD})
        assert missing.status_code == 404
        assert missing.json()["detail"] == detail
        assert silo_fake.calls == []
        assert jelly_fake.calls == []
        row = user_row(client, "Mike")
        assert row.silo_user_id is None
        assert row.jellyfin_user_id is None


@pytest.mark.parametrize(
    ("kind", "status", "detail"),
    [
        ("unauthorized", 401, "Invalid name or password"),
        (
            "login_rejected",
            400,
            "Silo rejected these sign-in details. Check the name, password and profile.",
        ),
        (
            "rate_limited",
            429,
            "Silo is limiting sign-ins. Wait a moment and try again.",
        ),
        ("unreachable", 502, "Couldn't reach Silo."),
        ("bad_response", 502, "Silo sent an unexpected response."),
    ],
)
def test_silo_link_error_mapping_changes_nothing(settings, kind, status, detail):
    fake = FakeAuth(error=JellyfinError(kind))
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Mike")
        login(client)

        response = client.post(
            SILO_LINK,
            json={"username": "person", "password": SILO_PASSWORD},
        )

        assert response.status_code == status
        assert response.json()["detail"] == detail
        row = user_row(client, "Mike")
        assert row.silo_user_id is None
        assert row.silo_token_encrypted is None


# ---------------------------------------------------------------------------
# Recheck own saved server under the write lock before saving
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "route", "sql", "fake_token"),
    [
        (
            "silo",
            SILO_LINK,
            "UPDATE media_servers SET base_url = 'http://new-silo.test:8098' WHERE kind = 'silo'",
            SILO_TOKEN,
        ),
        (
            "silo",
            SILO_LINK,
            "UPDATE media_servers SET enabled = 0 WHERE kind = 'silo'",
            SILO_TOKEN,
        ),
        (
            "jellyfin",
            HP_LINK,
            "UPDATE media_servers SET base_url = 'http://new-jf.test:8096' WHERE kind = 'jellyfin'",
            HP_TOKEN,
        ),
        (
            "jellyfin",
            HP_LINK,
            "UPDATE media_servers SET enabled = 0 WHERE kind = 'jellyfin'",
            HP_TOKEN,
        ),
    ],
)
def test_link_rechecks_own_server_under_lock_and_saves_nothing(
    settings, kind, route, sql, fake_token
):
    silo_fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly", token=HP_TOKEN)

    def edit():
        direct_sql(client_ref[0], sql)

    if kind == "silo":
        silo_fake.on_call = edit
    else:
        jelly_fake.on_call = edit

    client_ref = []
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=(kind == "silo"))
        add_server(
            client,
            kind="jellyfin",
            base_url=HP_URL,
            active=(kind == "jellyfin"),
        )
        add_user(client, name="Mike")
        login(client)

        response = client.post(route, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 409
        row = user_row(client, "Mike")
        assert row.silo_user_id is None
        assert row.silo_token_encrypted is None
        assert row.jellyfin_user_id is None
        assert row.jellyfin_token_encrypted is None


@pytest.mark.parametrize(
    ("kind", "route", "fake_token"),
    [("silo", SILO_LINK, SILO_TOKEN), ("jellyfin", HP_LINK, HP_TOKEN)],
)
def test_active_switch_during_link_does_not_block_own_saved_server(
    settings, kind, route, fake_token
):
    def switch():
        if kind == "silo":
            direct_sql(
                client_ref[0],
                "UPDATE media_servers SET is_active = 0 WHERE kind = 'silo'",
            )
            direct_sql(
                client_ref[0],
                "UPDATE media_servers SET is_active = 1 WHERE kind = 'jellyfin'",
            )
        else:
            direct_sql(
                client_ref[0],
                "UPDATE media_servers SET is_active = 0 WHERE kind = 'jellyfin'",
            )
            direct_sql(
                client_ref[0],
                "UPDATE media_servers SET is_active = 1 WHERE kind = 'silo'",
            )

    silo_fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly", token=HP_TOKEN)
    if kind == "silo":
        silo_fake.on_call = switch
    else:
        jelly_fake.on_call = switch

    client_ref = []
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=(kind == "silo"))
        add_server(
            client,
            kind="jellyfin",
            base_url=HP_URL,
            active=(kind == "jellyfin"),
        )
        add_user(client, name="Mike")
        login(client)

        response = client.post(route, json={"username": "person", "password": SILO_PASSWORD})

        assert response.status_code == 200
        row = user_row(client, "Mike")
        if kind == "silo":
            assert row.silo_user_id == SILO_ID
            assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == SILO_TOKEN
        else:
            assert row.jellyfin_user_id == OTHER_ID
            assert client.app.state.secret_box.decrypt(row.jellyfin_token_encrypted) == HP_TOKEN


# ---------------------------------------------------------------------------
# One Silo user cannot be linked to two accounts
# ---------------------------------------------------------------------------


def test_same_silo_user_cannot_be_linked_to_second_account(settings):
    fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Alice")
        add_user(client, name="Bob")
        login(client, name="Alice")
        assert (
            client.post(SILO_LINK, json={"username": "s", "password": SILO_PASSWORD}).status_code
            == 200
        )
        client.cookies.clear()
        login(client, name="Bob")

        response = client.post(SILO_LINK, json={"username": "s", "password": SILO_PASSWORD})

        assert response.status_code == 409
        assert response.json()["detail"] == ("Another account is already linked to that Silo user.")
        bob = user_row(client, "Bob")
        assert bob.silo_user_id is None
        assert bob.silo_token_encrypted is None
        alice = user_row(client, "Alice")
        assert client.app.state.secret_box.decrypt(alice.silo_token_encrypted) == SILO_TOKEN


def test_two_accounts_racing_for_same_silo_user_one_wins_one_409(settings):
    barrier = threading.Barrier(2, timeout=10)
    fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    fake.on_call = barrier.wait

    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Alice")
        add_user(client, name="Bob")
        token_a = session_for(client, "Alice")
        token_b = session_for(client, "Bob")
        client.cookies.clear()
        results = {}

        def link(name, token):
            results[name] = client.post(
                SILO_LINK,
                json={"username": name, "password": SILO_PASSWORD},
                headers={"cookie": f"{SESSION_COOKIE}={token}"},
            )

        threads = [
            threading.Thread(target=link, args=("Alice", token_a)),
            threading.Thread(target=link, args=("Bob", token_b)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        assert sorted(resp.status_code for resp in results.values()) == [200, 409]
        with session_factory(client)() as session:
            linked = session.scalars(select(User).where(User.silo_user_id == SILO_ID)).all()
            assert len(linked) == 1
            assert linked[0].name in ("Alice", "Bob")
            assert linked[0].silo_token_encrypted is not None


def test_link_duplicate_unique_violation_maps_to_409(settings, monkeypatch):
    from all_togetharr.platform.auth import routes as routes_mod

    fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Alice")
        add_user(client, name="Bob")
        login(client, name="Alice")
        assert (
            client.post(SILO_LINK, json={"username": "s", "password": SILO_PASSWORD}).status_code
            == 200
        )
        client.cookies.clear()
        login(client, name="Bob")
        real_select = routes_mod.select

        def miss_duplicate(*args, **kwargs):
            query = real_select(*args, **kwargs)
            if args and args[0] is User:
                return query.where(User.id == -1)
            return query

        monkeypatch.setattr(routes_mod, "select", miss_duplicate)
        response = client.post(SILO_LINK, json={"username": "s", "password": SILO_PASSWORD})
        assert response.status_code == 409
        assert response.json()["detail"] == ("Another account is already linked to that Silo user.")


# ---------------------------------------------------------------------------
# Refusal rules for the person
# ---------------------------------------------------------------------------


def test_silo_auth_source_cannot_unlink_or_replace_silo_link(settings):
    fake = FakeAuth(user_id=OTHER_ID, name="Other Silo", token="new-token")
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(
            client,
            name="Silo User",
            password=None,
            auth_source=AuthSource.SILO,
            silo_user_id=SILO_ID,
            silo_token=SILO_TOKEN,
        )
        session_for(client, "Silo User")

        delete = client.delete(SILO_LINK)
        assert delete.status_code == 409
        assert delete.json()["detail"] == (
            "This account signs in with Silo; its link can't change."
        )

        post = client.post(SILO_LINK, json={"username": "other", "password": SILO_PASSWORD})
        assert post.status_code == 409
        assert post.json()["detail"] == ("This account signs in with Silo; its link can't change.")

        row = user_row(client, "Silo User")
        assert row.silo_user_id == SILO_ID
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == SILO_TOKEN


def test_jellyfin_auth_source_cannot_unlink_or_replace_jellyfin_link(settings):
    fake = FakeAuth(user_id=OTHER_ID, name="Other Jelly", token="new-token")
    with TestClient(make_client(settings, jellyfin_auth=fake)) as client:
        add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
        add_user(
            client,
            name="Jelly User",
            password=None,
            auth_source=AuthSource.JELLYFIN,
            jellyfin_user_id=SILO_ID,
            jellyfin_token=HP_TOKEN,
        )
        session_for(client, "Jelly User")

        delete = client.delete(HP_LINK)
        assert delete.status_code == 409
        assert delete.json()["detail"] == (
            "This account signs in with Jellyfin; its link can't change."
        )

        post = client.post(HP_LINK, json={"username": "other", "password": HP_PASSWORD})
        assert post.status_code == 409
        assert post.json()["detail"] == (
            "This account signs in with Jellyfin; its link can't change."
        )
        row = user_row(client, "Jelly User")
        assert row.jellyfin_user_id == SILO_ID
        assert client.app.state.secret_box.decrypt(row.jellyfin_token_encrypted) == HP_TOKEN


@pytest.mark.parametrize(
    ("kind", "link", "token_col", "id_col", "token"),
    [
        ("silo", SILO_LINK, "silo_token_encrypted", "silo_user_id", SILO_TOKEN),
        (
            "jellyfin",
            HP_LINK,
            "jellyfin_token_encrypted",
            "jellyfin_user_id",
            HP_TOKEN,
        ),
    ],
)
def test_no_password_active_server_link_cannot_be_removed_or_replaced(
    settings, kind, link, token_col, id_col, token
):
    if kind == "silo":
        fake = FakeAuth(user_id=OTHER_ID, name="Other", token="new-token")
        jelly_fake = None
    else:
        fake = FakeAuth(user_id=OTHER_ID, name="Other", token="new-token")
        jelly_fake = fake
        fake = None
    with TestClient(make_client(settings, silo_auth=fake, jellyfin_auth=jelly_fake)) as client:
        url = SILO_URL if kind == "silo" else HP_URL
        add_server(client, kind=kind, base_url=url, active=True)
        add_user(
            client,
            name="Person",
            password=None,
            auth_source=AuthSource.OIDC,
            **{id_col: SILO_ID},
        )
        with session_factory(client)() as session:
            row = session.scalar(select(User).where(User.name == "Person"))
            setattr(row, token_col, client.app.state.secret_box.encrypt(token))
            session.commit()
        session_for(client, "Person")

        details = (
            "This account has no password here; its link to the active Silo "
            "server can't be removed or replaced.",
            "This account has no password here; its link to the active Jellyfin "
            "server can't be removed or replaced.",
        )
        expected = details[0 if kind == "silo" else 1]

        delete = client.delete(link)
        assert delete.status_code == 409
        assert delete.json()["detail"] == expected

        post = client.post(link, json={"username": "other", "password": SILO_PASSWORD})
        assert post.status_code == 409
        assert post.json()["detail"] == expected

        row = user_row(client, "Person")
        assert getattr(row, id_col) == SILO_ID
        assert client.app.state.secret_box.decrypt(getattr(row, token_col)) == token


@pytest.mark.parametrize(
    ("kind", "id_col", "link"),
    [
        ("silo", "silo_user_id", SILO_LINK),
        ("jellyfin", "jellyfin_user_id", HP_LINK),
    ],
)
def test_no_password_inactive_server_link_can_be_removed(settings, kind, id_col, link):
    # Make the other server active.
    active_kind = "jellyfin" if kind == "silo" else "silo"
    with TestClient(make_client(settings)) as client:
        add_server(
            client,
            kind=kind,
            base_url=(SILO_URL if kind == "silo" else HP_URL),
            active=False,
        )
        add_server(
            client,
            kind=active_kind,
            base_url=(HP_URL if kind == "silo" else SILO_URL),
            active=True,
        )
        add_user(
            client,
            name="Person",
            password=None,
            auth_source=AuthSource.OIDC,
            **{id_col: SILO_ID},
        )
        session_for(client, "Person")

        response = client.delete(link)

        assert response.status_code == 200
        row = user_row(client, "Person")
        assert getattr(row, id_col) is None


def test_local_account_with_password_may_unlink_either_server(settings):
    with TestClient(make_client(settings)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        add_user(
            client,
            name="Mike",
            silo_user_id=SILO_ID,
            jellyfin_user_id=OTHER_ID,
            silo_token=SILO_TOKEN,
            jellyfin_token=HP_TOKEN,
        )
        login(client)

        silo_delete = client.delete(SILO_LINK)
        assert silo_delete.status_code == 200
        assert silo_delete.json()["silo_linked"] is False
        assert silo_delete.json()["jellyfin_linked"] is True
        row = user_row(client, "Mike")
        assert row.silo_user_id is None
        assert row.silo_token_encrypted is None
        assert row.jellyfin_user_id == OTHER_ID

        jelly_delete = client.delete(HP_LINK)
        assert jelly_delete.status_code == 200
        assert jelly_delete.json()["jellyfin_linked"] is False
        row = user_row(client, "Mike")
        assert row.jellyfin_user_id is None
        assert row.jellyfin_token_encrypted is None


def test_silo_sign_in_user_may_relink_same_silo_id(settings):
    fake = FakeAuth(user_id=SILO_ID, name="Silo", token="fresh-token")
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(
            client,
            name="Silo User",
            password=None,
            auth_source=AuthSource.SILO,
            silo_user_id=SILO_ID,
            silo_token="old-token",
        )
        session_for(client, "Silo User")

        response = client.post(SILO_LINK, json={"username": "silo", "password": SILO_PASSWORD})

        assert response.status_code == 200
        row = user_row(client, "Silo User")
        assert row.silo_user_id == SILO_ID
        assert client.app.state.secret_box.decrypt(row.silo_token_encrypted) == ("fresh-token")


# ---------------------------------------------------------------------------
# Silo sign-out after unlink
# ---------------------------------------------------------------------------


def test_silo_unlink_signs_out_token_after_commit(settings, monkeypatch):
    calls = []
    seen_states = []

    def fake_sign_out(base_url, token):
        calls.append((base_url, token))
        with session_factory(client_ref[0])() as session:
            user = session.scalar(select(User).where(User.name == "Mike"))
            seen_states.append((user.silo_user_id, user.silo_token_encrypted))
        return True

    monkeypatch.setattr(linking_mod, "sign_out_silo", fake_sign_out)
    client_ref = []
    with TestClient(make_client(settings)) as client:
        client_ref.append(client)
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(
            client,
            name="Mike",
            silo_user_id=SILO_ID,
            silo_token=SILO_TOKEN,
        )
        login(client)

        response = client.delete(SILO_LINK)

        assert response.status_code == 200
        assert calls == [(SILO_URL, SILO_TOKEN)]
        assert seen_states == [(None, None)]
        assert SILO_TOKEN not in response.text


def test_silo_unlink_sign_out_failure_is_ignored_and_not_logged(settings, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    real_sign_out = silo_mod.sign_out_silo
    calls = []

    def failing_sign_out(base_url, token):
        transport = httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError(f"connect failed for {token}"))
        )
        calls.append(base_url)
        return real_sign_out(base_url, token, transport=transport)

    monkeypatch.setattr(linking_mod, "sign_out_silo", failing_sign_out)
    with TestClient(make_client(settings)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(
            client,
            name="Mike",
            silo_user_id=SILO_ID,
            silo_token=SILO_TOKEN,
        )
        login(client)

        response = client.delete(SILO_LINK)

        assert response.status_code == 200
        row = user_row(client, "Mike")
        assert row.silo_user_id is None
        assert row.silo_token_encrypted is None
        assert calls == [SILO_URL]
        assert SILO_TOKEN not in response.text
        assert SILO_TOKEN not in caplog.text


def test_silo_unlink_ignores_undecryptable_token_and_does_not_log(settings, sign_out_calls, caplog):
    caplog.set_level(logging.DEBUG)
    with TestClient(make_client(settings)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_user(client, name="Mike", silo_user_id=SILO_ID)
        with session_factory(client)() as session:
            row = session.scalar(select(User).where(User.name == "Mike"))
            row.silo_token_encrypted = "not-a-valid-cipher-token-secret"
            session.commit()
        login(client)

        response = client.delete(SILO_LINK)

        assert response.status_code == 200
        assert sign_out_calls == []
        assert "not-a-valid-cipher-token-secret" not in caplog.text


def test_sign_out_silo_posts_logout_with_token_auth_header(caplog):
    caplog.set_level(logging.DEBUG)
    seen = []
    token = "secret-silo-token-for-header"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    ok = silo_mod.sign_out_silo(SILO_URL, token, transport=httpx.MockTransport(handler))

    assert ok is True
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/Sessions/Logout"
    assert token in request.headers["authorization"]
    assert token not in caplog.text
    assert silo_mod.SIGN_OUT_TIMEOUT <= 5.0


@pytest.mark.parametrize(
    "handler",
    [
        lambda request: httpx.Response(500),
        lambda request: (_ for _ in ()).throw(
            httpx.ConnectError("failed with secret-silo-token-in-error")
        ),
    ],
)
def test_sign_out_silo_failure_returns_false_and_never_logs_token(caplog, handler):
    caplog.set_level(logging.DEBUG)
    token = "secret-silo-token-in-error"

    result = silo_mod.sign_out_silo(SILO_URL, token, transport=httpx.MockTransport(handler))

    assert result is False
    assert token not in caplog.text


# ---------------------------------------------------------------------------
# Anonymous access, body limits and secrets
# ---------------------------------------------------------------------------


def test_silo_link_anonymous_401_and_body_limits(settings):
    fake = FakeAuth()
    with TestClient(make_client(settings, silo_auth=fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        assert (
            client.post(SILO_LINK, json={"username": "x", "password": SILO_PASSWORD}).status_code
            == 401
        )
        assert client.delete(SILO_LINK).status_code == 401
        add_user(client, name="Mike")
        login(client)
        assert (
            client.post(SILO_LINK, json={"username": "x" * 101, "password": "x"}).status_code == 422
        )
        assert (
            client.post(SILO_LINK, json={"username": "x", "password": "x" * 1001}).status_code
            == 422
        )
        assert fake.calls == []


def test_tokens_and_passwords_never_in_link_responses_or_logs(settings, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    silo_fake = FakeAuth(user_id=SILO_ID, name="Silo", token=SILO_TOKEN)
    jelly_fake = FakeAuth(user_id=OTHER_ID, name="Jelly", token=HP_TOKEN)
    with TestClient(make_client(settings, silo_auth=silo_fake, jellyfin_auth=jelly_fake)) as client:
        add_server(client, kind="silo", base_url=SILO_URL, active=True)
        add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
        add_user(client, name="Mike")
        login(client)
        responses = [
            client.post(
                SILO_LINK,
                json={"username": "silo", "password": SILO_PASSWORD},
            ),
            client.get(ME),
            client.post(
                HP_LINK,
                json={"username": "jelly", "password": HP_PASSWORD},
            ),
            client.get(ME),
            client.delete(HP_LINK),
            client.delete(SILO_LINK),
        ]
        for response in responses:
            for secret in (
                SILO_TOKEN,
                HP_TOKEN,
                SILO_PASSWORD,
                HP_PASSWORD,
                SILO_ID,
                OTHER_ID,
            ):
                assert secret not in response.text
        for secret in (
            SILO_TOKEN,
            HP_TOKEN,
            SILO_PASSWORD,
            HP_PASSWORD,
            SILO_ID,
            OTHER_ID,
        ):
            assert secret not in caplog.text


# ---------------------------------------------------------------------------
# Active-server switch just before the unlink takes the write lock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "link", "id_col", "token_col", "token", "name"),
    [
        ("silo", SILO_LINK, "silo_user_id", "silo_token_encrypted", SILO_TOKEN, "Silo"),
        (
            "jellyfin",
            HP_LINK,
            "jellyfin_user_id",
            "jellyfin_token_encrypted",
            HP_TOKEN,
            "Jellyfin",
        ),
    ],
)
def test_unlink_uses_write_lock_and_refuses_switch_committed_just_before_lock(
    settings, monkeypatch, kind, link, id_col, token_col, token, name
):
    from all_togetharr.platform.auth import routes as auth_routes

    real_acquire = auth_routes.acquire_sqlite_write_lock

    def switch_then_lock(db):
        with session_factory(client_ref[0])() as session:
            rows = list(session.scalars(select(MediaServerModel)))
            for row in rows:
                row.is_active = False
            session.flush()
            for row in rows:
                row.is_active = row.kind == kind
            session.commit()
        real_acquire(db)

    monkeypatch.setattr(auth_routes, "acquire_sqlite_write_lock", switch_then_lock)
    other_kind = "jellyfin" if kind == "silo" else "silo"
    client_ref = []
    with TestClient(make_client(settings)) as client:
        client_ref.append(client)
        add_server(
            client,
            kind=kind,
            base_url=(SILO_URL if kind == "silo" else HP_URL),
            active=False,
        )
        add_server(
            client,
            kind=other_kind,
            base_url=(HP_URL if kind == "silo" else SILO_URL),
            active=True,
        )
        add_user(
            client,
            name="Person",
            password=None,
            auth_source=AuthSource.OIDC,
            silo_token=(token if kind == "silo" else None),
            jellyfin_token=(token if kind == "jellyfin" else None),
            **{id_col: SILO_ID},
        )
        session_for(client, "Person")

        response = client.delete(link)

        assert response.status_code == 409
        assert response.json()["detail"] == (
            f"This account has no password here; its link to the active {name} "
            "server can't be removed or replaced."
        )
        row = user_row(client, "Person")
        assert getattr(row, id_col) == SILO_ID
        assert client.app.state.secret_box.decrypt(getattr(row, token_col)) == token
