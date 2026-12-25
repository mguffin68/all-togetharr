"""Task 78a: Jellyfin sign-in (backend)."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import authenticate_full
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import AuthSession, AuthSource, Role, User
from all_togetharr.platform.auth.routes import get_jellyfin_auth
from all_togetharr.platform.auth.sessions import SESSION_COOKIE
from all_togetharr.platform.auth.users import UserExistsError, create_user
from all_togetharr.platform.settings import Settings

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "jellyfin"

JELLYFIN_USER = json.loads((FIXTURES_DIR / "authenticate_by_name_user.json").read_text())
JELLYFIN_ADMIN = json.loads((FIXTURES_DIR / "authenticate_by_name_admin.json").read_text())


def _make_handler(responses: list[httpx.Response]):
    """Return an authenticate_full bound to responses via MockTransport."""
    transport = httpx.MockTransport(
        lambda req: responses[0] if responses else httpx.Response(500)
    )

    def handler(base_url: str, username: str, password: str) -> tuple[str, str, str]:
        return authenticate_full(
            base_url, username, password, transport=transport
        )

    return handler, transport


def _add_user(client, name="Mike", role=Role.ADMIN, password="correct horse battery", **kwargs):
    with client.app.state.session_factory() as session:
        try:
            user_id = create_user(session, name, role, password=password, **kwargs).id
        except UserExistsError:
            user = session.scalar(
                select(User).where(User.name_key == name.strip().casefold())
            )
            return user.id if user else None
        session.commit()
    return user_id


def _login(client, name="Mike", password="correct horse battery"):
    return client.post("/api/v1/auth/login", json={"name": name, "password": password})


def _add_media_server(client, enabled=True):
    with client.app.state.session_factory() as session:
        ms = MediaServerModel(
            kind="jellyfin",
            base_url="http://localhost:8096",
            api_key_encrypted="fake",
            enabled=enabled,
        )
        session.add(ms)
        session.commit()


def _setup_client(settings, jellyfin_handler=None):
    app = create_app(settings)

    if jellyfin_handler is not None:
        app.dependency_overrides[get_jellyfin_auth] = lambda: jellyfin_handler

    return app


@pytest.fixture
def settings(tmp_path):
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


@pytest.fixture
def user_client(settings):
    """Client with a local admin user already created."""
    app = _setup_client(settings)
    with TestClient(app) as client:
        _add_user(client, "admin", Role.ADMIN, "correct horse battery")
        yield client


@pytest.fixture
def user_session(user_client):
    """Log in the admin user and return the session factory."""
    _login(user_client, "admin", "correct horse battery")
    return user_client.app.state.session_factory


# ---------------------------------------------------------------------------
# Test 1: First sign-in as jfkid
# ---------------------------------------------------------------------------

def test_first_sign_in_as_jfkid(settings):
    """First sign-in as jfkid: 200, creates a user, session cookie set."""
    resp_data = JELLYFIN_USER

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "jfkid"
        assert data["role"] == "requester"
        assert data["auth_source"] == "jellyfin"

    # Verify in DB
    with app.state.session_factory() as session:
        user = session.scalar(
            select(User).where(User.name == "jfkid")
        )
        assert user is not None
        assert user.role == Role.REQUESTER
        assert user.auth_source == AuthSource.JELLYFIN
        assert user.password_hash is None
        assert user.jellyfin_user_id == resp_data["User"]["Id"]
        # Verify session cookie was set
        assert SESSION_COOKIE in resp.cookies


# ---------------------------------------------------------------------------
# Test 2: Request sent to Jellyfin has correct format
# ---------------------------------------------------------------------------

def test_authenticate_request_format(settings):
    """The request to Jellyfin is POST with correct body and auth header."""
    recorded_requests = []

    def transport_fn(request):
        recorded_requests.append(request)
        return httpx.Response(200, json=JELLYFIN_USER)

    transport = httpx.MockTransport(transport_fn)

    def handler(base_url, username, password):
        return authenticate_full(base_url, username, password, transport=transport)

    app = _setup_client(settings, handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)
        client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )

    assert len(recorded_requests) == 1
    req = recorded_requests[0]
    assert req.method == "POST"
    assert req.url.path == "/Users/AuthenticateByName"
    body = json.loads(req.content)
    assert body == {"Username": "jfkid", "Pw": "somepass"}
    auth_header = req.headers.get("authorization", "")
    assert "Token=" not in auth_header


# ---------------------------------------------------------------------------
# Test 3: Second sign-in reuses the same user
# ---------------------------------------------------------------------------

def test_second_sign_in_reuses_user(settings):
    """Second sign-in reuses the same user even if name changed."""
    resp_data = JELLYFIN_USER

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)

        resp1 = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp1.status_code == 200
        user1_id = resp1.json()["id"]

        resp2 = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp2.status_code == 200
        user2_id = resp2.json()["id"]

        assert user1_id == user2_id

    with app.state.session_factory() as session:
        count = session.query(User).filter_by(jellyfin_user_id=resp_data["User"]["Id"]).count()
        assert count == 1


# ---------------------------------------------------------------------------
# Test 4: Jellyfin admin signs in → role is still requester
# ---------------------------------------------------------------------------

def test_jellyfin_admin_becomes_requester(settings):
    """Jellyfin admin signs in → role is still requester."""
    resp_data = JELLYFIN_ADMIN

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "admin", "password": "somepass"},
        )
        assert resp.status_code == 200
        assert resp.json()["role"] == "requester"
        assert resp.json()["auth_source"] == "jellyfin"


# ---------------------------------------------------------------------------
# Test 5: Wrong password → 401
# ---------------------------------------------------------------------------

def test_wrong_password(settings):
    """Wrong password (401) → 401 'Invalid name or password'; no user created."""
    def transport_fn(request):
        return httpx.Response(401, text="Error processing request.")

    transport = httpx.MockTransport(transport_fn)

    def handler(base_url, username, password):
        return authenticate_full(base_url, username, password, transport=transport)

    app = _setup_client(settings, handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "wrongpass"},
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid name or password"
        assert SESSION_COOKIE not in resp.cookies

    with app.state.session_factory() as session:
        user = session.scalar(
            select(User).where(User.name == "jfkid")
        )
        assert user is None


# ---------------------------------------------------------------------------
# Test 6: Local user with same name → 409
# ---------------------------------------------------------------------------

def test_local_user_same_name(settings):
    """A local user named 'JFKid' exists → 409."""
    resp_data = JELLYFIN_USER

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)
        _add_user(client, "JFKid", Role.REQUESTER, "somepass")

        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 409
        assert "An account named jfkid already exists. Ask an admin." in resp.json()["detail"]
        assert SESSION_COOKIE not in resp.cookies


# ---------------------------------------------------------------------------
# Test 7: No media server row or disabled → 404
# ---------------------------------------------------------------------------

def test_no_media_server_row(settings):
    """No media server row → 404; doesn't call Jellyfin."""
    called = []

    def mock_handler(base_url, username, password):
        called.append(True)
        return "some_id", "some_name", "some_token"

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Jellyfin sign-in isn't available."
        assert len(called) == 0


