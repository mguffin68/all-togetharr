"""Issue #140: Continue watching merge, recent-played lookup, and /api/v1/watching."""

import logging

import httpx
import pytest
from sqlalchemy import select

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.servers import server_name
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
    get_silo_sessions_factory,
)
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed
from all_togetharr.media_server.watching_routes import merge_continue_watching
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
ADMIN_KEY = "ADMIN-API-KEY-SECRET"
PERSON_TOKEN = "silo-person-token-secret"

SILO_COMPAT = "http://silo.test:8098"
SILO_NATIVE = "http://silo.test:8090"
SILO_PUBLIC = "https://silo.example.test"
JF_URL = "http://jf.test:8096"

USER_ID = "a" * 32

# Realistic packed Silo item UUIDs (findings.md section 1).
SLOW_HORSES_SERIES = "02c10105abe905000000000000000000"
SLOW_HORSES_S01E02 = "02c30105abe905010200000000000000"
SLOW_HORSES_S03E02 = "02c30105abe905030200000000000000"
SLOW_HORSES_S03E03 = "02c30105abe905030300000000000000"
SEVERANCE_SERIES = "02c10105a4e905000000000000000000"
SEVERANCE_S02E04 = "02c30105a4e905020400000000000000"
SEVERANCE_S02E05 = "02c30105a4e905020500000000000000"
MOVIE_HEAT = "02c00103b50700000000000000000000"
MOVIE_OTHER = "02c00106e0f50d000000000000000000"

WATCHING = "/api/v1/watching"


def _add_server(client, *, kind="silo"):
    with client.app.state.session_factory() as db:
        for row in db.scalars(select(MediaServer)):
            row.is_active = False
        db.flush()
        db.add(
            MediaServer(
                kind=kind,
                base_url=SILO_COMPAT if kind == "silo" else JF_URL,
                native_url=SILO_NATIVE if kind == "silo" else None,
                public_url=SILO_PUBLIC if kind == "silo" else None,
                api_key_encrypted=client.app.state.secret_box.encrypt(ADMIN_KEY),
                enabled=True,
                is_active=True,
                path_mappings=[],
            )
        )
        db.commit()


def _add_and_login_user(client, *, kind="silo", name="viewer"):
    with client.app.state.session_factory() as db:
        user = create_user(
            db,
            name,
            Role.REQUESTER,
            password=PASSWORD,
            silo_user_id=USER_ID if kind == "silo" else None,
            jellyfin_user_id=USER_ID if kind == "jellyfin" else None,
        )
        if kind == "silo":
            user.silo_token_encrypted = client.app.state.secret_box.encrypt(PERSON_TOKEN)
        db.commit()
    resp = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert resp.status_code == 200


class _EmptyNativeClient:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def active_sessions(self):
        return []


def _item(
    item_id: str,
    *,
    kind: str = "movie",
    title: str | None = None,
    position: int = 600,
    runtime: int | None = 3600,
    poster_item_id: str | None = None,
    series_id: str | None = None,
    last_played: float | None = None,
) -> dict:
    return {
        "id": item_id,
        "kind": kind,
        "title": title or item_id,
        "position_seconds": position,
        "runtime_seconds": runtime,
        "poster_item_id": poster_item_id,
        "series_id": series_id,
        "last_played": last_played,
    }


class _FakeMediaClient:
    def __init__(self, factory):
        self.factory = factory

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def active_sessions(self):
        return []

    def resume_items(self, user_id, limit=8):
        self.factory.resume_calls.append((user_id, limit))
        if self.factory.resume_error is not None:
            raise self.factory.resume_error
        return self.factory.resume_result

    def next_up_items(self, user_id, limit=16):
        self.factory.next_up_calls.append((user_id, limit))
        if self.factory.next_up_error is not None:
            raise self.factory.next_up_error
        return self.factory.next_up_result

    def recent_played_series_dates(self, user_id, limit=24):
        self.factory.recent_calls.append((user_id, limit))
        if self.factory.recent_error is not None:
            raise self.factory.recent_error
        return self.factory.recent_result


