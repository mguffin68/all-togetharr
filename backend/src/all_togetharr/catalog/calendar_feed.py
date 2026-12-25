"""Calendar feed: token management and ICS generation.

Functions:

- ``get_or_create_feed_token`` – return the stored feed token,
  creating one if none exists yet.
- ``rotate_feed_token`` – always store a new token.
- ``token_matches`` – verify a candidate against the stored token.
- ``build_ics`` – render a list of calendar items as an RFC 5545
  iCalendar string.
"""

from __future__ import annotations

import hmac
import secrets
from datetime import date, datetime, timedelta

from all_togetharr.platform.settings_store import SettingsStore


def get_or_create_feed_token(store: SettingsStore) -> str:
    """Return the stored feed token, creating one if none exists."""
    token = store.get("calendar.feed_token")
    if token is not None:
        return token
    new_token = secrets.token_urlsafe(32)
    store.set("calendar.feed_token", new_token)
    return new_token


def rotate_feed_token(store: SettingsStore) -> str:
    """Always store a new token and return it."""
    new_token = secrets.token_urlsafe(32)
    store.set("calendar.feed_token", new_token)
    return new_token


def token_matches(store: SettingsStore, candidate: str | None) -> bool:
    """Verify *candidate* against the stored token.

    Returns ``False`` when no token is stored or candidate is empty.
    Never creates a token.
    """
    stored = store.get("calendar.feed_token")
    if stored is None or not candidate:
        return False
    return hmac.compare_digest(stored.encode(), candidate.encode())


def _escape_text(text: str) -> str:
    """Escape text for iCalendar TEXT value.

    Escapes in order: ``\\`` -> ``\\\\``, ``;`` -> ``\\;``,
    ```,` -> ``\\,``, newlines -> ``\\n``.
    """
    text = text.replace("\\", "\\\\")
    text = text.replace(";", "\\;")
    text = text.replace(",", "\\,")
    text = text.replace("\r\n", "\\n")
    text = text.replace("\n", "\\n")
    return text


def _fold_line(line: str) -> list[str]:
    """Fold a content line so no physical line exceeds 75 octets.

    Returns a list of physical lines (without trailing CRLF).
    Continuation lines start with a single space (which counts toward
    the 75-octet limit).  Multi-byte UTF-8 characters are never split.
    """
    raw_bytes = line.encode("utf-8")
    if len(raw_bytes) <= 75:
        return [line]

    parts: list[str] = []
    remaining = raw_bytes
    # First chunk: up to 75 bytes
    cut = 75
    while cut > 0 and (remaining[cut] & 0xC0) == 0x80:
        cut -= 1
    parts.append(remaining[:cut].decode("utf-8"))
    remaining = remaining[cut:]
    # Continuation chunks: up to 74 bytes (leading space counts toward 75)
    while len(remaining) > 74:
        cut = 74
        while cut > 0 and (remaining[cut] & 0xC0) == 0x80:
            cut -= 1
        parts.append(" " + remaining[:cut].decode("utf-8"))
        remaining = remaining[cut:]
    if remaining:
        parts.append(" " + remaining.decode("utf-8") if parts else remaining.decode("utf-8"))

    return parts


def _status_label(status: str) -> str:
    """Map raw status word to the ICS description label."""
    return {
        "downloaded": "Downloaded",
        "downloading": "Downloading",
        "missing": "Missing",
        "unaired": "Upcoming",
        "unmonitored": "Unmonitored",
    }.get(status, status.title())


def build_ics(items: list[dict], *, now: datetime) -> str:
    """Build an RFC 5545 iCalendar string from *items*.

    Parameters
    ----------
    items:
        List of item dicts as returned by ``calendar_items``.
    now:
        Current datetime (used for DTSTAMP).
    """
    stamp = now.strftime("%Y%m%dT%H%M%SZ")

    # All lines in order, using CRLF terminators
    all_lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//All-Togetharr//Calendar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:All-Togetharr",
    ]

    for item in items:
        item_type = item["type"]

        if item_type == "episode":
            uid = f"episode-{item['episode_id']}@all-togetharr"
            ep_name = item.get("episode_name")
            if ep_name:
                summary = f"{item['title_name']} - {item['label']} - {ep_name}"
            else:
                summary = f"{item['title_name']} - {item['label']}"
            year = item.get("year")
        else:
            # movie
            kind = item["kind"]
            uid = f"movie-{item['title_id']}-{kind}@all-togetharr"
            year = item.get("year")
            kind_display = {
                "cinemas": "In cinemas",
                "digital": "Digital release",
                "physical": "Physical release",
            }.get(kind, kind)
            if year:
                summary = f"{item['title_name']} ({year}) - {kind_display}"
            else:
                summary = f"{item['title_name']} - {kind_display}"

        description = _status_label(item["status"])

        # Parse the date string to get the date object
        item_date = date.fromisoformat(item["date"])
        # DTEND is the day after DTSTART (all-day event)
        end_date = item_date + timedelta(days=1)

        all_lines.append("BEGIN:VEVENT")
        all_lines.append(f"UID:{uid}")
        all_lines.append(f"DTSTAMP:{stamp}")
        all_lines.append(f"DTSTART;VALUE=DATE:{item_date.strftime('%Y%m%d')}")
        all_lines.append(f"DTEND;VALUE=DATE:{end_date.strftime('%Y%m%d')}")
        all_lines.append(f"SUMMARY:{_escape_text(summary)}")
        all_lines.append(f"DESCRIPTION:{_escape_text(description)}")
        all_lines.append("TRANSP:TRANSPARENT")
        all_lines.append("END:VEVENT")

    all_lines.append("END:VCALENDAR")

    # Build final output: each physical line ends with CRLF
    output_parts: list[str] = []
    for line in all_lines:
        folded = _fold_line(line)
        output_parts.extend(folded)

    return "\r\n".join(output_parts) + "\r\n"
