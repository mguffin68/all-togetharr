"""Task 79a1 round 2: notification channels CRUD, validation, and settings."""

import json

import pytest
from sqlalchemy import select

from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.secrets import SecretBox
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


class TestAdminCRUD:
    """Admin can create, read, update, delete channels of all 3 types."""

    def test_create_and_get_discord(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Discord alerts",
                "enabled": True,
                "events": ["grabbed"],
                "settings": {
                    "webhook_url": "https://discord.com/api/webhooks/123/abc"
                },
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["type"] == "discord"
        assert data["name"] == "Discord alerts"
        assert data["enabled"] is True
        assert data["events"] == ["grabbed"]
        # webhook_url is secret, so settings is empty
        assert data["settings"] == {}
        assert data["secrets_set"] == ["webhook_url"]
        assert data["id"] is not None
        assert "created_at" in data

    def test_create_and_get_ntfy(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Household ntfy",
                "enabled": True,
                "events": ["available", "download_failed"],
                "settings": {"topic": "family-media"},
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["type"] == "ntfy"
        assert data["name"] == "Household ntfy"
        assert data["events"] == ["available", "download_failed"]
        assert data["settings"] == {"topic": "family-media"}
        assert data["secrets_set"] == []

    def test_create_and_get_webhook(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "Custom webhook",
                "enabled": False,
                "events": ["health_issue"],
                "settings": {"url": "https://hooks.example.com/alert"},
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["type"] == "webhook"
        assert data["name"] == "Custom webhook"
        assert data["enabled"] is False
        # url is secret, so settings is empty
        assert data["settings"] == {}
        assert data["secrets_set"] == ["url"]

    def test_list_channels_ordered_by_id(self, client):
        _login(client)
        for i in range(3):
            client.post(
                f"{BASE}/channels",
                json={
                    "type": "discord",
                    "name": f"Channel {i}",
                    "settings": {
                        "webhook_url": "https://discord.com/api/webhooks/123/abc"
                    },
                },
            )
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        ids = [ch["id"] for ch in resp.json()["items"]]
        assert ids == sorted(ids)

    def test_list_channels_empty(self, client):
        _login(client)
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        assert resp.json()["items"] == []

    def test_update_channel(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Old name",
                "settings": {
                    "webhook_url": "https://discord.com/api/webhooks/123/abc"
                },
            },
        )
        ch_id = resp.json()["id"]
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"name": "New name", "enabled": False},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["name"] == "New name"
        assert data["enabled"] is False
        # webhook_url is secret, settings stays empty
        assert data["settings"] == {}

    def test_delete_channel(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "To delete",
                "settings": {"url": "https://example.com/hook"},
            },
        )
        ch_id = resp.json()["id"]
        resp = client.delete(f"{BASE}/channels/{ch_id}")
        assert resp.status_code == 204
        # Verify it's gone from the list (GET /channels/{id} was removed)
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        ids = [ch["id"] for ch in resp.json()["items"]]
        assert ch_id not in ids

    def test_delete_nonexistent(self, client):
        _login(client)
        resp = client.delete(f"{BASE}/channels/99999")
        assert resp.status_code == 404

    def test_update_nonexistent(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/channels/99999",
            json={"name": "ghost"},
        )
        assert resp.status_code == 404

    def test_update_events(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Events test",
                "settings": {"topic": "test"},
                "events": ["grabbed"],
            },
        )
        ch_id = resp.json()["id"]
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"events": ["grabbed", "imported", "requested"]},
        )
        assert resp.status_code == 200
        assert resp.json()["events"] == ["grabbed", "imported", "requested"]
        assert resp.json()["settings"] == {"topic": "test"}


class TestForbidden:
    """Requester and manager get 403 on every notification route."""

    @pytest.mark.parametrize(
        "role",
        [Role.REQUESTER, Role.MANAGER],
    )
    @pytest.mark.parametrize(
        "method,path",
        [
            ("GET", f"{BASE}/channels"),
            ("POST", f"{BASE}/channels"),
            ("PUT", f"{BASE}/channels/1"),
            ("DELETE", f"{BASE}/channels/1"),
            ("GET", f"{BASE}/settings"),
            ("PUT", f"{BASE}/settings"),
        ],
    )
    def test_forbidden(self, client, role, method, path):
        _login(client, role=role, name=f"user_{role.value}")
        if method == "POST":
            resp = client.post(path, json={})
        elif method == "PUT":
            resp = client.put(path, json={})
        elif method == "DELETE":
            resp = client.delete(path)
        else:
            resp = client.get(path)
        assert resp.status_code == 403