class _FakeMediaFactory:
    def __init__(
        self,
        *,
        resume_result=None,
        resume_error=None,
        next_up_result=None,
        next_up_error=None,
        recent_result=None,
        recent_error=None,
    ):
        self.resume_result = list(resume_result or [])
        self.resume_error = resume_error
        self.next_up_result = list(next_up_result or [])
        self.next_up_error = next_up_error
        self.recent_result = dict(recent_result or {})
        self.recent_error = recent_error
        self.contexts = 0
        self.resume_calls: list[tuple[str, int]] = []
        self.next_up_calls: list[tuple[str, int]] = []
        self.recent_calls: list[tuple[str, int]] = []

    def __call__(self, *args, **kwargs):
        self.contexts += 1
        return _FakeMediaClient(self)


def _install_fake(client, *, kind="silo", **kwargs) -> _FakeMediaFactory:
    fake = _FakeMediaFactory(**kwargs)
    if kind == "silo":
        client.app.dependency_overrides[get_silo_sessions_factory] = (
            lambda: (lambda _url, _key: _EmptyNativeClient())
        )
        client.app.dependency_overrides[get_silo_client_factory] = lambda: fake
    else:
        client.app.dependency_overrides[get_jellyfin_factory] = lambda: fake
    return fake


# ---------------------------------------------------------------------------
# End-to-end with real SiloClient and JellyfinClient (realistic payloads)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["silo", "jellyfin"])
def test_series_finished_a_minute_ago_beats_older_movie_without_next_up_dates(
    client, kind
):
    """Real servers omit LastPlayedDate on /Shows/NextUp; recent-played puts Slow Horses first."""
    paths_seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        paths_seen.append(req.url.path)
        if req.url.path == "/Sessions":
            return httpx.Response(200, json=[])
        if req.url.path == f"/Users/{USER_ID}/Items/Resume":
            return httpx.Response(
                200,
                json={
                    "Items": [
                        {
                            "Id": to_dashed(MOVIE_HEAT) if kind == "silo" else MOVIE_HEAT,
                            "Type": "Movie",
                            "Name": "Heat",
                            "ProductionYear": 1995,
                            "RunTimeTicks": 10200 * 10_000_000,
                            "UserData": {
                                "PlaybackPositionTicks": 5400 * 10_000_000,
                                "LastPlayedDate": "2026-12-26T17:00:00Z",
                            },
                        }
                    ],
                    "TotalRecordCount": 1,
                    "StartIndex": 0,
                },
            )
        if req.url.path == "/Shows/NextUp":
            # Realistic build-3589 / Jellyfin response: NO LastPlayedDate on next episode.
            return httpx.Response(
                200,
                json={
                    "Items": [
                        {
                            "Id": (
                                to_dashed(SLOW_HORSES_S03E03)
                                if kind == "silo"
                                else SLOW_HORSES_S03E03
                            ),
                            "Type": "Episode",
                            "MediaType": "Video",
                            "IsFolder": False,
                            "Name": "Negotiating with Tigers",
                            "SeriesId": (
                                to_dashed(SLOW_HORSES_SERIES)
                                if kind == "silo"
                                else SLOW_HORSES_SERIES
                            ),
                            "SeriesName": "Slow Horses",
                            "ParentIndexNumber": 3,
                            "IndexNumber": 3,
                            "RunTimeTicks": 2760 * 10_000_000,
                            "UserData": {
                                "PlaybackPositionTicks": 0,
                                "PlayCount": 0,
                                "Played": False,
                            },
                        }
                    ],
                    "TotalRecordCount": 1,
                    "StartIndex": 0,
                },
            )
        if req.url.path == f"/Users/{USER_ID}/Items":
            return httpx.Response(
                200,
                json={
                    "Items": [
                        {
                            "Id": (
                                to_dashed(SLOW_HORSES_S03E02)
                                if kind == "silo"
                                else SLOW_HORSES_S03E02
                            ),
                            "Type": "Episode",
                            "SeriesId": (
                                to_dashed(SLOW_HORSES_SERIES)
                                if kind == "silo"
                                else SLOW_HORSES_SERIES
                            ),
                            "UserData": {
                                "Played": True,
                                "LastPlayedDate": "2026-12-26T18:59:00Z",
                            },
                        }
                    ],
                    "TotalRecordCount": 1,
                    "StartIndex": 0,
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    _add_server(client, kind=kind)
    _add_and_login_user(client, kind=kind, name=f"u-{kind}")

    if kind == "silo":
        client.app.dependency_overrides[get_silo_sessions_factory] = (
            lambda: (lambda _url, _key: _EmptyNativeClient())
        )
        client.app.dependency_overrides[get_silo_client_factory] = lambda: (
            lambda cfg, tok: SiloClient(
                cfg.base_url, tok, native_url=cfg.native_url, transport=transport
            )
        )
    else:
        client.app.dependency_overrides[get_jellyfin_factory] = lambda: (
            lambda base_url, api_key: JellyfinClient(
                base_url, api_key, transport=transport
            )
        )

    resp = client.get(WATCHING)
    assert resp.status_code == 200
    body = resp.json()
    assert body["reconnect"] is False
    resume = body["resume"]
    assert [entry["id"] for entry in resume] == [SLOW_HORSES_S03E03, MOVIE_HEAT]
    assert resume[0] == {
        "id": SLOW_HORSES_S03E03,
        "kind": "episode",
        "title": "Slow Horses · S03E03 · Negotiating with Tigers",
        "position_seconds": 0,
        "runtime_seconds": 2760,
        "jellyfin_url": (
            f"{SILO_PUBLIC}/item/episode-tmdb-95403-3-3"
            if kind == "silo"
            else f"{JF_URL}/web/#/details?id={SLOW_HORSES_S03E03}"
        ),
        "poster_url": f"/api/v1/watching/posters/{SLOW_HORSES_SERIES}",
        "next_up": True,
    }
    assert resume[1]["next_up"] is False
    assert resume[1]["position_seconds"] == 5400
    assert f"/Users/{USER_ID}/Items" in paths_seen
    for entry in resume:
        assert "series_id" not in entry
        assert "last_played" not in entry
        assert "poster_item_id" not in entry


# ---------------------------------------------------------------------------
# When recent_played_series_dates is made vs skipped
# ---------------------------------------------------------------------------


def test_recent_played_called_only_when_resume_has_dates_and_next_up_needs_them(client):
    _add_server(client, kind="silo")
    _add_and_login_user(client, kind="silo")

    # 1. Made: resume has last_played AND next_up has series_id with last_played=None
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=1000.0)],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
        recent_result={SLOW_HORSES_SERIES: 2000.0},
    )
    resp = client.get(WATCHING)
    assert resp.status_code == 200
    assert fake.contexts == 1
    assert fake.resume_calls == [(USER_ID, 8)]
    assert fake.next_up_calls == [(USER_ID, 16)]
    assert fake.recent_calls == [(USER_ID, 24)]
    assert [x["id"] for x in resp.json()["resume"]] == [SLOW_HORSES_S03E03, MOVIE_HEAT]

    # 2. Skipped: resume is empty
    fake = _install_fake(
        client,
        resume_result=[],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []

    # 3. Skipped: resume has items, none with last_played
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=None)],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []

    # 4. Skipped: next_up is empty
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=1000.0)],
        next_up_result=[],
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []

    # 5. Skipped: every next_up item already has last_played
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=1000.0)],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=2000.0,
            )
        ],
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []

    # 6. Skipped: next_up items lack series_id
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=1000.0)],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=None,
                last_played=None,
            )
        ],
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []

    # 7. Skipped: next_up request failed (decision #4)
    fake = _install_fake(
        client,
        resume_result=[_item(MOVIE_HEAT, last_played=1000.0)],
        next_up_error=JellyfinError("unreachable"),
    )
    assert client.get(WATCHING).status_code == 200
    assert fake.recent_calls == []


