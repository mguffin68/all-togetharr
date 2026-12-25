"""Task 164b — Pushover sender and Discord embeds."""

import json
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest

from all_togetharr.notifications.senders import (
    DEFAULT_COLOR,
    EVENT_COLORS,
    Message,
    NotificationError,
    send,
)

UK = "u" * 30
AT = "a" * 30
PUSHOVER_SECRETS = {"user_key": UK, "app_token": AT}
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
WEBHOOK = "https://discord.com/api/webhooks/1/2"


def _recording_transport(recorded, response):
    def handler(request):
        recorded.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    return httpx.MockTransport(handler)


def _send_pushover(recorded, response, public=None, message=None):
    transport = _recording_transport(recorded, response)
    send(
        "pushover",
        public if public is not None else {},
        PUSHOVER_SECRETS,
        "https://ntfy.sh",
        message if message is not None else Message("available", "T", "B"),
        transport=transport,
    )


def _form(recorded):
    return parse_qs(recorded[0].content.decode(), keep_blank_values=True)


# 1. Pushover payload ---------------------------------------------------------

def test_pushover_posts_form_to_pushover_url():
    recorded = []
    _send_pushover(
        recorded,
        httpx.Response(200, json={"status": 1}),
        public={"device": "phone", "priority": "1", "sound": "magic"},
    )
    assert len(recorded) == 1
    req = recorded[0]
    assert str(req.url) == PUSHOVER_URL
    assert req.headers["content-type"].startswith("application/x-www-form-urlencoded")
    form = _form(recorded)
    assert form["token"] == [AT]
    assert form["user"] == [UK]
    assert form["title"] == ["T"]
    assert form["message"] == ["B"]
    assert form["device"] == ["phone"]
    assert form["priority"] == ["1"]
    assert form["sound"] == ["magic"]
    assert set(form) == {"token", "user", "title", "message", "device", "priority", "sound"}


# 2. Pushover optional fields -------------------------------------------------

def test_pushover_without_optional_fields_sends_only_core_keys():
    recorded = []
    _send_pushover(recorded, httpx.Response(200, json={"status": 1}))
    assert set(_form(recorded)) == {"token", "user", "title", "message"}


def test_pushover_empty_strings_are_omitted():
    recorded = []
    _send_pushover(
        recorded,
        httpx.Response(200, json={"status": 1}),
        public={"device": "", "sound": "", "priority": ""},
    )
    assert set(_form(recorded)) == {"token", "user", "title", "message"}


def test_pushover_priority_zero_is_sent():
    recorded = []
    _send_pushover(
        recorded,
        httpx.Response(200, json={"status": 1}),
        public={"priority": 0},
    )
    assert _form(recorded)["priority"] == ["0"]


# 3. Pushover failures --------------------------------------------------------

@pytest.mark.parametrize(
    "response, expected",
    [
        (httpx.Response(200, json={"status": 0}), "Pushover rejected the message"),
        (httpx.Response(200, content=b"not json"), "Pushover rejected the message"),
        (httpx.Response(200, json=[1]), "Pushover rejected the message"),
        (httpx.Response(400, json={"status": 0}), "HTTP 400"),
    ],
)
def test_pushover_failures(response, expected):
    recorded = []
    with pytest.raises(NotificationError) as exc_info:
        _send_pushover(recorded, response)
    assert str(exc_info.value) == expected
    assert UK not in str(exc_info.value)
    assert AT not in str(exc_info.value)


def test_pushover_connect_error_hides_details():
    recorded = []
    with pytest.raises(NotificationError) as exc_info:
        _send_pushover(recorded, httpx.ConnectError("x"))
    assert str(exc_info.value) == "Couldn't reach the server"
    assert UK not in str(exc_info.value)
    assert AT not in str(exc_info.value)


# 4. Pushover truncation ------------------------------------------------------

