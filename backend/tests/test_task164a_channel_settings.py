"""Task 164a — Pushover and Discord settings validation (Gitea #56)."""

import pytest
from sqlalchemy import select

from all_togetharr.notifications.schemas import validate_settings
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
BASE = "/api/v1/notifications"
UK = "u" * 30
AT = "a" * 30


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        if (
            db_session.scalar(select(User.id).where(User.name_key == name.casefold()))
            is None
        ):
            create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    assert (
        client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD}).status_code
        == 200
    )


# ── 1. Pushover accepts valid settings ──────────────────────────────────


def test_pushover_minimal_settings_returned_unchanged():
    settings = {"user_key": UK, "app_token": AT}
    assert validate_settings("pushover", settings) == settings


def test_pushover_all_optional_fields():
    settings = {
        "user_key": UK,
        "app_token": AT,
        "device": "phone",
        "priority": "1",
        "sound": "pushover",
    }
    assert validate_settings("pushover", settings) == settings


@pytest.mark.parametrize("priority", [-2, -1, 0, 1, "-2", "-1", "0", "1", ""])
def test_pushover_priority_values_accepted(priority):
    settings = {"user_key": UK, "app_token": AT, "priority": priority}
    assert validate_settings("pushover", settings) is settings


# ── 2. Pushover rejects invalid values ──────────────────────────────────


@pytest.mark.parametrize(
    "bad_key",
    [
        "u" * 29,  # 29 chars
        "u" * 31,  # 31 chars
        "u" * 29 + "-",  # dash not allowed
        "u" * 30 + "\n",  # trailing newline
    ],
)
def test_pushover_user_key_format_rejected(bad_key):
    with pytest.raises(ValueError):
        validate_settings("pushover", {"user_key": bad_key, "app_token": AT})


def test_pushover_app_token_with_symbol_rejected():
    with pytest.raises(ValueError):
        validate_settings("pushover", {"user_key": UK, "app_token": "a" * 29 + "!"})


@pytest.mark.parametrize("priority", [2, "2", -3, "high", "1.0", True])
def test_pushover_priority_rejected(priority):
    with pytest.raises(ValueError):
        validate_settings("pushover", {"user_key": UK, "app_token": AT, "priority": priority})


@pytest.mark.parametrize("field", ["device", "sound"])
def test_pushover_long_device_or_sound_rejected(field):
    with pytest.raises(ValueError):
        validate_settings(
            "pushover",
            {"user_key": UK, "app_token": AT, field: "x" * 101},
        )


def test_pushover_missing_app_token():
    with pytest.raises(ValueError, match="Missing required setting: app_token"):
        validate_settings("pushover", {"user_key": UK})


def test_pushover_unknown_key():
    with pytest.raises(ValueError):
        validate_settings(
            "pushover", {"user_key": UK, "app_token": AT, "url": "https://x"}
        )


# ── 3. Error message never contains the bad key ─────────────────────────


def test_pushover_bad_key_value_never_in_error_message():
    bad = "SECRETKEY" + "x" * 5
    with pytest.raises(ValueError) as exc:
        validate_settings("pushover", {"user_key": bad, "app_token": AT})
    assert "SECRETKEY" not in str(exc.value)


# ── 4. skip_required handling ───────────────────────────────────────────


def test_pushover_skip_required_user_key_passes_with_valid_token():
    settings = {"app_token": AT}
    assert validate_settings("pushover", settings, skip_required=["user_key"]) is settings


def test_pushover_skip_required_user_key_still_validates_app_token():
    with pytest.raises(ValueError):
        validate_settings(
            "pushover", {"app_token": "bad"}, skip_required=["user_key"]
        )


# ── 5. Discord username and avatar_url ──────────────────────────────────


def test_discord_username_and_avatar_url_accepted():
    settings = {
        "webhook_url": "https://discord.com/api/webhooks/1/a",
        "username": "Bot",
        "avatar_url": "https://x.test/a.png",
    }
    assert validate_settings("discord", settings) is settings


def test_discord_long_username_rejected():
    with pytest.raises(ValueError):
        validate_settings(
            "discord",
            {"webhook_url": "https://discord.com/api/webhooks/1/a", "username": "x" * 81},
        )


def test_discord_avatar_url_must_be_https():
    with pytest.raises(ValueError):
        validate_settings(
            "discord",
            {"webhook_url": "https://discord.com/api/webhooks/1/a", "avatar_url": "http://x.test/a.png"},
        )


def test_discord_empty_avatar_url_accepted():
    settings = {"webhook_url": "https://discord.com/api/webhooks/1/a", "avatar_url": ""}
    assert validate_settings("discord", settings) is settings


def test_discord_avatar_checked_even_when_webhook_url_skipped():
    with pytest.raises(ValueError):
        validate_settings(
            "discord", {"avatar_url": "ftp://x"}, skip_required=["webhook_url"]
        )


# ── 6. Route: POST stores pushover secrets out of the public settings ───


def test_route_pushover_create_splits_secrets(client):
    _login(client)
    resp = client.post(
        f"{BASE}/channels",
        json={
            "type": "pushover",
            "name": "Phone",
            "events": ["available"],
            "settings": {"user_key": UK, "app_token": AT, "priority": "1"},
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["settings"] == {"priority": "1"}
    assert sorted(body["secrets_set"]) == ["app_token", "user_key"]
    assert UK not in resp.text
    assert AT not in resp.text

    resp = client.get(f"{BASE}/channels")
    assert resp.status_code == 200
    assert UK not in resp.text
    assert AT not in resp.text


# ── 7. Route: POST error does not echo the secret value ─────────────────


def test_route_pushover_bad_key_error_does_not_echo_value(client):
    _login(client)
    bad = "SECRETKEY" + "x" * 5
    resp = client.post(
        f"{BASE}/channels",
        json={
            "type": "pushover",
            "name": "Phone",
            "events": ["available"],
            "settings": {"user_key": bad, "app_token": AT},
        },
    )
    assert resp.status_code == 422
    assert "SECRETKEY" not in resp.text


# ── 8. Route: PUT with empty secrets keeps saved values ─────────────────


def test_route_pushover_put_empty_secrets_keeps_saved(client):
    _login(client)
    create = client.post(
        f"{BASE}/channels",
        json={
            "type": "pushover",
            "name": "Phone",
            "events": ["available"],
            "settings": {"user_key": UK, "app_token": AT},
        },
    )
    assert create.status_code == 201
    channel_id = create.json()["id"]

    resp = client.put(
        f"{BASE}/channels/{channel_id}",
        json={"settings": {"user_key": "", "app_token": "", "sound": "magic"}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["settings"] == {"sound": "magic"}
    assert sorted(body["secrets_set"]) == ["app_token", "user_key"]
