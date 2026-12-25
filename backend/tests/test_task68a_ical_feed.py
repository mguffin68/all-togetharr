"""Tests for the iCal feed (backend).

Covers:

- build_ics: exact output for episode and movie, escaping, folding, empty
- Routes: /feed, /feed/rotate, /feed.ics with token auth and range params
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from all_togetharr.catalog.calendar_feed import build_ics
from all_togetharr.catalog.models import (
    Episode,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import SettingsStore

PASSWORD = "correct horse battery"


@pytest.fixture
def now():
    """Fixed datetime for deterministic ICS output."""
    return datetime(2026, 11, 26, 12, 0, 0, tzinfo=UTC)


def _seed_db(client, records):
    """Insert *records* (SQLAlchemy objects) and commit."""
    with client.app.state.session_factory() as s:
        for r in records:
            s.add(r)
        s.commit()


# ---------------------------------------------------------------------------
# build_ics – exact output
# ---------------------------------------------------------------------------


def _make_episode_item(
    episode_id=1,
    title_id=100,
    title_name="E2E Show",
    year=2020,
    label="S01E01",
    episode_name="Pilot",
    status="downloaded",
    date_str="20200301",
):
    return {
        "type": "episode",
        "date": date_str,
        "title_id": title_id,
        "title_name": title_name,
        "year": year,
        "episode_id": episode_id,
        "season_number": 1,
        "episode_number": 1,
        "label": label,
        "episode_name": episode_name,
        "kind": None,
        "status": status,
        "jellyfin_url": None,
    }


def _make_movie_item(
    title_id=200,
    title_name="Test Movie",
    year=2021,
    kind="cinemas",
    status="missing",
    date_str="20210515",
):
    return {
        "type": "movie",
        "date": date_str,
        "title_id": title_id,
        "title_name": title_name,
        "year": year,
        "episode_id": None,
        "season_number": None,
        "episode_number": None,
        "label": None,
        "episode_name": None,
        "kind": kind,
        "status": status,
        "jellyfin_url": None,
    }


def test_build_ics_episode_exact(now):
    """Exact output for one episode."""
    item = _make_episode_item()
    ics = build_ics([item], now=now)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    expected = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//All-Togetharr//Calendar//EN\r\n"
        "CALSCALE:GREGORIAN\r\n"
        "METHOD:PUBLISH\r\n"
        "X-WR-CALNAME:All-Togetharr\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:episode-1@all-togetharr\r\n"
        f"DTSTAMP:{stamp}\r\n"
        "DTSTART;VALUE=DATE:20200301\r\n"
        "DTEND;VALUE=DATE:20200302\r\n"
        "SUMMARY:E2E Show - S01E01 - Pilot\r\n"
        "DESCRIPTION:Downloaded\r\n"
        "TRANSP:TRANSPARENT\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    assert ics == expected


def test_build_ics_movie_exact(now):
    """Exact output for one movie."""
    item = _make_movie_item()
    ics = build_ics([item], now=now)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    expected = (
        "BEGIN:VCALENDAR\r\n"
        "VERSION:2.0\r\n"
        "PRODID:-//All-Togetharr//Calendar//EN\r\n"
        "CALSCALE:GREGORIAN\r\n"
        "METHOD:PUBLISH\r\n"
        "X-WR-CALNAME:All-Togetharr\r\n"
        "BEGIN:VEVENT\r\n"
        "UID:movie-200-cinemas@all-togetharr\r\n"
        f"DTSTAMP:{stamp}\r\n"
        "DTSTART;VALUE=DATE:20210515\r\n"
        "DTEND;VALUE=DATE:20210516\r\n"
        "SUMMARY:Test Movie (2021) - In cinemas\r\n"
        "DESCRIPTION:Missing\r\n"
        "TRANSP:TRANSPARENT\r\n"
        "END:VEVENT\r\n"
        "END:VCALENDAR\r\n"
    )
    assert ics == expected


def test_build_ics_unaired(now):
    """An unaired item gets DESCRIPTION:Upcoming."""
    item = _make_episode_item(status="unaired")
    ics = build_ics([item], now=now)
    assert "DESCRIPTION:Upcoming\r\n" in ics


def test_build_ics_dtend_year_boundary(now):
    """31 Dec rolls over to next year's 1 Jan."""
    item = _make_episode_item(date_str="20201231")
    ics = build_ics([item], now=now)
    assert "DTSTART;VALUE=DATE:20201231\r\n" in ics
    assert "DTEND;VALUE=DATE:20210101\r\n" in ics