# ---------------------------------------------------------------------------
# Series deduplication rules (decisions.md #2)
# ---------------------------------------------------------------------------


def test_old_half_watched_episode_loses_to_next_episode_when_later_one_finished():
    old_half_watched = _item(
        SLOW_HORSES_S01E02,
        kind="episode",
        title="Slow Horses · S01E02 · Old",
        series_id=SLOW_HORSES_SERIES,
        last_played=1000.0,
    )
    next_ep = _item(
        SLOW_HORSES_S03E03,
        kind="episode",
        title="Slow Horses · S03E03 · Negotiating with Tigers",
        position=0,
        series_id=SLOW_HORSES_SERIES,
        last_played=None,
    )
    merged = merge_continue_watching(
        [old_half_watched],
        [next_ep],
        series_last_played={SLOW_HORSES_SERIES: 2000.0},
    )
    assert len(merged) == 1
    assert merged[0]["id"] == SLOW_HORSES_S03E03
    assert merged[0]["next_up"] is True


def test_half_watched_episode_wins_when_newer_equal_or_time_missing():
    # Newer half-watched wins
    newer_resume = _item(
        SLOW_HORSES_S03E02,
        kind="episode",
        series_id=SLOW_HORSES_SERIES,
        last_played=3000.0,
    )
    next_ep = _item(
        SLOW_HORSES_S03E03,
        kind="episode",
        position=0,
        series_id=SLOW_HORSES_SERIES,
        last_played=None,
    )
    merged = merge_continue_watching(
        [newer_resume],
        [next_ep],
        series_last_played={SLOW_HORSES_SERIES: 2000.0},
    )
    assert [(x["id"], x["next_up"]) for x in merged] == [(SLOW_HORSES_S03E02, False)]

    # Equal timestamps -> half-watched wins
    equal_resume = _item(
        SLOW_HORSES_S03E02,
        kind="episode",
        series_id=SLOW_HORSES_SERIES,
        last_played=2000.0,
    )
    merged_eq = merge_continue_watching(
        [equal_resume],
        [next_ep],
        series_last_played={SLOW_HORSES_SERIES: 2000.0},
    )
    assert [(x["id"], x["next_up"]) for x in merged_eq] == [(SLOW_HORSES_S03E02, False)]

    # Missing next-episode time -> half-watched wins
    merged_missing_next = merge_continue_watching(
        [equal_resume],
        [next_ep],
        series_last_played={},
    )
    assert [(x["id"], x["next_up"]) for x in merged_missing_next] == [
        (SLOW_HORSES_S03E02, False)
    ]

    # Missing half-watched time -> half-watched wins
    no_time_resume = _item(
        SLOW_HORSES_S03E02,
        kind="episode",
        series_id=SLOW_HORSES_SERIES,
        last_played=None,
    )
    merged_missing_resume = merge_continue_watching(
        [no_time_resume],
        [next_ep],
        series_last_played={SLOW_HORSES_SERIES: 5000.0},
    )
    assert [(x["id"], x["next_up"]) for x in merged_missing_resume] == [
        (SLOW_HORSES_S03E02, False)
    ]


