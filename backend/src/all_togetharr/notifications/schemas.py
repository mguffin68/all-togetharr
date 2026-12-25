"""Notification channel schemas, event list, and validation helpers."""

import re
from typing import Any

from pydantic import BaseModel

from all_togetharr.platform.settings_store import SettingsStore

# ── Event list (exact order from the contract) ──────────────────────────

EVENTS = [
    "requested",
    "grabbed",
    "imported",
    "upgrade",
    "available",
    "download_failed",
    "download_warning",
    "import_failed",
    "deleted",
    "health_issue",
]

# ── Per-type field definitions ──────────────────────────────────────────
# (field_name, is_secret, is_required)

TYPE_FIELDS: dict[str, list[tuple[str, bool, bool]]] = {
    "discord": [
        ("webhook_url", True, True),
        ("username", False, False),
        ("avatar_url", False, False),
    ],
    "ntfy": [
        ("topic", False, True),
        ("token", True, False),
    ],
    "webhook": [
        ("url", True, True),
    ],
    "pushover": [
        ("user_key", True, True),
        ("app_token", True, True),
        ("device", False, False),
        ("priority", False, False),
        ("sound", False, False),
    ],
}

# ── Pydantic models ─────────────────────────────────────────────────────


class ChannelCreateBody(BaseModel):
    type: str
    name: str
    enabled: bool = True
    events: list[str] = []
    settings: dict[str, Any] = {}


class ChannelUpdateBody(BaseModel):
    name: str | None = None
    enabled: bool | None = None
    events: list[str] | None = None
    settings: dict[str, Any] | None = None


class ChannelResponse(BaseModel):
    id: int
    type: str
    name: str
    enabled: bool
    events: list[str]
    settings: dict[str, Any]
    secrets_set: list[str]
    created_at: str


class SettingsResponse(BaseModel):
    ntfy_base_url: str
    app_url: str = ""


class SettingsUpdateBody(BaseModel):
    ntfy_base_url: str
    app_url: str = ""


def get_ntfy_base_url(store: SettingsStore) -> str:
    """Return the ntfi_base_url from SettingsStore, with default."""
    try:
        return store.get("notifications.ntfy_base_url")
    except Exception:
        return "https://ntfy.sh"


def get_app_url(store: SettingsStore) -> str:
    """Return the app base URL used to build notification links.

    An empty string (the default, and the value returned when the setting is
    missing or unreadable) means "no link": callers omit the URL entirely.
    """
    try:
        return store.get("notifications.app_url") or ""
    except Exception:
        return ""


# ── Validation helpers ──────────────────────────────────────────────────

_DISCORD_URL_RE = re.compile(
    r"^https://(discord|discordapp)\.com/api/webhooks/"
)

#: ntfy topic names: 1 to 64 letters, numbers, ``-`` or ``_``. A URL or
#: anything holding ``/``, ``:`` or ``.`` is rejected, so a topic can never
#: point the server at another host or path.
NTFY_TOPIC_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"
NTFY_TOPIC_MESSAGE = "Use 1 to 64 letters, numbers, - or _."

_NTFT_TOPIC_RE = re.compile(NTFY_TOPIC_PATTERN)

_PUSHOVER_KEY_RE = re.compile(r"^[A-Za-z0-9]{30}$")
_PUSHOVER_PRIORITY_RE = re.compile(r"^-?[0-9]$")


def is_valid_ntfy_topic(value: str) -> bool:
    """Return True when value is a valid ntfy topic name."""
    return _NTFT_TOPIC_RE.fullmatch(value) is not None


def validate_channel_type(value: str) -> str:
    """Raise ValueError if the type is unknown."""
    if value not in TYPE_FIELDS:
        raise ValueError(f"Unknown channel type: {value}")
    return value


def validate_events(events: list[str]) -> list[str]:
    """Raise ValueError if any event is unknown; deduplicate."""
    seen: set[str] = set()
    deduped: list[str] = []
    for e in events:
        if e not in EVENTS:
            raise ValueError(f"Unknown event: {e}")
        if e not in seen:
            seen.add(e)
            deduped.append(e)
    return deduped