class TestValidation:
    """Various 422 validation errors."""

    def test_unknown_type(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "slack",
                "name": "Slack",
                "settings": {},
            },
        )
        assert resp.status_code == 422

    def test_unknown_event(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Bad event",
                "settings": {
                    "webhook_url": "https://discord.com/api/webhooks/123/abc"
                },
                "events": ["nonexistent"],
            },
        )
        assert resp.status_code == 422

    def test_bad_discord_url(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Bad URL",
                "settings": {"webhook_url": "https://example.com/webhook"},
            },
        )
        assert resp.status_code == 422

    def test_ftp_webhook_url(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "FTP webhook",
                "settings": {"url": "ftp://example.com/hook"},
            },
        )
        assert resp.status_code == 422

    def test_bad_ntfy_topic_space(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Bad topic",
                "settings": {"topic": "a b"},
            },
        )
        assert resp.status_code == 422

    def test_ntfy_topic_too_long(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Long topic",
                "settings": {"topic": "a" * 65},
            },
        )
        assert resp.status_code == 422

    def test_ntfy_topic_trailing_newline(self, client):
        """A topic with a trailing newline must be rejected (fullmatch)."""
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Newline topic",
                "settings": {"topic": "abc\n"},
            },
        )
        assert resp.status_code == 422

    def test_unknown_settings_key(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Extra key",
                "settings": {
                    "webhook_url": "https://discord.com/api/webhooks/123/abc",
                    "extra_key": "value",
                },
            },
        )
        assert resp.status_code == 422

    def test_empty_name(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "   ",
                "settings": {
                    "webhook_url": "https://discord.com/api/webhooks/123/abc"
                },
            },
        )
        assert resp.status_code == 422

    def test_missing_required_setting(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "No webhook",
                "settings": {},
            },
        )
        assert resp.status_code == 422


class TestDuplicateEvents:
    """Duplicate events in the request are deduplicated."""

    def test_dedup(self, client):
        _login(client)
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Dedup test",
                "events": ["grabbed", "grabbed", "grabbed", "imported", "imported"],
                "settings": {"topic": "test"},
            },
        )
        assert resp.status_code == 201
        assert resp.json()["events"] == ["grabbed", "imported"]


class TestSecretsNotExposed:
    """Secret values never appear in JSON responses or the DB."""

    def test_secret_not_in_post_response(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/secret-abc"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret test",
                "settings": {"webhook_url": secret_value},
            },
        )
        assert resp.status_code == 201
        # The webhook_url should NOT appear in the response
        response_text = resp.text
        assert secret_value not in response_text

    def test_secret_not_in_get_list_response(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/secret-abc"
        client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret test",
                "settings": {"webhook_url": secret_value},
            },
        )
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        assert secret_value not in resp.text

    def test_secret_not_in_put_response(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/secret-abc"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret test",
                "settings": {"webhook_url": secret_value},
            },
        )
        ch_id = resp.json()["id"]
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"name": "Updated"},
        )
        assert resp.status_code == 200
        assert secret_value not in resp.text

    def test_secret_not_in_list_response(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/secret-abc"
        client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret test",
                "settings": {"webhook_url": secret_value},
            },
        )
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        assert secret_value not in resp.text

    def test_secret_not_in_db_plain(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/secret-abc"
        client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret test",
                "settings": {"webhook_url": secret_value},
            },
        )
        with client.app.state.session_factory() as db_session:
            ch = db_session.execute(
                select(NotificationChannel)
            ).scalar_one()
            # secrets_encrypted column should not contain the plain secret
            assert secret_value not in (ch.secrets_encrypted or "")


