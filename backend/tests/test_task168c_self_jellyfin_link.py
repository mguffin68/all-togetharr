"""Task 168c: link the signed-in user's own account to Jellyfin."""

import contextlib

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth
from all_togetharr.platform.auth.sessions import SESSION_COOKIE, create_session
from all_togetharr.platform.auth.users import create_user

JF_ID = "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"
LINK = "/api/v1/auth/me/jellyfin-link"
PASSWORD = "correct horse battery"
JF_PASSWORD = "jelly-secret-9"


class FakeJellyfinAuth:
    """Records calls; returns (JF_ID, name, token) or raises the queued error."""

    def __init__(self, error: JellyfinError | None = None,
                 user_id: str = JF_ID, name: str = "jfkid"):
        self.calls: list[tuple[str, str, str]] = []
        self.error = error
        self.user_id = user_id
        self.name = name

    def __call__(self, base_url: str, username: str, password: str):
        self.calls.append((base_url, username, password))
        if self.error is not None:
            raise self.error
        return self.user_id, self.name, "fake-token"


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


def _session_for(client, name):
    """Set the client's cookie to a fresh session for the named user."""
    with client.app.state.session_factory() as session:
        user = session.scalar(select(User).where(User.name == name))
        token = create_session(session, user)
        session.commit()
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token)


@pytest.fixture
def settings(tmp_path):
    from all_togetharr.platform.settings import Settings

    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


@contextlib.contextmanager
def _client(settings, fake, media_server=True):
    app = create_app(settings)
    app.dependency_overrides[get_jellyfin_auth] = lambda: fake
    with TestClient(app) as client:
        if media_server:
            _add_media_server(client)
        yield client


# 1. Local requester links with correct credentials


def test_local_user_links_with_correct_credentials(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "Mike"
        assert data["jellyfin_linked"] is True
        assert "jellyfin_user_id" not in data

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "Mike"))
            assert user.jellyfin_user_id == JF_ID

        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["jellyfin_linked"] is True

    assert fake.calls == [("http://localhost:8096", "jfkid", JF_PASSWORD)]


# 2. Wrong password and unreachable Jellyfin


def test_wrong_password_401_and_nothing_stored(settings):
    fake = FakeJellyfinAuth(error=JellyfinError("unauthorized"))
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": "wrong",
        })
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid name or password"

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "Mike"))
            assert user.jellyfin_user_id is None


def test_unreachable_502(settings):
    fake = FakeJellyfinAuth(error=JellyfinError("unreachable"))
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 502
        assert resp.json()["detail"] == "Couldn't reach Jellyfin."


# 3. No media server


def test_no_media_server_404(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake, media_server=False) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Jellyfin isn't set up."
        assert fake.calls == []


# 4. Another user already linked to that id


def test_duplicate_link_409(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _add_user(
            client, "Other", Role.VIEWER,
            auth_source=AuthSource.LOCAL, jellyfin_user_id=JF_ID,
        )
        _login(client, name="Mike")

        resp = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 409
        assert resp.json()["detail"] == (
            "Another account is already linked to that Jellyfin user."
        )

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "Mike"))
            assert user.jellyfin_user_id is None


# 5. DELETE clears it; Jellyfin sign-in users are locked


def test_delete_clears_link(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        link = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert link.status_code == 200

        resp = client.delete(LINK)
        assert resp.status_code == 200
        assert resp.json()["jellyfin_linked"] is False

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "Mike"))
            assert user.jellyfin_user_id is None


def test_jellyfin_signin_user_delete_409(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(
            client, "JellyUser", Role.VIEWER, password=None,
            auth_source=AuthSource.JELLYFIN, jellyfin_user_id=JF_ID,
        )
        _session_for(client, "JellyUser")

        resp = client.delete(LINK)
        assert resp.status_code == 409
        assert resp.json()["detail"] == (
            "This account signs in with Jellyfin; its link can't change."
        )

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "JellyUser"))
            assert user.jellyfin_user_id == JF_ID


def test_jellyfin_signin_user_post_different_id_409(settings):
    fake = FakeJellyfinAuth(user_id="a" * 32, name="otherkid")
    with _client(settings, fake) as client:
        _add_user(
            client, "JellyUser", Role.VIEWER, password=None,
            auth_source=AuthSource.JELLYFIN, jellyfin_user_id=JF_ID,
        )
        _session_for(client, "JellyUser")

        resp = client.post(LINK, json={
            "username": "otherkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 409
        assert resp.json()["detail"] == (
            "This account signs in with Jellyfin; its link can't change."
        )

        with client.app.state.session_factory() as session:
            user = session.scalar(select(User).where(User.name == "JellyUser"))
            assert user.jellyfin_user_id == JF_ID


# 6. Anonymous access


def test_anonymous_post_401(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        resp = client.post(LINK, json={
            "username": "jfkid", "password": JF_PASSWORD,
        })
        assert resp.status_code == 401


def test_anonymous_delete_401(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        resp = client.delete(LINK)
        assert resp.status_code == 401


# 7. The password never appears in any response body


def test_password_never_in_responses(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)
        _login(client, name="Mike")

        for resp in (
            client.post(LINK, json={
                "username": "jfkid", "password": JF_PASSWORD,
            }),
            client.get("/api/v1/auth/me"),
            client.delete(LINK),
        ):
            assert JF_PASSWORD not in resp.text
            assert PASSWORD not in resp.text


# 8. Existing responses include jellyfin_linked


def test_login_of_unlinked_user_has_jellyfin_linked_false(settings):
    fake = FakeJellyfinAuth()
    with _client(settings, fake) as client:
        _add_user(client, "Mike", Role.REQUESTER)

        resp = _login(client, name="Mike")
        assert resp.status_code == 200
        assert resp.json()["jellyfin_linked"] is False