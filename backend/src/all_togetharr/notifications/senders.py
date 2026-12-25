"""Notification senders for Discord, ntfy, Pushover, and generic webhook."""

from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
EVENT_COLORS = {
    "available": 0x2ECC71,
    "imported": 0x2ECC71,
    "grabbed": 0x3498DB,
    "requested": 0x3498DB,
    "download_failed": 0xE74C3C,
    "import_failed": 0xE74C3C,
    "health_issue": 0xE67E22,
}
DEFAULT_COLOR = 0x95A5A6


@dataclass(frozen=True)
class Message:
    event: str
    title: str
    body: str
    poster_url: str | None = None
    fields: tuple[tuple[str, str], ...] = ()
    url: str | None = None


class NotificationError(Exception):
    """Raised when a notification send fails.

    The reason must NEVER contain a webhook URL, topic URL or token
    because those are secrets.
    """


def send(
    channel_type: str,
    public_settings: dict,
    secrets: dict,
    ntfy_base_url: str,
    message: Message,
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Send *message* through the given channel type.

    Raises ``NotificationError`` on non-2xx HTTP or connection failure.
    """
    with httpx.Client(timeout=10, transport=transport) as client:
        try:
            if channel_type == "discord":
                _send_discord(client, public_settings, secrets, message)
            elif channel_type == "ntfy":
                _send_ntfy(client, public_settings, secrets, ntfy_base_url, message)
            elif channel_type == "pushover":
                _send_pushover(client, public_settings, secrets, message)
            elif channel_type == "webhook":
                _send_webhook(client, secrets, message)
            else:
                raise NotificationError(f"Unknown channel type: {channel_type}")
        except httpx.HTTPError:
            raise NotificationError("Couldn't reach the server") from None


def _send_discord(
    client: httpx.Client, public_settings: dict, secrets: dict, message: Message
) -> None:
    url = secrets["webhook_url"]
    embed: dict = {
        "title": message.title[:256],
        "description": message.body[:4096],
        "color": EVENT_COLORS.get(message.event, DEFAULT_COLOR),
        "footer": {"text": "all-togetharr"},
        "timestamp": datetime.now(UTC).isoformat(),
    }
    if message.poster_url and message.poster_url.startswith("https://"):
        embed["thumbnail"] = {"url": message.poster_url}
    if message.fields:
        embed["fields"] = [
            {"name": name[:256], "value": value[:1024], "inline": True}
            for name, value in message.fields
        ]
    if message.url:
        embed["url"] = message.url
    payload: dict = {"embeds": [embed]}
    username = public_settings.get("username")
    if isinstance(username, str) and username:
        payload["username"] = username
    avatar_url = public_settings.get("avatar_url")
    if isinstance(avatar_url, str) and avatar_url:
        payload["avatar_url"] = avatar_url
    resp = client.post(url, json=payload)
    if not resp.is_success:
        raise NotificationError(f"HTTP {resp.status_code}")


def _send_pushover(
    client: httpx.Client, public_settings: dict, secrets: dict, message: Message
) -> None:
    data: dict[str, str] = {
        "token": secrets["app_token"],
        "user": secrets["user_key"],
        "title": message.title[:250],
        "message": message.body[:1024],
    }
    device = public_settings.get("device")
    if isinstance(device, str) and device:
        data["device"] = device
    sound = public_settings.get("sound")
    if isinstance(sound, str) and sound:
        data["sound"] = sound
    priority = public_settings.get("priority")
    if priority is not None and str(priority) != "":
        data["priority"] = str(priority)
    resp = client.post(PUSHOVER_URL, data=data)
    if not resp.is_success:
        raise NotificationError(f"HTTP {resp.status_code}")
    try:
        ok = resp.json().get("status") == 1
    except Exception:
        ok = False
    if not ok:
        raise NotificationError("Pushover rejected the message")


def _send_ntfy(
    client: httpx.Client,
    public_settings: dict,
    secrets: dict,
    ntfy_base_url: str,
    message: Message,
) -> None:
    topic = public_settings["topic"]
    url = f"{ntfy_base_url}/{topic}"
    headers: dict[str, str] = {"Title": message.title}
    token = secrets.get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    resp = client.post(url, content=message.body, headers=headers)
    if not resp.is_success:
        raise NotificationError(f"HTTP {resp.status_code}")


def _send_webhook(
    client: httpx.Client, secrets: dict, message: Message
) -> None:
    url = secrets["url"]
    resp = client.post(
        url,
        json={
            "event": message.event,
            "title": message.title,
            "message": message.body,
        },
    )
    if not resp.is_success:
        raise NotificationError(f"HTTP {resp.status_code}")