def test_build_ics_dtend_leap_year(now):
    """28 Feb 2024 -> 29 Feb 2024."""
    item = _make_episode_item(date_str="20240228")
    ics = build_ics([item], now=now)
    assert "DTSTART;VALUE=DATE:20240228\r\n" in ics
    assert "DTEND;VALUE=DATE:20240229\r\n" in ics


def test_build_ics_episode_no_episode_name(now):
    """Episode without episode_name omits the third SUMMARY segment."""
    item = _make_episode_item(episode_name=None)
    ics = build_ics([item], now=now)
    assert "SUMMARY:E2E Show - S01E01\r\n" in ics
    assert "Pilot" not in ics


def test_build_ics_movie_no_year(now):
    """Movie without year omits the (year) in SUMMARY."""
    item = _make_movie_item(year=None)
    ics = build_ics([item], now=now)
    assert "SUMMARY:Test Movie - In cinemas\r\n" in ics
    assert "(2021)" not in ics


# ---------------------------------------------------------------------------
# build_ics – escaping
# ---------------------------------------------------------------------------


def test_build_ics_escaping(now):
    """A name with comma, semicolon, backslash and newline is escaped."""
    item = _make_episode_item(
        title_name='Title \\ with ; , and\nnewline',
        episode_name="Ep; with, \\ \r\nchars",
    )
    ics = build_ics([item], now=now)
    assert "\\\\" in ics
    assert "\\;" in ics
    assert "\\," in ics
    assert "\\n" in ics
    lines = ics.split("\r\n")
    for line in lines:
        if line.startswith("SUMMARY:") or line.startswith("DESCRIPTION:"):
            assert "\r" not in line or "\\r" in line


# ---------------------------------------------------------------------------
# build_ics – folding
# ---------------------------------------------------------------------------


def _unfold(line: str) -> str:
    """Unfold a folded line: remove CRLF followed by space."""
    return re.sub(r"\r\n ", "", line)


def test_build_ics_folding_ascii(now):
    """A 200-char ASCII summary is folded into lines <= 75 bytes."""
    long_name = "A" * 200
    item = _make_episode_item(title_name=long_name)
    ics = build_ics([item], now=now)
    lines = ics.split("\r\n")
    for line in lines:
        if line:
            assert len(line.encode("utf-8")) <= 75, f"Line too long: {line[:80]}"
    # Collect the full logical SUMMARY line (first line + continuations)
    summary_start = None
    for i, line in enumerate(lines):
        if line.startswith("SUMMARY:"):
            summary_start = i
            break
    assert summary_start is not None
    logical = lines[summary_start]
    i = summary_start + 1
    while i < len(lines) and lines[i].startswith(" "):
        logical += lines[i][1:]  # strip leading space (folding marker)
        i += 1
    assert "SUMMARY:" in logical
    assert "A" * 200 in logical


def test_build_ics_folding_unicode(now):
    """A summary full of multi-byte characters folds correctly."""
    long_name = "é" * 60 + "日" * 40
    item = _make_episode_item(title_name=long_name)
    ics = build_ics([item], now=now)
    lines = ics.split("\r\n")
    for line in lines:
        if line:
            encoded = line.encode("utf-8")
            assert len(encoded) <= 75, f"Line too long ({len(encoded)} bytes): {line[:80]}"
            line.encode("utf-8").decode("utf-8")


# ---------------------------------------------------------------------------
# build_ics – empty items
# ---------------------------------------------------------------------------