def validate_settings(
    channel_type: str,
    settings: dict[str, Any],
    skip_required: list[str] | None = None,
) -> dict[str, Any]:
    """Validate settings dict for a channel type.

    - Unknown keys raise ValueError.
    - Required fields must be present (unless in skip_required).
    - Field-specific rules are enforced.
    """
    fields = TYPE_FIELDS[channel_type]
    known_keys = {f[0] for f in fields}
    skip_required = set(skip_required or [])

    # Unknown keys
    for key in settings:
        if key not in known_keys:
            raise ValueError(f"Unknown settings key for {channel_type}: {key}")

    # Required fields
    for field_name, _secret, required in fields:
        if required and field_name not in settings and field_name not in skip_required:
            raise ValueError(f"Missing required setting: {field_name}")

    # Field-specific validation (skip if field is in skip_required)
    if channel_type == "discord":
        if "webhook_url" not in skip_required:
            url = settings.get("webhook_url", "")
            if not _DISCORD_URL_RE.match(url):
                raise ValueError(
                    "discord webhook_url must start with "
                    "https://discord.com/api/webhooks/ or "
                    "https://discordapp.com/api/webhooks/"
                )
        username = settings.get("username")
        if username is not None and username != "":
            if not isinstance(username, str) or len(username) > 80:
                raise ValueError(
                    "discord username must be at most 80 characters"
                )
        avatar_url = settings.get("avatar_url")
        if avatar_url is not None and avatar_url != "":
            if not isinstance(avatar_url, str) or not avatar_url.startswith("https://"):
                raise ValueError("discord avatar_url must start with https://")

    elif channel_type == "ntfy" and "topic" not in skip_required:
        topic = settings.get("topic", "")
        if not _NTFT_TOPIC_RE.fullmatch(topic):
            raise ValueError(
                "ntfy topic must match ^[A-Za-z0-9_-]{1,64}$"
            )

    elif channel_type == "webhook" and "url" not in skip_required:
        url = settings.get("url", "")
        if not (url.startswith("http://") or url.startswith("https://")):
            raise ValueError("webhook url must start with http:// or https://")

    elif channel_type == "pushover":
        for field in ("user_key", "app_token"):
            if field in settings:
                value = settings[field]
                if not isinstance(value, str) or _PUSHOVER_KEY_RE.fullmatch(value) is None:
                    raise ValueError(f"pushover {field} must be 30 letters or numbers")
        if "priority" in settings:
            priority = settings["priority"]
            if priority is None or priority == "":
                pass
            else:
                if isinstance(priority, bool):
                    raise ValueError("pushover priority must be -2, -1, 0 or 1")
                if isinstance(priority, int):
                    prio = priority
                elif (
                    isinstance(priority, str)
                    and _PUSHOVER_PRIORITY_RE.fullmatch(priority) is not None
                ):
                    prio = int(priority)
                else:
                    raise ValueError("pushover priority must be -2, -1, 0 or 1")
                if not -2 <= prio <= 1:
                    raise ValueError("pushover priority must be -2, -1, 0 or 1")
        for field in ("device", "sound"):
            if field in settings:
                value = settings[field]
                if not isinstance(value, str) or len(value) > 100:
                    raise ValueError(f"pushover {field} must be at most 100 characters")

    return settings


def split_settings(
    validated_settings: dict[str, Any], channel_type: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split validated settings into (public, secrets) dicts.

    Returns two dicts: public fields and secret fields.
    """
    fields = TYPE_FIELDS[channel_type]
    public: dict[str, Any] = {}
    secrets: dict[str, Any] = {}
    for field_name, is_secret, _required in fields:
        if field_name in validated_settings:
            if is_secret:
                secrets[field_name] = validated_settings[field_name]
            else:
                public[field_name] = validated_settings[field_name]
    return public, secrets