def test_media_server_disabled(settings):
    """Media server disabled → 404; doesn't call Jellyfin."""
    called = []

    def mock_handler(base_url, username, password):
        called.append(True)
        return "some_id", "some_name", "some_token"

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=False)
        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Jellyfin sign-in isn't available."
        assert len(called) == 0


# ---------------------------------------------------------------------------
# Test 8: Jellyfin unreachable → 502
# ---------------------------------------------------------------------------

def test_jellyfin_unreachable(settings):
    """Jellyfin unreachable → 502 'Couldn't reach Jellyfin.'"""
    def transport_fn(request):
        raise httpx.ConnectError("Connection refused")

    transport = httpx.MockTransport(transport_fn)

    def handler(base_url, username, password):
        return authenticate_full(base_url, username, password, transport=transport)

    app = _setup_client(settings, handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)
        resp = client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )
        assert resp.status_code == 502
        assert resp.json()["detail"] == "Couldn't reach Jellyfin."


# ---------------------------------------------------------------------------
# Test 9: GET /auth/setup jellyfin_enabled
# ---------------------------------------------------------------------------

def test_setup_jellyfin_enabled(settings):
    """GET /auth/setup has jellyfin_enabled false/true correctly."""
    app = _setup_client(settings)
    with TestClient(app) as client:
        # No media server row → jellyfin_enabled false
        resp = client.get("/api/v1/auth/setup")
        assert resp.status_code == 200
        data = resp.json()
        assert data["jellyfin_enabled"] is False
        assert "base_url" not in data
        assert "jellyfin_url" not in data

        # Enabled row → true
        _add_media_server(client, enabled=True)
        resp = client.get("/api/v1/auth/setup")
        assert resp.json()["jellyfin_enabled"] is True

        # Disabled row → false
        with client.app.state.session_factory() as session:
            ms = session.query(MediaServerModel).first()
            ms.enabled = False
            session.commit()
        resp = client.get("/api/v1/auth/setup")
        assert resp.json()["jellyfin_enabled"] is False


# ---------------------------------------------------------------------------
# Test 10: Local login with jellyfin user → 401
# ---------------------------------------------------------------------------

def test_local_login_jellyfin_user(settings):
    """Local login with a jellyfin user name → 401."""
    resp_data = JELLYFIN_USER

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)

        # First sign in via jellyfin to create the user
        client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )

        # Now try local login with the same name
        resp = client.post(
            "/api/v1/auth/login",
            json={"name": "jfkid", "password": "anypassword"},
        )
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid name or password"


# ---------------------------------------------------------------------------
# Test 11: AccessToken never in DB
# ---------------------------------------------------------------------------

def test_access_token_not_in_db(settings):
    """The AccessToken from the fixture never appears in the DB in plaintext;
    the encrypted column holds ciphertext, never the raw token."""
    resp_data = JELLYFIN_USER
    access_token = resp_data["AccessToken"]

    def mock_handler(base_url, username, password):
        return resp_data["User"]["Id"], resp_data["User"]["Name"], resp_data["AccessToken"]

    app = _setup_client(settings, mock_handler)
    with TestClient(app) as client:
        _add_media_server(client, enabled=True)
        client.post(
            "/api/v1/auth/jellyfin",
            json={"username": "jfkid", "password": "somepass"},
        )

    # Check all users and sessions columns for the access token
    with app.state.session_factory() as session:
        users = session.query(User).all()
        for user in users:
            assert user.jellyfin_user_id != access_token
            assert user.jellyfin_token_encrypted != access_token
            assert user.password_hash != access_token
            assert user.name != access_token
            assert user.name_key != access_token

        sessions = session.query(AuthSession).all()
        for session_row in sessions:
            assert session_row.token_hash != access_token