def test_build_ics_empty(now):
    """Empty items list produces a valid calendar with no VEVENT."""
    ics = build_ics([], now=now)
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert "VEVENT" not in ics
    assert ics.endswith("END:VCALENDAR\r\n")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _login(client, role=Role.VIEWER, name="Alice"):
    """Create a user and log in, leaving a session cookie on *client*."""
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})


# ---------------------------------------------------------------------------
# Routes – /feed
# ---------------------------------------------------------------------------


def test_feed_route_manager_returns_path(client):
    """GET /feed as MANAGER returns a path with a token."""
    _login(client, role=Role.MANAGER)
    resp = client.get("/api/v1/calendar/feed")
    assert resp.status_code == 200
    data = resp.json()
    assert "path" in data
    assert data["path"].startswith("/api/v1/calendar/feed.ics?token=")


def test_feed_route_twice_same_token(client):
    """Calling /feed twice returns the same token."""
    _login(client, role=Role.MANAGER)
    resp1 = client.get("/api/v1/calendar/feed")
    resp2 = client.get("/api/v1/calendar/feed")
    assert resp1.json()["path"] == resp2.json()["path"]


def test_feed_route_viewer_403(client):
    """VIEWER gets 403 on /feed."""
    _login(client, role=Role.VIEWER)
    resp = client.get("/api/v1/calendar/feed")
    assert resp.status_code == 403


def test_feed_route_unauthenticated_401(client):
    """Logged out user gets 401 on /feed."""
    resp = client.get("/api/v1/calendar/feed")
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Routes – /feed/rotate
# ---------------------------------------------------------------------------


def test_feed_rotate_admin_returns_different_token(client):
    """POST /feed/rotate as ADMIN returns a different token."""
    _login(client, role=Role.MANAGER)
    resp1 = client.get("/api/v1/calendar/feed")
    token1 = resp1.json()["path"].split("token=")[1]

    _login(client, role=Role.ADMIN, name="Admin")
    resp2 = client.post("/api/v1/calendar/feed/rotate")
    token2 = resp2.json()["path"].split("token=")[1]

    assert token1 != token2


def test_feed_rotate_old_token_invalidates(client):
    """After rotation the old token gets 401 and the new one 200."""
    _login(client, role=Role.MANAGER)
    resp1 = client.get("/api/v1/calendar/feed")
    token1 = resp1.json()["path"].split("token=")[1]

    _login(client, role=Role.ADMIN, name="Admin")
    client.post("/api/v1/calendar/feed/rotate")

    resp_old = client.get(f"/api/v1/calendar/feed.ics?token={token1}")
    assert resp_old.status_code == 401

    _login(client, role=Role.MANAGER, name="Alice2")
    resp2 = client.get("/api/v1/calendar/feed")
    token2 = resp2.json()["path"].split("token=")[1]
    resp_new = client.get(f"/api/v1/calendar/feed.ics?token={token2}")
    assert resp_new.status_code == 200


def test_feed_rotate_manager_403(client):
    """MANAGER gets 403 on POST /feed/rotate."""
    _login(client, role=Role.MANAGER)
    resp = client.post("/api/v1/calendar/feed/rotate")
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# Routes – /feed.ics
# ---------------------------------------------------------------------------


def test_feed_ics_right_token_no_session(client, now):
    """feed.ics with the right token and no session cookie -> 200."""
    today = datetime.now(UTC).date()
    series = Title(
        type=TitleType.SERIES,
        tmdb_id=7001,
        name="Seed Series",
        monitored=True,
        status=TitleStatus.APPROVED,
        year=2024,
    )
    _seed_db(client, [series])
    with client.app.state.session_factory() as s:
        series = s.query(Title).filter_by(tmdb_id=7001).first()
        season = Season(title_id=series.id, season_number=1)
        ep = Episode(
            episode_number=1,
            air_date=today,
            monitored=True,
            name="Seed Episode",
            title_id=series.id,
            season_number=1,
        )
        season.episodes.append(ep)
        series.seasons.append(season)
        s.commit()

    _login(client, role=Role.MANAGER)
    resp = client.get("/api/v1/calendar/feed")
    token = resp.json()["path"].split("token=")[1]

    client2 = TestClient(client.app)
    ics_resp = client2.get(f"/api/v1/calendar/feed.ics?token={token}")
    assert ics_resp.status_code == 200
    assert ics_resp.headers["content-type"] == "text/calendar; charset=utf-8"
    body = ics_resp.text
    assert body.startswith("BEGIN:VCALENDAR\r\n")
    assert "Seed Series" in body
    assert "DTSTART;VALUE=DATE:" in body