def test_pushover_truncates_title_and_body():
    recorded = []
    _send_pushover(
        recorded,
        httpx.Response(200, json={"status": 1}),
        message=Message("available", "t" * 300, "b" * 2000),
    )
    form = _form(recorded)
    assert len(form["message"][0]) == 1024
    assert len(form["title"][0]) == 250


# Discord ---------------------------------------------------------------------

def _send_discord(recorded, response, public=None, message=None):
    transport = _recording_transport(recorded, response)
    send(
        "discord",
        public if public is not None else {},
        {"webhook_url": WEBHOOK},
        "https://ntfy.sh",
        message if message is not None else Message("available", "T", "B"),
        transport=transport,
    )
    return json.loads(recorded[0].content)


# 5. Discord embed ------------------------------------------------------------

def test_discord_sends_embed_with_thumbnail():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        message=Message(
            "available", "New", "Body", "https://image.tmdb.org/t/p/w342/x.jpg"
        ),
    )
    assert "content" not in data
    assert isinstance(data["embeds"], list)
    assert len(data["embeds"]) == 1
    embed = data["embeds"][0]
    assert embed["title"] == "New"
    assert embed["description"] == "Body"
    assert embed["color"] == 0x2ECC71
    assert embed["thumbnail"] == {"url": "https://image.tmdb.org/t/p/w342/x.jpg"}
    assert embed["footer"] == {"text": "all-togetharr"}
    assert datetime.fromisoformat(embed["timestamp"]).tzinfo is not None
    assert "username" not in data
    assert "avatar_url" not in data


# 6. Discord colours ----------------------------------------------------------

@pytest.mark.parametrize(
    "event, expected",
    [
        ("grabbed", 0x3498DB),
        ("requested", 0x3498DB),
        ("download_failed", 0xE74C3C),
        ("import_failed", 0xE74C3C),
        ("health_issue", 0xE67E22),
        ("imported", 0x2ECC71),
        ("test", 0x95A5A6),
    ],
)
def test_discord_event_colours(event, expected):
    recorded = []
    data = _send_discord(
        recorded, httpx.Response(200), message=Message(event, "T", "B")
    )
    assert data["embeds"][0]["color"] == expected
    if event in EVENT_COLORS:
        assert EVENT_COLORS[event] == expected


def test_default_color_is_the_test_colour():
    assert DEFAULT_COLOR == 0x95A5A6


# 7. Discord thumbnail gating -------------------------------------------------

@pytest.mark.parametrize("poster_url", [None, "http://x/a.jpg", "/api/v1/images?src=x"])
def test_discord_thumbnail_absent_for_non_https(poster_url):
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        message=Message("available", "T", "B", poster_url),
    )
    assert "thumbnail" not in data["embeds"][0]


# 8. Discord overrides --------------------------------------------------------

def test_discord_username_and_avatar_overrides():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        public={"username": "Bot", "avatar_url": "https://x.test/a.png"},
    )
    assert data["username"] == "Bot"
    assert data["avatar_url"] == "https://x.test/a.png"


def test_discord_empty_username_and_avatar_omitted():
    recorded = []
    data = _send_discord(
        recorded, httpx.Response(200), public={"username": "", "avatar_url": ""}
    )
    assert "username" not in data
    assert "avatar_url" not in data


# 9. Discord truncation and failure -------------------------------------------

def test_discord_truncates_title_and_body():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        message=Message("available", "t" * 300, "b" * 5000),
    )
    embed = data["embeds"][0]
    assert len(embed["title"]) == 256
    assert len(embed["description"]) == 4096


def test_discord_500_hides_webhook_url():
    recorded = []
    with pytest.raises(NotificationError) as exc_info:
        _send_discord(recorded, httpx.Response(500))
    assert str(exc_info.value) == "HTTP 500"
    assert WEBHOOK not in str(exc_info.value)


# 10. Message default ---------------------------------------------------------

def test_message_poster_url_defaults_to_none():
    assert Message("e", "t", "b").poster_url is None
