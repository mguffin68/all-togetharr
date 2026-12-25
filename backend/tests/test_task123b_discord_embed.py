"""Task 123b — Discord embed fields and link URL on Message (Gitea #56 follow-up).

Covers the ``fields`` and ``url`` additions to ``Message`` and their rendering
in the Discord embed, plus the guarantee that the other senders (ntfy,
Pushover, generic webhook) ignore the new fields entirely.
"""

import json
from urllib.parse import parse_qs

import httpx

from all_togetharr.notifications.senders import Message, send

WEBHOOK = "https://discord.com/api/webhooks/1/2"
NTFY_BASE = "https://ntfy.sh"
PUSHOVER_URL = "https://api.pushover.net/1/messages.json"


# ── Helpers (pattern from tests/test_task164b_senders.py) ───────────────────


def _recording_transport(recorded, response):
    def handler(request):
        recorded.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    return httpx.MockTransport(handler)


def _send_discord(recorded, response, message, public=None):
    transport = _recording_transport(recorded, response)
    send(
        "discord",
        public if public is not None else {},
        {"webhook_url": WEBHOOK},
        NTFY_BASE,
        message,
        transport=transport,
    )
    return json.loads(recorded[0].content)


def _send_ntfy(recorded, response, message, public=None, secrets=None):
    transport = _recording_transport(recorded, response)
    send(
        "ntfy",
        public if public is not None else {"topic": "mytopic"},
        secrets if secrets is not None else {},
        NTFY_BASE,
        message,
        transport=transport,
    )
    return recorded[0]


def _send_pushover(recorded, response, message, public=None):
    transport = _recording_transport(recorded, response)
    send(
        "pushover",
        public if public is not None else {},
        {"user_key": "u" * 30, "app_token": "a" * 30},
        NTFY_BASE,
        message,
        transport=transport,
    )
    return recorded[0]


def _send_webhook(recorded, response, message, secrets=None):
    transport = _recording_transport(recorded, response)
    send(
        "webhook",
        {},
        secrets if secrets is not None else {"url": "https://hooks.example.com/x"},
        NTFY_BASE,
        message,
        transport=transport,
    )
    return json.loads(recorded[0].content)


# ── 1. Message dataclass: new fields default and positional order ───────────


def test_message_new_fields_default_to_empty():
    msg = Message("available", "T", "B")
    assert msg.fields == ()
    assert msg.url is None


def test_message_positional_construction_preserved():
    # poster_url stays the 4th positional argument (164b/79a2 call it that way).
    msg = Message("available", "T", "B", "https://image.tmdb.org/t/p/w342/x.jpg")
    assert msg.event == "available"
    assert msg.title == "T"
    assert msg.body == "B"
    assert msg.poster_url == "https://image.tmdb.org/t/p/w342/x.jpg"
    assert msg.fields == ()
    assert msg.url is None


def test_message_keyword_fields_and_url():
    msg = Message(
        "available", "T", "B",
        fields=(("Quality", "2160p"), ("Indexer", "NZBGeek")),
        url="https://media.example.com/titles/42",
    )
    assert msg.fields == (("Quality", "2160p"), ("Indexer", "NZBGeek"))
    assert msg.url == "https://media.example.com/titles/42"


# ── 2. Discord embed: fields render ──────────────────────────────────────────


def test_discord_embed_renders_fields():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message(
            "available", "New", "Body",
            fields=(("Quality", "2160p"), ("Indexer", "NZBGeek"), ("Size", "12.5 GB")),
        ),
    )
    embed = data["embeds"][0]
    assert embed["fields"] == [
        {"name": "Quality", "value": "2160p", "inline": True},
        {"name": "Indexer", "value": "NZBGeek", "inline": True},
        {"name": "Size", "value": "12.5 GB", "inline": True},
    ]


def test_discord_embed_field_value_truncated_to_1024():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", fields=(("Key", "v" * 2000),)),
    )
    value = data["embeds"][0]["fields"][0]["value"]
    assert len(value) == 1024
    assert value == "v" * 1024


def test_discord_embed_field_name_truncated_to_256():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", fields=(("n" * 300, "v"),)),
    )
    name = data["embeds"][0]["fields"][0]["name"]
    assert len(name) == 256
    assert name == "n" * 256


def test_discord_embed_renders_url():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", url="https://media.example.com/titles/42"),
    )
    assert data["embeds"][0]["url"] == "https://media.example.com/titles/42"


# ── 3. Discord embed: keys omitted when unset (today's payload shape) ───────


def test_discord_embed_omits_fields_when_empty():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", fields=()),
    )
    assert "fields" not in data["embeds"][0]


def test_discord_embed_omits_url_when_none():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", url=None),
    )
    assert "url" not in data["embeds"][0]


def test_discord_embed_shape_unchanged_without_fields_or_url():
    # The default Message still produces exactly today's embed keys.
    recorded = []
    data = _send_discord(recorded, httpx.Response(200), Message("available", "T", "B"))
    embed = data["embeds"][0]
    assert set(embed) == {"title", "description", "color", "footer", "timestamp"}
    assert embed["title"] == "T"
    assert embed["description"] == "B"
    assert embed["color"] == 0x2ECC71
    assert embed["footer"] == {"text": "all-togetharr"}


def test_discord_embed_with_poster_and_fields_no_url_key():
    # poster_url still renders the thumbnail; fields render; url stays absent.
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message(
            "available", "New", "Body",
            "https://image.tmdb.org/t/p/w342/x.jpg",
            (("Quality", "2160p"),),
        ),
    )
    embed = data["embeds"][0]
    assert embed["thumbnail"] == {"url": "https://image.tmdb.org/t/p/w342/x.jpg"}
    assert embed["fields"] == [{"name": "Quality", "value": "2160p", "inline": True}]
    assert "url" not in embed


# ── 4. Discord thumbnail gating unchanged ────────────────────────────────────


def test_discord_thumbnail_absent_for_non_https():
    recorded = []
    data = _send_discord(
        recorded,
        httpx.Response(200),
        Message("available", "T", "B", "http://x/a.jpg"),
    )
    assert "thumbnail" not in data["embeds"][0]


# ── 5. Other senders ignore fields/url entirely ─────────────────────────────


def test_ntfy_ignores_fields_and_url():
    recorded = []
    request = _send_ntfy(
        recorded,
        httpx.Response(200),
        Message(
            "available", "T", "B",
            fields=(("Quality", "2160p"),),
            url="https://media.example.com/titles/42",
        ),
    )
    assert request.url.path == "/mytopic"
    assert request.headers["title"] == "T"
    assert request.content == b"B"
    assert b"Quality" not in request.content
    assert b"media.example.com" not in request.content


def test_pushover_ignores_fields_and_url():
    recorded = []
    request = _send_pushover(
        recorded,
        httpx.Response(200, json={"status": 1}),
        Message(
            "available", "T", "B",
            fields=(("Quality", "2160p"),),
            url="https://media.example.com/titles/42",
        ),
    )
    form = parse_qs(request.content.decode(), keep_blank_values=True)
    assert form["title"][0] == "T"
    assert form["message"][0] == "B"
    assert "fields" not in form
    assert "url" not in form


def test_webhook_ignores_fields_and_url():
    recorded = []
    data = _send_webhook(
        recorded,
        httpx.Response(200),
        Message(
            "available", "T", "B",
            fields=(("Quality", "2160p"),),
            url="https://media.example.com/titles/42",
        ),
    )
    assert data == {"event": "available", "title": "T", "message": "B"}