def test_within_list_series_dedup_and_null_series_id_non_collision():
    # Two half-watched episodes of one series keep the first (most recent in server order).
    r1 = _item(
        SLOW_HORSES_S03E02,
        kind="episode",
        series_id=SLOW_HORSES_SERIES,
        last_played=2000.0,
    )
    r2 = _item(
        SLOW_HORSES_S01E02,
        kind="episode",
        series_id=SLOW_HORSES_SERIES,
        last_played=1000.0,
    )
    m1 = _item(MOVIE_HEAT, kind="movie", series_id=None, last_played=1500.0)
    m2 = _item(MOVIE_OTHER, kind="movie", series_id=None, last_played=1400.0)
    # Two next-up episodes without SeriesId do not collide with each other or movies.
    n1 = _item("ep-no-series-1", kind="episode", position=0, series_id=None)
    n2 = _item("ep-no-series-2", kind="episode", position=0, series_id=None)

    merged = merge_continue_watching([r1, r2, m1, m2], [n1, n2])
    ids = [x["id"] for x in merged]
    assert SLOW_HORSES_S03E02 in ids
    assert SLOW_HORSES_S01E02 not in ids
    assert MOVIE_HEAT in ids
    assert MOVIE_OTHER in ids
    assert "ep-no-series-1" in ids
    assert "ep-no-series-2" in ids


