"""Task 73a: admin user management API."""

from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from all_togetharr.main import create_app
from all_togetharr.platform.auth.deps import get_current_user, require_role
from all_togetharr.platform.auth.models import AuthSession, AuthSource, Role, User
from all_togetharr.platform.auth.sessions import SESSION_COOKIE, create_session
from all_togetharr.platform.auth.users import UserExistsError, create_user

PASSWORD = "correct horse battery"
USERS = "/api/v1/users"
ME = "/api/v1/auth/me"
SETUP = "/api/v1/auth/setup"


@pytest.fixture
def role_client(settings):
    app = create_app(settings)

    @app.get("/probe/any")
    def any_user(user: Annotated[User, Depends(get_current_user)]):
        return {"name": user.name}

    @app.get("/probe/manager")
    def manager_only(user: Annotated[User, Depends(require_role(Role.MANAGER))]):
        return {"name": user.name}

    with TestClient(app) as client:
        yield client


def session_factory(client):
    return client.app.state.session_factory


def add_user(client, name="Mike", role=Role.ADMIN, password=PASSWORD, **kwargs):
    with session_factory(client)() as session:
        try:
            user_id = create_user(session, name, role, password=password, **kwargs).id
        except UserExistsError:
            user = session.scalar(select(User).where(User.name_key == name.strip().casefold()))
            return user.id if user else None
        session.commit()
    return user_id


def login(client, name="Mike", password=PASSWORD):
    return client.post("/api/v1/auth/login", json={"name": name, "password": password})


def get_user_id(client, name):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        return user.id if user else None


def setup_admin(role_client):
    """Run first-run setup to create Mike as admin."""
    return role_client.post(SETUP, json={"name": "Mike", "password": PASSWORD})


# List


def test_list_users_as_admin(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER)
    add_user(role_client, name="Bob", role=Role.VIEWER)
    add_user(role_client, name="Zara", role=Role.REQUESTER)

    login(role_client, name="Mike")
    resp = role_client.get(USERS)

    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 4
    names = [i["name"] for i in items]
    assert names == sorted(names)
    for item in items:
        assert "id" in item
        assert "name" in item
        assert "role" in item
        assert "auth_source" in item
        assert "created_at" in item
        assert "password_hash" not in item


def test_list_users_manager_gets_403(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER, password=PASSWORD)
    login(role_client, name="Alice")
    resp = role_client.get(USERS)
    assert resp.status_code == 403


def test_list_users_signed_out_gets_401(role_client):
    resp = role_client.get(USERS)
    assert resp.status_code == 401


# Create


def test_create_user(role_client):
    setup_admin(role_client)
    resp = role_client.post(USERS, json={"name": "Alice", "role": "manager", "password": PASSWORD})

    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Alice"
    assert data["role"] == "manager"
    assert data["auth_source"] == "local"
    assert get_user_id(role_client, "Alice") is not None

    # The new user can log in
    login_resp = login(role_client, name="Alice", password=PASSWORD)
    assert login_resp.status_code == 200


def test_create_duplicate_name_different_case(role_client):
    setup_admin(role_client)
    add_user(role_client, name="mike", role=Role.MANAGER, password=PASSWORD)
    resp = role_client.post(USERS, json={"name": "MIKE", "role": "viewer", "password": PASSWORD})

    assert resp.status_code == 409
    assert resp.json()["detail"] == "A user named MIKE already exists."


def test_create_blank_name(role_client):
    setup_admin(role_client)
    resp = role_client.post(USERS, json={"name": "  ", "role": "viewer", "password": PASSWORD})
    assert resp.status_code == 422


def test_create_short_password(role_client):
    setup_admin(role_client)
    resp = role_client.post(USERS, json={"name": "Alice", "role": "viewer", "password": "short"})
    assert resp.status_code == 422


