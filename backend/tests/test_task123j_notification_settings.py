"""Task 123j — notifications settings GET/PUT round-trip the app_url setting.

Covers the ``GET/PUT /api/v1/notifications/settings`` endpoint: the optional
``app_url`` field (empty allowed, non-empty must be an http(s) URL, trailing
slash trimmed), persistence through a fresh ``SettingsStore``, unchanged ntfy
behaviour, and the admin-only guard.
"""

import pytest
from sqlalchemy import select

from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import SettingsStore

PASSWORD = "correct horse battery"
BASE = "/api/v1/notifications"


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        existing = db_session.scalar(
            select(User.id).where(User.name_key == name.casefold())
        )
        if existing is None:
            create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200


def _read_setting(client, key):
    """Read one setting through a fresh SettingsStore on a new session."""
    with client.app.state.session_factory() as db_session:
        store = SettingsStore(db_session, client.app.state.secret_box)
        return store.get(key)


class TestGetSettings:
    """GET /settings returns both fields with their defaults."""

    def test_default_values(self, client):
        _login(client)
        resp = client.get(f"{BASE}/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ntfy_base_url"] == "https://ntfy.sh"
        assert data["app_url"] == ""

    def test_returns_the_stored_app_url(self, client):
        _login(client)
        client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com",
            },
        )
        resp = client.get(f"{BASE}/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ntfy_base_url"] == "https://ntfy.example.com"
        assert data["app_url"] == "https://media.example.com"


class TestPutSettings:
    """PUT /settings validates, trims and persists both fields."""

    def test_put_round_trips_both_fields(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com/",
                "app_url": "https://media.example.com/",
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data == {
            "ntfy_base_url": "https://ntfy.example.com",
            "app_url": "https://media.example.com",
        }

    def test_put_trims_trailing_slash_from_app_url(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "http://media.example.com///",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["app_url"] == "http://media.example.com"

    def test_put_empty_app_url_is_allowed(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com", "app_url": ""},
        )
        assert resp.status_code == 200
        assert resp.json()["app_url"] == ""
        assert _read_setting(client, "notifications.app_url") == ""

    def test_put_http_scheme_app_url_is_allowed(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "http://media.example.com",
            },
        )
        assert resp.status_code == 200
        assert resp.json()["app_url"] == "http://media.example.com"

    def test_put_app_url_without_scheme_422(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com", "app_url": "not-a-url"},
        )
        assert resp.status_code == 422
        assert "not-a-url" not in resp.text

    def test_put_app_url_ftp_scheme_422(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "ftp://media.example.com",
            },
        )
        assert resp.status_code == 422
        assert "ftp://media.example.com" not in resp.text

    def test_put_scheme_only_http_app_url_422(self, client):
        """A scheme-only ``http://`` is rejected and stores nothing."""
        _login(client)
        # A valid value first, so a rejected second PUT must leave it untouched.
        client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com",
            },
        )
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "http://",
            },
        )
        assert resp.status_code == 422
        assert _read_setting(client, "notifications.app_url") == "https://media.example.com"

    def test_put_scheme_only_https_app_url_422(self, client):
        """A scheme-only ``https://`` is rejected and stores nothing."""
        _login(client)
        client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com",
            },
        )
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://",
            },
        )
        assert resp.status_code == 422
        assert _read_setting(client, "notifications.app_url") == "https://media.example.com"

    def test_failed_app_url_put_stores_nothing(self, client):
        _login(client)
        # A valid value first, so a rejected second PUT must leave it untouched.
        client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com",
            },
        )
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com", "app_url": "nope"},
        )
        assert resp.status_code == 422
        assert _read_setting(client, "notifications.app_url") == "https://media.example.com"

    def test_put_body_without_app_url_still_200(self, client):
        """Old clients PUT only ntfy_base_url; app_url defaults to empty."""
        _login(client)
        client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com",
            },
        )
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ntfy_base_url"] == "https://ntfy.example.com"
        assert data["app_url"] == ""
        assert _read_setting(client, "notifications.app_url") == ""

    def test_put_no_scheme_ntfy_still_422(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "ntfy.sh"},
        )
        assert resp.status_code == 422

    def test_put_persists_via_settings_store(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={
                "ntfy_base_url": "https://ntfy.example.com",
                "app_url": "https://media.example.com/",
            },
        )
        assert resp.status_code == 200
        assert _read_setting(client, "notifications.app_url") == "https://media.example.com"
        assert _read_setting(client, "notifications.ntfy_base_url") == "https://ntfy.example.com"


class TestForbidden:
    """Requester and manager get 403 on the settings routes."""

    @pytest.mark.parametrize("role", [Role.REQUESTER, Role.MANAGER])
    @pytest.mark.parametrize("method", ["get", "put"])
    def test_forbidden(self, client, role, method):
        _login(client, role=role, name=f"user_{role.value}")
        if method == "put":
            resp = client.put(f"{BASE}/settings", json={})
        else:
            resp = client.get(f"{BASE}/settings")
        assert resp.status_code == 403