def test_same_episode_id_in_both_lists_keeps_half_watched():
    ep_resume = _item(
        SLOW_HORSES_S03E03,
        kind="episode",
        position=300,
        series_id=SLOW_HORSES_SERIES,
        last_played=1000.0,
    )
    ep_next = _item(
        SLOW_HORSES_S03E03,
        kind="episode",
        position=0,
        series_id=SLOW_HORSES_SERIES,
        last_played=2000.0,
    )
    merged = merge_continue_watching([ep_resume], [ep_next])
    assert [(x["id"], x["next_up"], x["position_seconds"]) for x in merged] == [
        (SLOW_HORSES_S03E03, False, 300)
    ]


# ---------------------------------------------------------------------------
# Ordering, alternating fallback, and 8-item cap with non-starvation
# ---------------------------------------------------------------------------


def test_merge_timestamp_ordering_and_alternating_fallback():
    # Newer movie beats older next episode; ties go to resume.
    r_new = _item("m-new", last_played=3000.0)
    r_tie = _item("m-tie", last_played=2000.0)
    n_tie = _item("e-tie", kind="episode", position=0, series_id="s1", last_played=2000.0)
    n_old = _item("e-old", kind="episode", position=0, series_id="s2", last_played=1000.0)
    merged = merge_continue_watching([r_new, r_tie], [n_tie, n_old])
    assert [x["id"] for x in merged] == ["m-new", "m-tie", "e-tie", "e-old"]

    # Missing timestamps alternate [r0, n0, r1, n1, ...]
    resumes = [_item(f"r{i}") for i in range(4)]
    nexts = [_item(f"n{i}", kind="episode", position=0, series_id=f"s{i}") for i in range(4)]
    alt = merge_continue_watching(resumes, nexts)
    assert [x["id"] for x in alt] == ["r0", "n0", "r1", "n1", "r2", "n2", "r3", "n3"]


def test_eight_half_watched_titles_never_push_out_every_next_episode():
    # With timestamps: 8 newer movies + 3 older next episodes -> 6 movies + 2 next episodes.
    resumes_dated = [_item(f"r{i}", last_played=2000.0 - i) for i in range(8)]
    nexts_dated = [
        _item(f"n{i}", kind="episode", position=0, series_id=f"s{i}", last_played=500.0 - i)
        for i in range(3)
    ]
    merged_dated = merge_continue_watching(resumes_dated, nexts_dated)
    assert len(merged_dated) == 8
    assert [x["id"] for x in merged_dated] == [
        "r0",
        "r1",
        "r2",
        "r3",
        "r4",
        "r5",
        "n0",
        "n1",
    ]

    # Without timestamps: 8 movies + 3 next episodes -> alternating gives 5 movies + 3 next.
    resumes_plain = [_item(f"r{i}") for i in range(8)]
    nexts_plain = [
        _item(f"n{i}", kind="episode", position=0, series_id=f"s{i}") for i in range(3)
    ]
    merged_plain = merge_continue_watching(resumes_plain, nexts_plain)
    assert len(merged_plain) == 8
    assert [x["id"] for x in merged_plain] == [
        "r0",
        "n0",
        "r1",
        "n1",
        "r2",
        "n2",
        "r3",
        "r4",
    ]