def test_create_bad_role(role_client):
    setup_admin(role_client)
    resp = role_client.post(
        USERS, json={"name": "Alice", "role": "superadmin", "password": PASSWORD}
    )
    assert resp.status_code == 422


# Change role


def test_change_role(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER, password=PASSWORD)
    login(role_client, name="Mike")
    alice_id = get_user_id(role_client, "Alice")

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"role": "viewer"})
    assert resp.status_code == 200
    assert resp.json()["role"] == "viewer"


def test_demote_only_admin_409(role_client):
    setup_admin(role_client)
    mike_id = get_user_id(role_client, "Mike")

    resp = role_client.patch(f"{USERS}/{mike_id}", json={"role": "viewer"})
    assert resp.status_code == 409
    assert "at least one admin" in resp.json()["detail"]

    # Role is unchanged
    with session_factory(role_client)() as session:
        user = session.get(User, mike_id)
        assert user.role == Role.ADMIN


def test_only_admin_saying_admin(role_client):
    setup_admin(role_client)
    mike_id = get_user_id(role_client, "Mike")

    resp = role_client.patch(f"{USERS}/{mike_id}", json={"role": "admin"})
    assert resp.status_code == 200
    assert resp.json()["role"] == "admin"

    # Role is unchanged
    with session_factory(role_client)() as session:
        user = session.get(User, mike_id)
        assert user.role == Role.ADMIN


def test_demote_one_of_two_admins(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.ADMIN, password=PASSWORD)
    login(role_client, name="Mike")
    alice_id = get_user_id(role_client, "Alice")

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"role": "viewer"})
    assert resp.status_code == 200
    assert resp.json()["role"] == "viewer"


# Admin resets another user's password


def test_admin_resets_another_user_password(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER, password=PASSWORD)
    login(role_client, name="Mike")
    alice_id = get_user_id(role_client, "Alice")

    # Log in as Alice in a separate client so Mike's cookie is preserved
    app2 = create_app(role_client.app.state.settings)
    with TestClient(app2) as alice_client:
        alice_login = login(alice_client, name="Alice", password=PASSWORD)
        assert alice_login.status_code == 200

        # Admin resets Alice's password
        resp = role_client.patch(f"{USERS}/{alice_id}", json={"password": "newpass123"})
        assert resp.status_code == 200

        # Alice's existing session cookie gets 401
        me_resp = alice_client.get(ME)
        assert me_resp.status_code == 401

    # Old password fails
    old_login = login(role_client, name="Alice", password=PASSWORD)
    assert old_login.status_code == 401

    # New password works
    new_login = login(role_client, name="Alice", password="newpass123")
    assert new_login.status_code == 200


# Admin resets their own password


