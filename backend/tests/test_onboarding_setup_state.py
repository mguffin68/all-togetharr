"""Onboarding B5: setup state (server)."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth, get_silo_auth
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import DEFINITIONS, Setting, SettingsStore
from all_togetharr.platform.setup_state import (
    advance_setup_state,
    read_setup_state,
    start_setup,
)

PASSWORD = "correct horse battery"
SETUP = "/api/v1/auth/setup"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
SETUP_STATE_URL = "/api/v1/setup"
SETTINGS_URL = "/api/v1/settings"
KEY = "setup.state"


def rows(api):
    with api.app.state.session_factory() as db_session:
        return db_session.query(Setting).filter_by(key=KEY).all()


def stored_state(api):
    with api.app.state.session_factory() as db_session:
        store = SettingsStore(db_session, api.app.state.secret_box)
        return store.get(KEY)


def add_user(api, name, role=Role.ADMIN, password=PASSWORD):
    with api.app.state.session_factory() as db_session:
        user = create_user(db_session, name, role, password=password)
        db_session.commit()
        return user.id


def login_as(api, name="Mike", password=PASSWORD):
    return api.post(LOGIN, json={"name": name, "password": password})


@pytest.fixture
def store(client, session):
    return SettingsStore(session, client.app.state.secret_box)


# ---------------------------------------------------------------------------
# setup_state module
# ---------------------------------------------------------------------------


def test_setup_state_key_is_an_internal_setting():
    definition = DEFINITIONS[KEY]

    assert definition.internal is True
    assert definition.secret is False
    assert definition.value_type is str


def test_missing_row_reads_as_done(store):
    assert read_setup_state(store) == "done"


def test_unknown_value_reads_as_done(store):
    store.set(KEY, "some-future-value")

    assert read_setup_state(store) == "done"


def test_start_setup_writes_guide(store):
    assert start_setup(store) == "guide"

    assert read_setup_state(store) == "guide"
    assert store.get(KEY) == "guide"


def test_advance_moves_forward_only(store):
    start_setup(store)

    assert advance_setup_state(store, "checklist") == "checklist"
    assert advance_setup_state(store, "checklist") == "checklist"
    assert read_setup_state(store) == "checklist"
    assert advance_setup_state(store, "done") == "done"
    assert advance_setup_state(store, "checklist") == "done"
    assert advance_setup_state(store, "done") == "done"
    assert read_setup_state(store) == "done"


def test_advance_on_a_missing_row_returns_done_without_writing(store, session):
    assert advance_setup_state(store, "checklist") == "done"
    assert advance_setup_state(store, "done") == "done"

    assert session.query(Setting).filter_by(key=KEY).count() == 0
    assert read_setup_state(store) == "done"


def test_advance_on_a_missing_row_never_calls_store_set(store, monkeypatch):
    calls = []
    monkeypatch.setattr(store, "set", lambda *args, **kwargs: calls.append(args))

    assert advance_setup_state(store, "checklist") == "done"
    assert advance_setup_state(store, "done") == "done"

    assert calls == []


# ---------------------------------------------------------------------------
# POST /api/v1/auth/setup writes guide
# ---------------------------------------------------------------------------


def test_setup_writes_guide_and_returns_it_for_the_admin(client):
    response = client.post(SETUP, json={"name": "Mike", "password": PASSWORD})

    assert response.status_code == 201
    assert response.json()["setup_state"] == "guide"
    assert stored_state(client) == "guide"
    assert [row.key for row in rows(client)] == [KEY]

    me = client.get(ME)
    assert me.status_code == 200
    assert me.json()["setup_state"] == "guide"


def test_rejected_setup_password_leaves_no_row(client):
    response = client.post(SETUP, json={"name": "Mike", "password": "short"})

    assert response.status_code == 422
    assert rows(client) == []
    assert stored_state(client) is None


def test_second_setup_does_not_add_a_row_to_an_existing_install(client):
    add_user(client, "Mike")

    response = client.post(SETUP, json={"name": "Other", "password": PASSWORD})

    assert response.status_code == 409
    assert rows(client) == []


def test_post_setup_takes_the_sqlite_write_lock(client, monkeypatch):
    import all_togetharr.platform.auth.routes as auth_routes

    calls = []
    original = auth_routes.acquire_sqlite_write_lock

    def recording(db_session):
        calls.append(db_session)
        original(db_session)

    monkeypatch.setattr(auth_routes, "acquire_sqlite_write_lock", recording)

    response = client.post(SETUP, json={"name": "Mike", "password": PASSWORD})

    assert response.status_code == 201
    assert len(calls) == 1


def test_two_setups_at_once_create_one_admin_and_one_conflict(client):
    def post_once(index):
        return client.post(
            SETUP, json={"name": f"Admin{index}", "password": PASSWORD}
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(post_once, range(2)))

    assert sorted(response.status_code for response in responses) == [201, 409]
    with client.app.state.session_factory() as db_session:
        users = db_session.query(User).count()
    # The single setup row is guide; only one account was created.
    assert stored_state(client) == "guide"
    assert users == 1


# ---------------------------------------------------------------------------
# /auth/me and sign-in responses
# ---------------------------------------------------------------------------


def test_admin_login_and_me_carry_setup_state_until_done(client):
    assert client.post(SETUP, json={"name": "Mike", "password": PASSWORD}).status_code == 201

    login = login_as(client)
    assert login.status_code == 200
    assert login.json()["setup_state"] == "guide"
    assert client.get(ME).json()["setup_state"] == "guide"

    checklist = client.put(SETUP_STATE_URL, json={"state": "checklist"})
    assert checklist.status_code == 200
    assert checklist.json() == {"state": "checklist"}
    assert client.get(ME).json()["setup_state"] == "checklist"

    relogin = login_as(client)
    assert relogin.json()["setup_state"] == "checklist"

    done = client.put(SETUP_STATE_URL, json={"state": "done"})
    assert done.status_code == 200
    assert done.json() == {"state": "done"}
    assert "setup_state" not in client.get(ME).json()

    relogin_after_done = login_as(client)
    assert relogin_after_done.status_code == 200
    assert "setup_state" not in relogin_after_done.json()


def test_done_cannot_go_back(client):
    assert client.post(SETUP, json={"name": "Mike", "password": PASSWORD}).status_code == 201
    assert client.put(SETUP_STATE_URL, json={"state": "done"}).json() == {"state": "done"}

    response = client.put(SETUP_STATE_URL, json={"state": "checklist"})

    assert response.status_code == 200
    assert response.json() == {"state": "done"}
    assert stored_state(client) == "done"
    assert "setup_state" not in client.get(ME).json()


def test_existing_install_has_no_row_and_no_setup_state_before_and_after_a_put(client):
    add_user(client, "Mike")
    login = login_as(client)
    assert login.status_code == 200

    assert rows(client) == []
    assert "setup_state" not in login.json()
    assert "setup_state" not in client.get(ME).json()

    checklist = client.put(SETUP_STATE_URL, json={"state": "checklist"})
    assert checklist.status_code == 200
    assert checklist.json() == {"state": "done"}
    assert rows(client) == []
    assert "setup_state" not in client.get(ME).json()

    done = client.put(SETUP_STATE_URL, json={"state": "done"})
    assert done.status_code == 200
    assert done.json() == {"state": "done"}
    assert rows(client) == []
    assert "setup_state" not in client.get(ME).json()


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER, Role.VIEWER])
def test_non_admins_get_no_field_and_a_403_on_put(client, role):
    assert client.post(SETUP, json={"name": "Admin", "password": PASSWORD}).status_code == 201
    add_user(client, "Other", role)

    login = login_as(client, name="Other")
    assert login.status_code == 200
    assert "setup_state" not in login.json()
    assert "setup_state" not in client.get(ME).json()

    for state in ("checklist", "done"):
        response = client.put(SETUP_STATE_URL, json={"state": state})
        assert response.status_code == 403

    assert stored_state(client) == "guide"


def test_put_setup_requires_sign_in(client):
    response = client.put(SETUP_STATE_URL, json={"state": "checklist"})

    assert response.status_code == 401
    assert rows(client) == []


@pytest.mark.parametrize("body", [{}, {"state": "guide"}, {"state": "bogus"}])
def test_put_setup_rejects_other_states(client, body):
    assert client.post(SETUP, json={"name": "Mike", "password": PASSWORD}).status_code == 201

    response = client.put(SETUP_STATE_URL, json=body)

    assert response.status_code == 422
    assert stored_state(client) == "guide"


def test_setup_state_key_is_not_in_the_general_settings_api(client):
    assert client.post(SETUP, json={"name": "Mike", "password": PASSWORD}).status_code == 201

    listed = client.get(SETTINGS_URL)
    assert listed.status_code == 200
    assert "setup.state" not in listed.text

    assert client.get(f"{SETTINGS_URL}/{KEY}").status_code == 404
    assert (
        client.put(f"{SETTINGS_URL}/{KEY}", json={"value": "done"}).status_code
        == 404
    )
    assert stored_state(client) == "guide"


@pytest.mark.parametrize(
    ("kind", "signin_path", "auth_dependency", "user_column", "fake_id"),
    [
        ("jellyfin", "/api/v1/auth/jellyfin", get_jellyfin_auth, "jellyfin_user_id", "jf-admin-id"),
        ("silo", "/api/v1/auth/silo", get_silo_auth, "silo_user_id", "silo-admin-id"),
    ],
)
def test_jellyfin_and_silo_admin_sign_in_carry_setup_state(
    client, kind, signin_path, auth_dependency, user_column, fake_id
):
    assert client.post(SETUP, json={"name": "Mike", "password": PASSWORD}).status_code == 201
    with client.app.state.session_factory() as db_session:
        admin = db_session.query(User).filter_by(name="Mike").one()
        setattr(admin, user_column, fake_id)
        db_session.add(
            MediaServer(
                kind=kind,
                base_url=f"http://{kind}.test",
                api_key_encrypted="fake-key",
                enabled=True,
                is_active=True,
            )
        )
        db_session.commit()

    def fake_auth(base_url, username, password):
        return fake_id, "Mike", "access-token"

    client.app.dependency_overrides[auth_dependency] = lambda: fake_auth
    try:
        response = client.post(
            signin_path, json={"username": "mike", "password": "somepass"}
        )
    finally:
        client.app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json()["name"] == "Mike"
    assert response.json()["role"] == "admin"
    assert response.json()["setup_state"] == "guide"
