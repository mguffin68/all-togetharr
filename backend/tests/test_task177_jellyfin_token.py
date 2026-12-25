"""Task 177: store the Jellyfin access token per user, encrypted."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from all_togetharr.main import create_app
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth
from all_togetharr.platform.auth.users import create_user

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "jellyfin"

JELLYFIN_USER = json.loads((FIXTURES_DIR / "authenticate_by_name_user.json").read_text())
JF_ID = JELLYFIN_USER["User"]["Id"]
JF_NAME = JELLYFIN_USER["User"]["Name"]
LINK = "/api/v1/auth/me/jellyfin-link"
PASSWORD = "correct horse battery"


def _fake_auth(token: str):
    """A get_jellyfin_auth replacement returning (id, name, token)."""
    return lambda base_url, username, password: (JF_ID, JF_NAME, token)


def _add_user(client, name, role=Role.ADMIN, password=PASSWORD, **kwargs):
    with client.app.state.session_factory() as session:
        user = create_user(session, name, role, password=password, **kwargs)
        session.commit()
        return user.id


def _add_media_server(client, enabled=True):
    with client.app.state.session_factory() as session:
        session.add(MediaServerModel(
            kind="jellyfin",
            base_url="http://localhost:8096",
            api_key_encrypted="fake",
            enabled=enabled,
        ))
        session.commit()


def _login(client, name="Mike", password=PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"name": name, "password": password}
    )


def _setup_client(settings, jellyfin_handler=None):
    app = create_app(settings)
    if jellyfin_handler is not None:
        app.dependency_overrides[get_jellyfin_auth] = lambda: jellyfin_handler
    return app


def _stored_token(client, name):
    """Read jellyfin_token_encrypted for the named user in a fresh session."""
    with client.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.name == name))
        return user.jellyfin_token_encrypted


@pytest.fixture
def settings(tmp_path):
    from all_togetharr.platform.settings import Settings

    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


# 1. Link stores the token encrypted


def test_link_stores_an_encrypted_token(settings):
    app = _setup_client(settings, _fake_auth("token-abc"))
    with TestClient(app) as client:
        _add_media_server(client)
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": "jelly-secret-9",
        })
        assert resp.status_code == 200

    stored = _stored_token(client, "Mike")
    assert isinstance(stored, str)
    assert stored != ""
    assert stored != "token-abc"
    assert client.app.state.secret_box.decrypt(stored) == "token-abc"


# 2. Jellyfin sign-in stores and refreshes the token


def test_jellyfin_signin_stores_and_refreshes_the_token(settings):
    app = _setup_client(settings, _fake_auth("token-1"))
    with TestClient(app) as client:
        _add_media_server(client)

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 200
        stored = _stored_token(client, JF_NAME)
        assert client.app.state.secret_box.decrypt(stored) == "token-1"

        # Sign out, then sign in again with a refreshed token.
        assert client.post("/api/v1/auth/logout").status_code == 204
        app.dependency_overrides[get_jellyfin_auth] = lambda: _fake_auth("token-2")

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 200
        stored = _stored_token(client, JF_NAME)
        assert client.app.state.secret_box.decrypt(stored) == "token-2"


# 3. Unlink clears both fields


def test_unlink_clears_the_token(settings):
    app = _setup_client(settings, _fake_auth("token-abc"))
    with TestClient(app) as client:
        _add_media_server(client)
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        link = client.post(LINK, json={
            "username": "jfkid", "password": "jelly-secret-9",
        })
        assert link.status_code == 200

        resp = client.delete(LINK)
        assert resp.status_code == 200

    with client.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.name == "Mike"))
        assert user.jellyfin_user_id is None
        assert user.jellyfin_token_encrypted is None


# 4. Responses never include the token


def _assert_no_token(resp, token):
    assert resp.status_code == 200
    assert token not in resp.text
    data = resp.json()
    assert not any("token" in key.lower() for key in data)


def test_responses_never_include_the_token(settings):
    app = _setup_client(settings, _fake_auth("token-abc"))
    with TestClient(app) as client:
        _add_media_server(client)
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        _assert_no_token(
            client.post(LINK, json={
                "username": "jfkid", "password": "jelly-secret-9",
            }),
            "token-abc",
        )
        _assert_no_token(client.get("/api/v1/auth/me"), "token-abc")

    # Jellyfin sign-in response too.
    app2 = _setup_client(settings, _fake_auth("token-abc"))
    with TestClient(app2) as client2:
        _assert_no_token(
            client2.post(
                "/api/v1/auth/jellyfin",
                json={"username": "jfkid", "password": "somepass"},
            ),
            "token-abc",
        )


# 5. A conflicting link leaves the original token untouched


def test_link_conflict_keeps_the_original_token(settings):
    app = _setup_client(settings, _fake_auth("token-a"))
    with TestClient(app) as client:
        _add_media_server(client)
        _add_user(client, "Alice", Role.REQUESTER)
        _add_user(client, "Bob", Role.REQUESTER)

        _login(client, name="Alice")
        link_a = client.post(LINK, json={
            "username": "jfkid", "password": "jelly-secret-9",
        })
        assert link_a.status_code == 200

        client.cookies.clear()
        _login(client, name="Bob")
        link_b = client.post(LINK, json={
            "username": "jfkid", "password": "jelly-secret-9",
        })
        assert link_b.status_code == 409
        assert link_b.json()["detail"] == (
            "Another account is already linked to that Jellyfin user."
        )

    stored = _stored_token(client, "Alice")
    assert client.app.state.secret_box.decrypt(stored) == "token-a"
    with client.app.state.session_factory() as session:
        bob = session.scalar(select(User).where(User.name == "Bob"))
        assert bob.jellyfin_user_id is None
        assert bob.jellyfin_token_encrypted is None