def test_admin_resets_own_password(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")
    mike_id = get_user_id(role_client, "Mike")

    resp = role_client.patch(f"{USERS}/{mike_id}", json={"password": "newpass123"})
    assert resp.status_code == 200

    # Current session still works
    me_resp = role_client.get(ME)
    assert me_resp.status_code == 200
    assert me_resp.json()["name"] == "Mike"

    # Old password fails
    old_login = login(role_client, name="Mike", password=PASSWORD)
    assert old_login.status_code == 401

    # New password works
    new_login = login(role_client, name="Mike", password="newpass123")
    assert new_login.status_code == 200


# Password reset of Jellyfin user


def test_reset_jellyfin_user_password(role_client):
    setup_admin(role_client)
    add_user(role_client, name="JellyUser", auth_source=AuthSource.JELLYFIN, password=None)
    login(role_client, name="Mike")
    jelly_id = get_user_id(role_client, "JellyUser")

    resp = role_client.patch(f"{USERS}/{jelly_id}", json={"password": "newpass123"})
    assert resp.status_code == 422
    assert resp.json()["detail"] == "This user signs in with Jellyfin and has no password here."


# Delete


def test_delete_user(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER, password=PASSWORD)
    alice_id = get_user_id(role_client, "Alice")

    # Log in as Alice in a separate client so Mike's cookie is preserved
    app2 = create_app(role_client.app.state.settings)
    with TestClient(app2) as alice_client:
        login(alice_client, name="Alice", password=PASSWORD)

        resp = role_client.delete(f"{USERS}/{alice_id}")
        assert resp.status_code == 204

        # Alice's session gets 401
        me_resp = alice_client.get(ME)
        assert me_resp.status_code == 401

    # AuthSession rows are gone (only Mike's session remains)
    with session_factory(role_client)() as session:
        count = session.scalar(select(func.count()).select_from(AuthSession))
        assert count == 1

    # User is gone
    assert get_user_id(role_client, "Alice") is None


def test_delete_only_admin_409(role_client):
    setup_admin(role_client)
    mike_id = get_user_id(role_client, "Mike")

    resp = role_client.delete(f"{USERS}/{mike_id}")
    assert resp.status_code == 409
    assert "at least one admin" in resp.json()["detail"]


def test_delete_unknown_id_404(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")
    resp = role_client.delete(f"{USERS}/9999")
    assert resp.status_code == 404


def test_patch_unknown_id_404(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")
    resp = role_client.patch(f"{USERS}/9999", json={"role": "viewer"})
    assert resp.status_code == 404


# PATCH /auth/me/password


def test_me_password_jellyfin_user_422(role_client):
    setup_admin(role_client)
    add_user(
        role_client,
        name="JellyUser",
        role=Role.VIEWER,
        auth_source=AuthSource.JELLYFIN,
        password=None,
    )
    with session_factory(role_client)() as session:
        jelly = session.scalar(select(User).where(User.name == "JellyUser"))
        token = create_session(session, jelly)
        session.commit()

    role_client.cookies.clear()
    role_client.cookies.set(SESSION_COOKIE, token)
    resp = role_client.patch(
        "/api/v1/auth/me/password",
        json={"current_password": "anything1", "new_password": "newpass123"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "This user signs in with Jellyfin and has no password here."


def test_me_password_wrong_current(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")
    resp = role_client.patch(
        "/api/v1/auth/me/password",
        json={"current_password": "wrongpassword", "new_password": "newpass123"},
    )
    assert resp.status_code == 400
    assert "wrong" in resp.json()["detail"]


def test_me_password_short_new(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")
    resp = role_client.patch(
        "/api/v1/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "short"},
    )
    assert resp.status_code == 422


def test_me_password_success(role_client):
    setup_admin(role_client)
    login(role_client, name="Mike")

    resp = role_client.patch(
        "/api/v1/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "newpass123"},
    )
    assert resp.status_code == 204

    # Current session still works
    me_resp = role_client.get(ME)
    assert me_resp.status_code == 200

    # Old password fails
    old_login = login(role_client, name="Mike", password=PASSWORD)
    assert old_login.status_code == 401

    # New password works
    new_login = login(role_client, name="Mike", password="newpass123")
    assert new_login.status_code == 200


def test_me_password_second_session_gets_401(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER, password=PASSWORD)

    # First login
    client1 = role_client
    login(client1, name="Alice", password=PASSWORD)

    # Second login with a different client
    app2 = create_app(client1.app.state.settings)
    with TestClient(app2) as client2:
        login(client2, name="Alice", password=PASSWORD)

    # Now change password via the first client
    client1.patch(
        "/api/v1/auth/me/password",
        json={"current_password": PASSWORD, "new_password": "newpass123"},
    )

    # Second client's session should get 401
    me_resp = client2.get(ME)
    assert me_resp.status_code == 401

    # First client's session still works
    me_resp2 = client1.get(ME)
    assert me_resp2.status_code == 200

    # New password works on a fresh login
    fresh = TestClient(create_app(client1.app.state.settings))
    login_resp = fresh.post("/api/v1/auth/login", json={"name": "Alice", "password": "newpass123"})
    assert login_resp.status_code == 200