# ---------------------------------------------------------------------------
# Failure handling, 401 reconnect vs 403 graceful degradation, and safe logging
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["silo", "jellyfin"])
@pytest.mark.parametrize(
    "error",
    [
        JellyfinError("unreachable"),
        JellyfinError("bad_response"),
        JellyfinError("key_scope"),
        ValueError("bad user"),
    ],
)
def test_recent_played_failure_alone_still_shows_both_kinds_and_logs_safely(
    client, caplog, kind, error
):
    caplog.set_level(logging.WARNING)
    _add_server(client, kind=kind)
    _add_and_login_user(client, kind=kind)
    _install_fake(
        client,
        kind=kind,
        resume_result=[_item(MOVIE_HEAT, title="Heat (1995)", last_played=1000.0)],
        next_up_result=[
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                title="Slow Horses · S03E03 · Negotiating with Tigers",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
        recent_error=error,
    )

    resp = client.get(WATCHING)
    assert resp.status_code == 200
    body = resp.json()
    assert body["reconnect"] is False
    assert [(x["id"], x["next_up"]) for x in body["resume"]] == [
        (MOVIE_HEAT, False),
        (SLOW_HORSES_S03E03, True),
    ]
    expected_kind = error.kind if isinstance(error, JellyfinError) else "invalid_user_id"
    assert f"{server_name(kind)} recent episodes unavailable: {expected_kind}" in caplog.text
    for secret in (
        ADMIN_KEY,
        PERSON_TOKEN,
        USER_ID,
        SILO_COMPAT,
        SILO_NATIVE,
        SILO_PUBLIC,
        JF_URL,
    ):
        assert secret not in caplog.text


@pytest.mark.parametrize("kind", ["silo", "jellyfin"])
@pytest.mark.parametrize(
    "error",
    [
        JellyfinError("unreachable"),
        JellyfinError("bad_response"),
        JellyfinError("key_scope"),
        ValueError("bad user"),
    ],
)
def test_next_up_non_auth_failure_keeps_resume_skips_recent_and_logs_safely(
    client, caplog, kind, error
):
    caplog.set_level(logging.WARNING)
    _add_server(client, kind=kind)
    _add_and_login_user(client, kind=kind)
    fake = _install_fake(
        client,
        kind=kind,
        resume_result=[_item(MOVIE_HEAT, title="Heat (1995)", last_played=1000.0)],
        next_up_error=error,
    )

    resp = client.get(WATCHING)
    assert resp.status_code == 200
    body = resp.json()
    assert body["reconnect"] is False
    assert [(x["id"], x["next_up"]) for x in body["resume"]] == [(MOVIE_HEAT, False)]
    assert fake.recent_calls == []
    expected_kind = error.kind if isinstance(error, JellyfinError) else "invalid_user_id"
    assert f"{server_name(kind)} next up unavailable: {expected_kind}" in caplog.text
    for secret in (
        ADMIN_KEY,
        PERSON_TOKEN,
        USER_ID,
        SILO_COMPAT,
        SILO_NATIVE,
        SILO_PUBLIC,
        JF_URL,
    ):
        assert secret not in caplog.text


@pytest.mark.parametrize("failing_step", ["next_up", "recent"])
def test_silo_401_on_next_up_or_recent_sets_reconnect_and_clears_resume(
    client, failing_step
):
    _add_server(client, kind="silo")
    _add_and_login_user(client, kind="silo")
    kwargs = {
        "resume_result": [_item(MOVIE_HEAT, last_played=1000.0)],
        "next_up_result": [
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
    }
    if failing_step == "next_up":
        kwargs["next_up_error"] = JellyfinError("unauthorized")
    else:
        kwargs["recent_error"] = JellyfinError("unauthorized")
    _install_fake(client, kind="silo", **kwargs)

    resp = client.get(WATCHING)
    assert resp.status_code == 200
    body = resp.json()
    assert body["reconnect"] is True
    assert body["resume"] == []


@pytest.mark.parametrize("failing_step", ["next_up", "recent"])
def test_jellyfin_401_on_next_up_or_recent_returns_502_unauthorized(
    client, failing_step
):
    _add_server(client, kind="jellyfin")
    _add_and_login_user(client, kind="jellyfin")
    kwargs = {
        "resume_result": [_item(MOVIE_HEAT, last_played=1000.0)],
        "next_up_result": [
            _item(
                SLOW_HORSES_S03E03,
                kind="episode",
                position=0,
                series_id=SLOW_HORSES_SERIES,
                last_played=None,
            )
        ],
    }
    if failing_step == "next_up":
        kwargs["next_up_error"] = JellyfinError("unauthorized")
    else:
        kwargs["recent_error"] = JellyfinError("unauthorized")
    _install_fake(client, kind="jellyfin", **kwargs)

    resp = client.get(WATCHING)
    assert resp.status_code == 502
    assert resp.json() == {"detail": "Jellyfin: unauthorized"}