class TestPUTKeepsSecret:
    """PUT with a secret field omitted or empty keeps the saved value."""

    def test_put_discord_empty_settings_keeps_secret(self, client):
        """PUT with settings={} on discord channel keeps saved webhook_url."""
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/old-secret"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret keep",
                "settings": {"webhook_url": secret_value},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        # PUT with empty settings dict
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={
                "name": "Updated name",
                "enabled": True,
                "events": [],
                "settings": {},
            },
        )
        assert resp.status_code == 200

        # Verify the secret is still saved by decrypting
        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["webhook_url"] == secret_value

    def test_put_webhook_empty_settings_keeps_secret(self, client):
        """PUT with settings={} on webhook channel keeps saved url."""
        _login(client)
        secret_value = "https://example.com/old-webhook"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "Secret keep",
                "settings": {"url": secret_value},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        # PUT with empty settings dict
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={
                "name": "Updated name",
                "enabled": True,
                "events": [],
                "settings": {},
            },
        )
        assert resp.status_code == 200

        # Verify the secret is still saved
        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["url"] == secret_value

    def test_put_ntfy_keeps_token(self, client):
        """PUT with ntfy topic keeps saved token."""
        _login(client)
        old_token = "old-token-12345"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "ntfy",
                "name": "Ntfy keep token",
                "settings": {"topic": "old-topic", "token": old_token},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        # PUT with new topic, no token
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"settings": {"topic": "new-topic"}},
        )
        assert resp.status_code == 200
        assert resp.json()["settings"] == {"topic": "new-topic"}
        assert resp.json()["secrets_set"] == ["token"]

        # Verify the token is still saved
        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["token"] == old_token

    def test_put_omits_secret_keeps_old(self, client):
        _login(client)
        secret_value = "https://discord.com/api/webhooks/123/old-secret"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "discord",
                "name": "Secret keep",
                "settings": {"webhook_url": secret_value},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        # PUT without changing settings
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"name": "Updated name"},
        )
        assert resp.status_code == 200

        # Verify the secret is still saved by decrypting
        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["webhook_url"] == secret_value

    def test_put_empty_secret_keeps_old(self, client):
        _login(client)
        secret_value = "https://example.com/old-webhook"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "Secret keep",
                "settings": {"url": secret_value},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        # PUT with empty string for the secret field
        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"settings": {"url": ""}},
        )
        assert resp.status_code == 200

        # Verify the secret is still saved
        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["url"] == secret_value

    def test_put_replaces_secret(self, client):
        _login(client)
        old_secret = "https://example.com/old-webhook"
        new_secret = "https://example.com/new-webhook"
        resp = client.post(
            f"{BASE}/channels",
            json={
                "type": "webhook",
                "name": "Secret replace",
                "settings": {"url": old_secret},
            },
        )
        assert resp.status_code == 201
        ch_id = resp.json()["id"]

        resp = client.put(
            f"{BASE}/channels/{ch_id}",
            json={"settings": {"url": new_secret}},
        )
        assert resp.status_code == 200

        with client.app.state.session_factory() as db_session:
            ch = db_session.get(NotificationChannel, ch_id)
            secret_box: SecretBox = client.app.state.secret_box
            decrypted = secret_box.decrypt(ch.secrets_encrypted)
            data = json.loads(decrypted)
            assert data["url"] == new_secret


class TestSettings:
    """ntfy_base_url settings endpoint, persisted via SettingsStore."""

    def test_default_value(self, client):
        _login(client)
        resp = client.get(f"{BASE}/settings")
        assert resp.status_code == 200
        assert resp.json()["ntfy_base_url"] == "https://ntfy.sh"

    def test_put_strips_trailing_slash(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com/"},
        )
        assert resp.status_code == 200
        assert resp.json()["ntfy_base_url"] == "https://ntfy.example.com"

    def test_put_no_scheme_422(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "ntfy.sh"},
        )
        assert resp.status_code == 422

    def test_put_persists_via_settings_store(self, client):
        """PUT /settings, then read it back through a fresh SettingsStore."""
        _login(client)
        new_url = "https://ntfy.example.com/"
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": new_url},
        )
        assert resp.status_code == 200

        # Read back through a fresh SettingsStore on a new session
        with client.app.state.session_factory() as db_session:
            store = SettingsStore(
                db_session, client.app.state.secret_box
            )
            stored = store.get("notifications.ntfy_base_url")
            assert stored == "https://ntfy.example.com"

    def test_put_valid_url(self, client):
        _login(client)
        resp = client.put(
            f"{BASE}/settings",
            json={"ntfy_base_url": "https://ntfy.example.com/"},
        )
        assert resp.status_code == 200
        # GET should return the stripped version
        resp = client.get(f"{BASE}/settings")
        assert resp.status_code == 200
        assert resp.json()["ntfy_base_url"] == "https://ntfy.example.com"


class TestOrder:
    """GET /channels returns items ordered by id."""

    def test_list_ordered_by_id(self, client):
        _login(client)
        # Create 3 channels
        for i in range(3):
            client.post(
                f"{BASE}/channels",
                json={
                    "type": "discord",
                    "name": f"Channel {i}",
                    "settings": {
                        "webhook_url": "https://discord.com/api/webhooks/123/abc"
                    },
                },
            )
        resp = client.get(f"{BASE}/channels")
        assert resp.status_code == 200
        ids = [ch["id"] for ch in resp.json()["items"]]
        assert ids == sorted(ids)
