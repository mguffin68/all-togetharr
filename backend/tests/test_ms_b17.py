"""Stage 3 B17: admin user view and Silo unlink."""

import logging

import httpx
import pytest
from sqlalchemy import select

from all_togetharr.media_server import silo as silo_mod
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth import linking as linking_mod
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
SILO_TOKEN = "silo-admin-view-secret-token-XYZ"
HP_TOKEN = "jelly-admin-view-secret-token-UVW"
SILO_ID = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
OTHER_ID = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
SILO_URL = "http://silo.test:8098"
HP_URL = "http://jellyfin.test:8096"
USERS = "/api/v1/users"
LOGIN = "/api/v1/auth/login"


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


def add_server(client, kind="jellyfin", base_url=HP_URL, enabled=True, active=True):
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
    name="Alice",
    role=Role.VIEWER,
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


def login(client, name="Admin", password=PASSWORD):
    return client.post(LOGIN, json={"name": name, "password": password})


def user_row(client, name):
    with session_factory(client)() as session:
        return session.scalar(select(User).where(User.name == name))


def setup_admin(client, name="Admin", role=Role.ADMIN):
    add_user(client, name=name, role=role)
    login(client, name=name)


# ---------------------------------------------------------------------------
# Admin response shape
# ---------------------------------------------------------------------------


def test_admin_user_list_shows_silo_linked_and_never_id_or_token(client):
    setup_admin(client)
    add_user(
        client,
        name="Linked",
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
        jellyfin_user_id=OTHER_ID,
    )
    add_user(client, name="Unlinked")

    response = client.get(USERS)

    assert response.status_code == 200
    items = {item["name"]: item for item in response.json()["items"]}
    assert items["Linked"]["silo_linked"] is True
    assert items["Unlinked"]["silo_linked"] is False
    for item in items.values():
        assert "silo_user_id" not in item
        assert "silo_token_encrypted" not in item
        assert not any("token" in key.lower() for key in item)
    assert SILO_ID not in response.text
    assert SILO_TOKEN not in response.text
    assert HP_TOKEN not in response.text


def test_create_user_response_has_silo_linked_false(client):
    setup_admin(client)

    response = client.post(
        USERS,
        json={"name": "New", "role": "viewer", "password": PASSWORD},
    )

    assert response.status_code == 201
    assert response.json()["silo_linked"] is False
    assert "silo_user_id" not in response.json()


def test_patch_role_response_has_silo_linked(client):
    setup_admin(client)
    alice_id = add_user(client, name="Alice", silo_user_id=SILO_ID)

    response = client.patch(f"{USERS}/{alice_id}", json={"role": "manager"})

    assert response.status_code == 200
    assert response.json()["silo_linked"] is True
    assert SILO_ID not in response.text


# ---------------------------------------------------------------------------
# PATCH silo_user_id accepts only null
# ---------------------------------------------------------------------------


def test_admin_patch_null_silo_user_id_unlinks_clears_token_and_signs_out(
    client, sign_out_calls
):
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
        jellyfin_user_id=OTHER_ID,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 200
    data = response.json()
    assert data["silo_linked"] is False
    assert data["jellyfin_user_id"] == OTHER_ID
    assert SILO_ID not in response.text
    assert SILO_TOKEN not in response.text
    row = user_row(client, "Alice")
    assert row.silo_user_id is None
    assert row.silo_token_encrypted is None
    assert row.jellyfin_user_id == OTHER_ID
    assert sign_out_calls == [(SILO_URL, SILO_TOKEN)]


def test_admin_unlink_signs_out_after_commit(client, monkeypatch):
    calls = []
    seen = []

    def fake_sign_out(base_url, token):
        calls.append((base_url, token))
        with session_factory(client)() as session:
            row = session.scalar(select(User).where(User.name == "Alice"))
            seen.append((row.silo_user_id, row.silo_token_encrypted))
        return True

    monkeypatch.setattr(linking_mod, "sign_out_silo", fake_sign_out)
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(client, name="Alice", silo_user_id=SILO_ID, silo_token=SILO_TOKEN)

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 200
    assert calls == [(SILO_URL, SILO_TOKEN)]
    assert seen == [(None, None)]


def test_admin_unlink_sign_out_failure_is_ignored_and_not_logged(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    real_sign_out = silo_mod.sign_out_silo

    def failing_sign_out(base_url, token):
        transport = httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError(f"connect failed for {token}"))
        )
        return real_sign_out(base_url, token, transport=transport)

    monkeypatch.setattr(linking_mod, "sign_out_silo", failing_sign_out)
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(client, name="Alice", silo_user_id=SILO_ID, silo_token=SILO_TOKEN)

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 200
    assert user_row(client, "Alice").silo_user_id is None
    assert SILO_TOKEN not in response.text
    assert SILO_TOKEN not in caplog.text