def test_feed_ics_wrong_token_401(client):
    """Wrong token -> 401."""
    _login(client, role=Role.MANAGER)
    client.get("/api/v1/calendar/feed")
    resp = client.get("/api/v1/calendar/feed.ics?token=wrongtoken123")
    assert resp.status_code == 401


def test_feed_ics_missing_token_401(client):
    """Missing token -> 401."""
    _login(client, role=Role.MANAGER)
    client.get("/api/v1/calendar/feed")
    resp = client.get("/api/v1/calendar/feed.ics")
    assert resp.status_code == 401


def test_feed_ics_empty_token_401(client):
    """Empty token -> 401."""
    _login(client, role=Role.MANAGER)
    client.get("/api/v1/calendar/feed")
    resp = client.get("/api/v1/calendar/feed.ics?token=")
    assert resp.status_code == 401


def test_feed_ics_no_token_exists_401(client):
    """Before any token exists, any token -> 401 and no token is created."""
    resp = client.get("/api/v1/calendar/feed.ics?token=sometoken")
    assert resp.status_code == 401
    with client.app.state.session_factory() as db_session:
        store = SettingsStore(db_session, client.app.state.secret_box)
        assert store.is_set("calendar.feed_token") is False


def test_feed_ics_range_validation(client):
    """past_days=91 and future_days=181 -> 422."""
    _login(client, role=Role.MANAGER)
    client.get("/api/v1/calendar/feed")
    resp = client.get("/api/v1/calendar/feed.ics?token=abc&past_days=91")
    assert resp.status_code == 422
    resp = client.get("/api/v1/calendar/feed.ics?token=abc&future_days=181")
    assert resp.status_code == 422


def test_feed_ics_future_range_appears(client, now):
    """An episode 100 days ahead appears with future_days=120 but not 56."""
    today = datetime.now(UTC).date()
    far_date = today + timedelta(days=100)

    series = Title(
        type=TitleType.SERIES,
        tmdb_id=8001,
        name="Far Series",
        monitored=True,
        status=TitleStatus.APPROVED,
        year=2025,
    )
    _seed_db(client, [series])
    with client.app.state.session_factory() as s:
        series = s.query(Title).filter_by(tmdb_id=8001).first()
        season = Season(title_id=series.id, season_number=1)
        ep = Episode(
            episode_number=1,
            air_date=far_date,
            monitored=True,
            name="Far Episode",
            title_id=series.id,
            season_number=1,
        )
        season.episodes.append(ep)
        series.seasons.append(season)
        s.commit()

    _login(client, role=Role.MANAGER)
    resp = client.get("/api/v1/calendar/feed")
    token = resp.json()["path"].split("token=")[1]

    resp_short = client.get(f"/api/v1/calendar/feed.ics?token={token}")
    assert resp_short.status_code == 200
    assert "Far Series" not in resp_short.text

    resp_long = client.get(f"/api/v1/calendar/feed.ics?token={token}&future_days=120")
    assert resp_long.status_code == 200
    assert "Far Series" in resp_long.text


# ---------------------------------------------------------------------------
# Token stored encrypted
# ---------------------------------------------------------------------------


def test_token_stored_encrypted(client):
    """The raw settings row value is not the token string."""
    _login(client, role=Role.MANAGER)
    resp = client.get("/api/v1/calendar/feed")
    token = resp.json()["path"].split("token=")[1]

    with client.app.state.session_factory() as db_session:
        from all_togetharr.platform.settings_store import Setting
        row = db_session.get(Setting, "calendar.feed_token")
        assert row is not None
        assert row.value != token
        assert len(row.value) > len(token)
