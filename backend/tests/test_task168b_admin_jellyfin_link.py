"""Task 168b: admins set an account's Jellyfin user via PATCH /api/v1/users/{id}."""

from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import select

from all_togetharr.main import create_app
from all_togetharr.platform.auth.deps import get_current_user, require_role
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.users import UserExistsError, create_user

PASSWORD = "correct horse battery"
USERS = "/api/v1/users"
SETUP = "/api/v1/auth/setup"

LINKED_ID = "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"
OTHER_ID = "1a2b3c4d5e6f7a8b9c0d1e2f3a4b5c6d"
JELLYFIN_SIGNIN_MSG = (
    "This user signs in with Jellyfin; their Jellyfin link can't change."
)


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


def get_link(client, name):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        return user.jellyfin_user_id if user else None


def set_token(client, name, value):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        user.jellyfin_token_encrypted = value
        session.commit()


def get_token(client, name):
    with session_factory(client)() as session:
        user = session.scalar(select(User).where(User.name == name))
        return user.jellyfin_token_encrypted if user else None


# Linking


def test_patch_sets_jellyfin_link(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")

    resp = role_client.patch(
        f"{USERS}/{alice_id}",
        json={"jellyfin_user_id": "0F8E6C3A-9B2D-4E5F-8A7B-6C5D4E3F2A1B"},
    )

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] == LINKED_ID
    assert get_link(role_client, "Alice") == LINKED_ID

    list_resp = role_client.get(USERS)
    assert list_resp.status_code == 200
    alice = next(i for i in list_resp.json()["items"] if i["name"] == "Alice")
    assert alice["jellyfin_user_id"] == LINKED_ID


def test_patch_null_clears_link(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": None})

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] is None
    assert get_link(role_client, "Alice") is None


def test_role_only_patch_leaves_link_unchanged(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"role": "manager"})

    assert resp.status_code == 200
    assert resp.json()["role"] == "manager"
    assert resp.json()["jellyfin_user_id"] == LINKED_ID
    assert get_link(role_client, "Alice") == LINKED_ID


# Changing the link clears the stored token (Task 177b)


def test_patch_different_link_clears_the_token(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})
    set_token(role_client, "Alice", "cipher-old")

    resp = role_client.patch(
        f"{USERS}/{alice_id}", json={"jellyfin_user_id": OTHER_ID}
    )

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] == OTHER_ID
    assert get_link(role_client, "Alice") == OTHER_ID
    assert get_token(role_client, "Alice") is None


def test_patch_null_link_clears_the_token(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})
    set_token(role_client, "Alice", "cipher-old")

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": None})

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] is None
    assert get_link(role_client, "Alice") is None
    assert get_token(role_client, "Alice") is None


def test_patch_same_link_keeps_the_token(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})
    set_token(role_client, "Alice", "cipher-old")

    resp = role_client.patch(
        f"{USERS}/{alice_id}",
        json={"jellyfin_user_id": "0F8E6C3A-9B2D-4E5F-8A7B-6C5D4E3F2A1B"},
    )

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] == LINKED_ID
    assert get_token(role_client, "Alice") == "cipher-old"


# Invalid values


@pytest.mark.parametrize(
    "bad",
    [
        "../x",
        "abc",
        "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1",  # 31 hex chars
        "0f8e6c3a 9b2d4e5f8a7b6c5d4e3f2a1b",  # inner space
    ],
)
def test_patch_invalid_jellyfin_id_422(role_client, bad):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": bad})

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Invalid Jellyfin user id"
    assert get_link(role_client, "Alice") is None


@pytest.mark.parametrize(
    "bad",
    [
        "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b0",  # 33 hex chars: valid prefix plus extra
        "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1bzz",  # valid prefix plus non-hex suffix
    ],
)
def test_patch_invalid_jellyfin_id_extra_chars_keeps_old_link(role_client, bad):
    """A valid 32-hex prefix with trailing junk is rejected, link unchanged."""
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": OTHER_ID})

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": bad})

    assert resp.status_code == 422
    assert resp.json()["detail"] == "Invalid Jellyfin user id"
    assert get_link(role_client, "Alice") == OTHER_ID


# Duplicate link


def test_patch_blank_string_clears_link(role_client):
    """A whitespace-only jellyfin_user_id clears the link, like null does."""
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})

    resp = role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": "  "})

    assert resp.status_code == 200
    assert resp.json()["jellyfin_user_id"] is None
    assert get_link(role_client, "Alice") is None


def test_patch_duplicate_link_409(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    bob_id = add_user(role_client, name="Bob", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})

    resp = role_client.patch(f"{USERS}/{bob_id}", json={"jellyfin_user_id": LINKED_ID})

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Another account is already linked to that Jellyfin user."
    assert get_link(role_client, "Alice") == LINKED_ID
    assert get_link(role_client, "Bob") is None


def test_patch_duplicate_link_racing_in_409(role_client, monkeypatch):
    """A duplicate that slips past the pre-check and hits the unique index at
    flush time must 409, not 500.

    The pre-check is bypassed by pointing user_routes' ``select`` at a query
    that can never match; the clash then surfaces as an IntegrityError when
    the pending write flushes at commit.
    """
    from all_togetharr.platform.auth import user_routes

    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    bob_id = add_user(role_client, name="Bob", role=Role.VIEWER)
    login(role_client, name="Mike")
    role_client.patch(f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID})

    real_select = user_routes.select
    monkeypatch.setattr(
        user_routes,
        "select",
        lambda *a, **k: real_select(User.id).where(User.id == -1),
    )

    resp = role_client.patch(
        f"{USERS}/{bob_id}",
        json={"role": "viewer", "jellyfin_user_id": LINKED_ID},
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Another account is already linked to that Jellyfin user."
    assert get_link(role_client, "Alice") == LINKED_ID
    assert get_link(role_client, "Bob") is None


# Jellyfin sign-in users cannot be re-linked


def test_patch_jellyfin_signin_user_409(role_client):
    setup_admin(role_client)
    carol_id = add_user(
        role_client,
        name="Carol",
        role=Role.VIEWER,
        password=None,
        auth_source=AuthSource.JELLYFIN,
        jellyfin_user_id=LINKED_ID,
    )
    login(role_client, name="Mike")

    resp = role_client.patch(
        f"{USERS}/{carol_id}", json={"jellyfin_user_id": OTHER_ID}
    )

    assert resp.status_code == 409
    assert resp.json()["detail"] == JELLYFIN_SIGNIN_MSG
    assert get_link(role_client, "Carol") == LINKED_ID

    resp = role_client.patch(f"{USERS}/{carol_id}", json={"jellyfin_user_id": None})

    assert resp.status_code == 409
    assert resp.json()["detail"] == JELLYFIN_SIGNIN_MSG
    assert get_link(role_client, "Carol") == LINKED_ID


# Empty body and non-admin


def test_patch_empty_body_422(role_client):
    setup_admin(role_client)
    alice_id = add_user(role_client, name="Alice", role=Role.VIEWER)
    login(role_client, name="Mike")

    resp = role_client.patch(f"{USERS}/{alice_id}", json={})

    assert resp.status_code == 422
    assert (
        resp.json()["detail"]
        == "At least one of role, password or jellyfin_user_id must be provided"
    )


def test_patch_as_manager_403(role_client):
    setup_admin(role_client)
    add_user(role_client, name="Alice", role=Role.MANAGER)
    alice_id = get_user_id(role_client, "Alice")
    login(role_client, name="Alice")

    resp = role_client.patch(
        f"{USERS}/{alice_id}", json={"jellyfin_user_id": LINKED_ID}
    )

    assert resp.status_code == 403