@pytest.mark.parametrize(
    "bad",
    [
        SILO_ID,
        OTHER_ID,
        "",
        "  ",
        "abc",
        5,
        ["x"],
    ],
)
def test_admin_patch_non_null_silo_user_id_is_422(client, bad):
    setup_admin(client)
    alice_id = add_user(
        client,
        name="Alice",
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": bad})

    assert response.status_code == 422
    row = user_row(client, "Alice")
    assert row.silo_user_id == SILO_ID
    assert row.silo_token_encrypted is not None


def test_admin_patch_combined_role_and_null_silo_user_id(client, sign_out_calls):
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(client, name="Alice", silo_user_id=SILO_ID, silo_token=SILO_TOKEN)

    response = client.patch(f"{USERS}/{alice_id}", json={"role": "manager", "silo_user_id": None})

    assert response.status_code == 200
    assert response.json()["role"] == "manager"
    assert response.json()["silo_linked"] is False
    assert sign_out_calls == [(SILO_URL, SILO_TOKEN)]


# ---------------------------------------------------------------------------
# Admin refusal rules, both servers
# ---------------------------------------------------------------------------


def test_admin_cannot_change_silo_link_of_silo_signin_user(client):
    setup_admin(client)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.SILO,
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "This user signs in with Silo; their Silo link can't change."
    )
    row = user_row(client, "Alice")
    assert row.silo_user_id == SILO_ID
    assert row.silo_token_encrypted is not None


def test_admin_cannot_change_jellyfin_link_of_jellyfin_signin_user(client):
    setup_admin(client)
    add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id=SILO_ID,
        jellyfin_token=HP_TOKEN,
    )

    for body in (
        {"jellyfin_user_id": None},
        {"jellyfin_user_id": OTHER_ID},
    ):
        response = client.patch(f"{USERS}/{alice_id}", json=body)
        assert response.status_code == 409
        assert response.json()["detail"] == (
            "This user signs in with Jellyfin; their Jellyfin link can't change."
        )

    row = user_row(client, "Alice")
    assert row.jellyfin_user_id == SILO_ID
    assert row.jellyfin_token_encrypted is not None


def test_admin_cannot_remove_no_password_silo_link_to_active_silo(client):
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "This user has no password here; their link to the active Silo "
        "server can't be removed or replaced."
    )
    row = user_row(client, "Alice")
    assert row.silo_user_id == SILO_ID
    assert row.silo_token_encrypted is not None


def test_admin_cannot_remove_or_replace_no_password_jellyfin_link_to_active_jellyfin(
    client,
):
    setup_admin(client)
    add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
        jellyfin_user_id=SILO_ID,
        jellyfin_token=HP_TOKEN,
    )
    expected = (
        "This user has no password here; their link to the active Jellyfin "
        "server can't be removed or replaced."
    )

    for body in (
        {"jellyfin_user_id": None},
        {"jellyfin_user_id": OTHER_ID},
    ):
        response = client.patch(f"{USERS}/{alice_id}", json=body)
        assert response.status_code == 409
        assert response.json()["detail"] == expected
        row = user_row(client, "Alice")
        assert row.jellyfin_user_id == SILO_ID
        assert row.jellyfin_token_encrypted is not None


def test_admin_may_replace_no_password_jellyfin_link_when_silo_is_active(client):
    setup_admin(client)
    add_server(client, kind="jellyfin", base_url=HP_URL, active=False)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
        jellyfin_user_id=SILO_ID,
        jellyfin_token=HP_TOKEN,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": OTHER_ID})

    assert response.status_code == 200
    assert response.json()["jellyfin_user_id"] == OTHER_ID
    row = user_row(client, "Alice")
    assert row.jellyfin_user_id == OTHER_ID
    assert row.jellyfin_token_encrypted is None


def test_admin_may_clear_no_password_silo_link_when_silo_is_inactive(client, sign_out_calls):
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=False)
    add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
    )

    response = client.patch(f"{USERS}/{alice_id}", json={"silo_user_id": None})

    assert response.status_code == 200
    assert response.json()["silo_linked"] is False
    assert sign_out_calls == [(SILO_URL, SILO_TOKEN)]


def test_admin_can_set_first_jellyfin_link_on_no_password_account(client):
    setup_admin(client)
    add_server(client, kind="jellyfin", base_url=HP_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
    )

    response = client.patch(
        f"{USERS}/{alice_id}",
        json={"jellyfin_user_id": "0F8E6C3A-9B2D-4E5F-8A7B-6C5D4E3F2A1B"},
    )

    assert response.status_code == 200
    assert response.json()["jellyfin_user_id"] == "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"
    assert response.json()["silo_linked"] is False
    assert user_row(client, "Alice").jellyfin_user_id == ("0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b")


# ---------------------------------------------------------------------------
# Admin role check and secrets
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER, Role.VIEWER])
def test_non_admin_roles_refused_on_admin_user_routes(client, role):
    add_user(client, name="Admin", role=Role.ADMIN)
    add_user(client, name="Target", role=Role.VIEWER)
    login(client, name="Admin")
    target_id = user_row(client, "Target").id
    client.cookies.clear()

    add_user(client, name="Other", role=role)
    login(client, name="Other")

    assert client.get(USERS).status_code == 403
    assert client.patch(f"{USERS}/{target_id}", json={"silo_user_id": None}).status_code == 403
    assert client.patch(f"{USERS}/{target_id}", json={"role": "manager"}).status_code == 403
    assert (
        client.post(
            USERS,
            json={"name": "Nope", "role": "viewer", "password": PASSWORD},
        ).status_code
        == 403
    )
    assert client.delete(f"{USERS}/{target_id}").status_code == 403


def test_admin_secrets_never_in_responses_or_logs(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    admin_password = "admin-secret-password-123"
    setup_admin(client)
    add_server(client, kind="silo", base_url=SILO_URL, active=True)
    alice_id = add_user(
        client,
        name="Alice",
        silo_user_id=SILO_ID,
        silo_token=SILO_TOKEN,
    )
    login(client, name="Admin", password=PASSWORD)

    responses = [
        client.get(USERS),
        client.patch(f"{USERS}/{alice_id}", json={"role": "manager", "silo_user_id": None}),
    ]
    real_sign_out = silo_mod.sign_out_silo

    def failing_sign_out(base_url, token):
        transport = httpx.MockTransport(
            lambda request: (_ for _ in ()).throw(httpx.ConnectError(f"connect failed for {token}"))
        )
        return real_sign_out(base_url, token, transport=transport)

    monkeypatch.setattr(linking_mod, "sign_out_silo", failing_sign_out)
    add_user(
        client,
        name="Bob",
        silo_user_id=OTHER_ID,
        silo_token="other-secret-token",
    )
    bob_id = user_row(client, "Bob").id
    responses.append(client.patch(f"{USERS}/{bob_id}", json={"silo_user_id": None}))

    admin_id = user_row(client, "Admin").id
    admin_changed_password = "new-admin-password-456"
    responses.append(client.patch(f"{USERS}/{admin_id}", json={"password": admin_changed_password}))

    for response in responses:
        for secret in (
            SILO_ID,
            OTHER_ID,
            SILO_TOKEN,
            "other-secret-token",
            PASSWORD,
            admin_password,
            admin_changed_password,
        ):
            assert secret not in response.text
    for secret in (
        SILO_ID,
        OTHER_ID,
        SILO_TOKEN,
        "other-secret-token",
        PASSWORD,
        admin_password,
        admin_changed_password,
    ):
        assert secret not in caplog.text


# ---------------------------------------------------------------------------
# Active-server switch just before PATCH takes the write lock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "id_col", "body", "token_col", "token", "name"),
    [
        (
            "silo",
            "silo_user_id",
            {"silo_user_id": None},
            "silo_token_encrypted",
            SILO_TOKEN,
            "Silo",
        ),
        (
            "jellyfin",
            "jellyfin_user_id",
            {"jellyfin_user_id": None},
            "jellyfin_token_encrypted",
            HP_TOKEN,
            "Jellyfin",
        ),
    ],
)
def test_admin_unlink_uses_write_lock_and_refuses_switch_committed_just_before_lock(
    client, monkeypatch, kind, id_col, body, token_col, token, name
):
    from all_togetharr.platform.auth import user_routes as user_routes_mod

    real_acquire = user_routes_mod.acquire_sqlite_write_lock

    def switch_then_lock(db):
        with session_factory(client)() as session:
            rows = list(session.scalars(select(MediaServerModel)))
            for row in rows:
                row.is_active = False
            session.flush()
            for row in rows:
                row.is_active = row.kind == kind
            session.commit()
        real_acquire(db)

    monkeypatch.setattr(user_routes_mod, "acquire_sqlite_write_lock", switch_then_lock)
    setup_admin(client)
    other_kind = "jellyfin" if kind == "silo" else "silo"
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
    alice_id = add_user(
        client,
        name="Alice",
        password=None,
        auth_source=AuthSource.OIDC,
        silo_token=(token if kind == "silo" else None),
        jellyfin_token=(token if kind == "jellyfin" else None),
        **{id_col: SILO_ID},
    )

    response = client.patch(f"{USERS}/{alice_id}", json=body)

    assert response.status_code == 409
    assert response.json()["detail"] == (
        f"This user has no password here; their link to the active {name} "
        "server can't be removed or replaced."
    )
    row = user_row(client, "Alice")
    assert getattr(row, id_col) == SILO_ID
    assert client.app.state.secret_box.decrypt(getattr(row, token_col)) == token
