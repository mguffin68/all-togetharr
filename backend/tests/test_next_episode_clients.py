"""Issue #140: next_up_items and recent_played_series_dates on Jellyfin and Silo."""

from datetime import UTC, datetime

import httpx
import pytest

from all_togetharr.media_server.jellyfin import (
    NEXT_UP_TIMEOUT,
    JellyfinClient,
    JellyfinError,
)
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed

JF_URL = "http://jf.test"
JF_KEY = "JF-SECRET-KEY"
SILO_URL = "http://silo.test:8098"
SILO_TOKEN = "silo-person-token-secret"

USER_ID = "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"
DASHED_USER_ID = to_dashed(USER_ID)

# Realistic packed Silo item UUIDs (findings.md section 1).
SLOW_HORSES_SERIES = "02c10105abe905000000000000000000"
SLOW_HORSES_S03E02 = "02c30105abe905030200000000000000"
SLOW_HORSES_S03E03 = "02c30105abe905030300000000000000"
SEVERANCE_SERIES = "02c10105a4e905000000000000000000"
SEVERANCE_S02E04 = "02c30105a4e905020400000000000000"
SEVERANCE_S02E05 = "02c30105a4e905020500000000000000"
MOVIE_HEAT = "02c00103b50700000000000000000000"


def _make_jf(handler) -> tuple[JellyfinClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    return (
        JellyfinClient(JF_URL, JF_KEY, transport=httpx.MockTransport(recording)),
        requests,
    )


def _make_silo(handler) -> tuple[SiloClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    return (
        SiloClient(SILO_URL, SILO_TOKEN, transport=httpx.MockTransport(recording)),
        requests,
    )


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso).astimezone(UTC).timestamp()


def _silo_next_up_episode(
    *,
    item_id: str = SLOW_HORSES_S03E03,
    series_id: str | None = SLOW_HORSES_SERIES,
    name: str = "Negotiating with Tigers",
    series_name: str = "Slow Horses",
    season: int = 3,
    episode: int = 3,
    runtime_ticks: int | None = 2760 * 10_000_000,
    user_data: dict | None = None,
) -> dict:
    """Build a realistic Silo build-3589 /Shows/NextUp item (no LastPlayedDate)."""
    item: dict = {
        "Id": to_dashed(item_id),
        "Type": "Episode",
        "MediaType": "Video",
        "IsFolder": False,
        "Name": name,
        "SeriesName": series_name,
        "ParentIndexNumber": season,
        "IndexNumber": episode,
        "LocationType": "FileSystem",
        "VideoType": "VideoFile",
        "UserData": (
            user_data
            if user_data is not None
            else {"PlaybackPositionTicks": 0, "PlayCount": 0, "Played": False}
        ),
    }
    if series_id is not None:
        item["SeriesId"] = to_dashed(series_id)
    if runtime_ticks is not None:
        item["RunTimeTicks"] = runtime_ticks
    return item


# ---------------------------------------------------------------------------
# JellyfinClient.next_up_items
# ---------------------------------------------------------------------------


def test_jellyfin_next_up_request_params_timeout_and_parsing():
    payload = {
        "Items": [
            {
                "Id": SLOW_HORSES_S03E03,
                "Type": "Episode",
                "Name": "Negotiating with Tigers",
                "SeriesId": to_dashed(SLOW_HORSES_SERIES).upper(),
                "SeriesName": "Slow Horses",
                "ParentIndexNumber": 3,
                "IndexNumber": 3,
                "RunTimeTicks": 2760 * 10_000_000,
                "UserData": {"PlaybackPositionTicks": 0, "Played": False},
            },
            {
                "Id": SEVERANCE_S02E05,
                "Name": "Trojan's Horse",
                "SeriesId": SEVERANCE_SERIES,
                "SeriesName": "Severance",
                "ParentIndexNumber": 2,
                "IndexNumber": 5,
                "RunTimeTicks": 3000 * 10_000_000,
                "UserData": {
                    "PlaybackPositionTicks": 0,
                    "Played": False,
                    "LastPlayedDate": "2026-12-26T18:30:00.1234567Z",
                },
            },
            {
                "Id": "0" * 32,
                "Type": "Episode",
                "Name": "Fallback Poster",
                "SeriesName": "No Series Id",
                "UserData": {"LastPlayedDate": "2026-12-26T17:00:00"},
            },
            {
                "Id": "ep-synthetic",
                "Type": "Episode",
                "Name": "Synthetic",
                "SeriesId": "series-custom-1",
                "SeriesName": "Custom",
                "UserData": {"LastPlayedDate": "not-a-date"},
            },
        ],
        "TotalRecordCount": 4,
    }
    client, requests = _make_jf(lambda req: httpx.Response(200, json=payload))
    with client:
        items = client.next_up_items(USER_ID)

    assert len(requests) == 1
    req = requests[0]
    assert req.url.path == "/Shows/NextUp"
    assert req.url.params["UserId"] == USER_ID
    assert req.url.params["Limit"] == "16"
    assert req.url.params["EnableResumable"] == "false"
    assert req.url.params["EnableUserData"] == "true"
    assert req.extensions["timeout"]["read"] == NEXT_UP_TIMEOUT

    assert items == [
        {
            "id": SLOW_HORSES_S03E03,
            "kind": "episode",
            "title": "Slow Horses · S03E03 · Negotiating with Tigers",
            "position_seconds": 0,
            "runtime_seconds": 2760,
            "poster_item_id": SLOW_HORSES_S03E03,
            "series_id": SLOW_HORSES_SERIES,
            "last_played": None,
        },
        {
            "id": SEVERANCE_S02E05,
            "kind": "episode",
            "title": "Severance · S02E05 · Trojan's Horse",
            "position_seconds": 0,
            "runtime_seconds": 3000,
            "poster_item_id": SEVERANCE_SERIES,
            "series_id": SEVERANCE_SERIES,
            "last_played": pytest.approx(_ts("2026-12-26T18:30:00.123456+00:00")),
        },
        {
            "id": "0" * 32,
            "kind": "episode",
            "title": "No Series Id · Fallback Poster",
            "position_seconds": 0,
            "runtime_seconds": None,
            "poster_item_id": "0" * 32,
            "series_id": None,
            "last_played": _ts("2026-12-26T17:00:00+00:00"),
        },
        {
            "id": "ep-synthetic",
            "kind": "episode",
            "title": "Custom · Synthetic",
            "position_seconds": 0,
            "runtime_seconds": None,
            "poster_item_id": None,
            "series_id": "series-custom-1",
            "last_played": None,
        },
    ]


def test_jellyfin_next_up_filters_started_played_movies_and_enforces_limit():
    payload = {
        "Items": [
            "junk",
            {"Type": "Episode", "Name": "Missing Id"},
            {"Id": "m1", "Type": "Movie", "Name": "Heat"},
            {
                "Id": "started",
                "Type": "Episode",
                "Name": "Half Watched",
                "UserData": {"PlaybackPositionTicks": 1000, "Played": False},
            },
            {
                "Id": "played",
                "Type": "Episode",
                "Name": "Already Played",
                "UserData": {"PlaybackPositionTicks": 0, "Played": True},
            },
            {
                "Id": "ok1",
                "Type": "Episode",
                "Name": "First",
                "UserData": {"PlaybackPositionTicks": True},  # bool ignored as non-int
            },
            {"Id": "ok2", "Type": "Episode", "Name": "Second"},
            {"Id": "ok3", "Type": "Episode", "Name": "Third"},
        ]
    }
    client, requests = _make_jf(lambda req: httpx.Response(200, json=payload))
    with client:
        items = client.next_up_items(USER_ID, limit=2)

    assert requests[0].url.params["Limit"] == "2"
    assert [item["id"] for item in items] == ["ok1", "ok2"]


@pytest.mark.parametrize("bad_user", ["../x", "not-a-uuid", "", f"{USER_ID}\n"])
def test_jellyfin_next_up_rejects_invalid_user_id_before_request(bad_user):
    client, requests = _make_jf(lambda req: httpx.Response(200, json={"Items": []}))
    with client:
        with pytest.raises(ValueError, match="invalid Jellyfin user id"):
            client.next_up_items(bad_user)
    assert requests == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "unauthorized"),
        (403, "key_scope"),
        (404, "bad_response"),
        (500, "unreachable"),
    ],
)
def test_jellyfin_next_up_error_mapping(status, expected):
    client, _ = _make_jf(lambda req: httpx.Response(status, json={"Message": "err"}))
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.next_up_items(USER_ID)
    assert exc.value.kind == expected


def test_jellyfin_next_up_timeout_and_malformed_json():
    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    client, _ = _make_jf(timeout_handler)
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.next_up_items(USER_ID)
    assert exc.value.kind == "unreachable"

    for resp in (
        httpx.Response(200, content=b"not-json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"Items": "nope"}),
    ):
        client, _ = _make_jf(lambda req, r=resp: r)
        with client:
            with pytest.raises(JellyfinError) as exc:
                client.next_up_items(USER_ID)
        assert exc.value.kind == "bad_response"


def test_jellyfin_resume_still_maps_403_to_unauthorized():
    """Decision #3: do not change _get."""
    client, _ = _make_jf(lambda req: httpx.Response(403))
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.resume_items(USER_ID)
    assert exc.value.kind == "unauthorized"


# ---------------------------------------------------------------------------
# SiloClient.next_up_items
# ---------------------------------------------------------------------------


def test_silo_next_up_request_params_dashed_ids_and_missing_fields():
    payload = {
        "Items": [
            _silo_next_up_episode(),
            {
                # Missing Type, SeriesId, RunTimeTicks, UserData, season/episode
                "Id": to_dashed(SEVERANCE_S02E05).upper(),
                "Name": "Trojan's Horse",
                "SeriesName": "Severance",
            },
            {
                # Invalid Id skipped
                "Id": "not-a-uuid",
                "Type": "Episode",
                "Name": "Skip Me",
            },
            {
                # Started item skipped even if server ignored EnableResumable=false
                **_silo_next_up_episode(
                    item_id=SLOW_HORSES_S03E02,
                    user_data={"PlaybackPositionTicks": 500_000_000, "Played": False},
                ),
            },
            {
                # Played item skipped
                **_silo_next_up_episode(
                    item_id=SEVERANCE_S02E04,
                    user_data={"PlaybackPositionTicks": 0, "Played": True},
                ),
            },
            {
                # Explicit Movie skipped
                "Id": to_dashed(MOVIE_HEAT),
                "Type": "Movie",
                "Name": "Heat",
            },
        ],
        "TotalRecordCount": 6,
        "StartIndex": 0,
    }
    client, requests = _make_silo(lambda req: httpx.Response(200, json=payload))
    with client:
        items = client.next_up_items(DASHED_USER_ID.upper())

    assert len(requests) == 1
    req = requests[0]
    assert req.url.path == "/Shows/NextUp"
    assert req.url.params["UserId"] == USER_ID
    assert req.url.params["Limit"] == "16"
    assert req.url.params["EnableResumable"] == "false"
    assert req.url.params["EnableUserData"] == "true"
    assert req.extensions["timeout"]["read"] == NEXT_UP_TIMEOUT

    assert items == [
        {
            "id": SLOW_HORSES_S03E03,
            "kind": "episode",
            "title": "Slow Horses · S03E03 · Negotiating with Tigers",
            "position_seconds": 0,
            "runtime_seconds": 2760,
            "poster_item_id": SLOW_HORSES_SERIES,
            "series_id": SLOW_HORSES_SERIES,
            "last_played": None,
        },
        {
            "id": SEVERANCE_S02E05,
            "kind": "episode",
            "title": "Severance · Trojan's Horse",
            "position_seconds": 0,
            "runtime_seconds": None,
            "poster_item_id": SEVERANCE_S02E05,
            "series_id": None,
            "last_played": None,
        },
    ]


@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "unauthorized"), (403, "key_scope"), (500, "unreachable"), (404, "bad_response")],
)
def test_silo_next_up_error_mapping(status, expected):
    client, _ = _make_silo(lambda req: httpx.Response(status))
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.next_up_items(USER_ID)
    assert exc.value.kind == expected


def test_silo_next_up_timeout_and_invalid_user_id():
    client, requests = _make_silo(lambda req: httpx.Response(200, json={"Items": []}))
    with client:
        with pytest.raises(ValueError):
            client.next_up_items("bad-user-id")
    assert requests == []

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    client, _ = _make_silo(timeout_handler)
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.next_up_items(USER_ID)
    assert exc.value.kind == "unreachable"


# ---------------------------------------------------------------------------
# recent_played_series_dates on JellyfinClient and SiloClient
# ---------------------------------------------------------------------------


def test_jellyfin_recent_played_series_dates_params_and_parsing():
    payload = {
        "Items": [
            {
                "Id": SLOW_HORSES_S03E02,
                "Type": "Episode",
                "SeriesId": to_dashed(SLOW_HORSES_SERIES).upper(),
                "UserData": {"LastPlayedDate": "2026-12-26T19:00:00Z"},
            },
            {
                # Older episode of same series should not overwrite newer time
                "Id": "1" * 32,
                "Type": "Episode",
                "SeriesId": SLOW_HORSES_SERIES,
                "UserData": {"LastPlayedDate": "2026-12-25T10:00:00Z"},
            },
            {
                # Newer episode appearing later in response still wins via max()
                "Id": SEVERANCE_S02E04,
                "Type": "Episode",
                "SeriesId": SEVERANCE_SERIES,
                "UserData": {"LastPlayedDate": "2026-12-26T12:00:00Z"},
            },
            {
                "Id": SEVERANCE_S02E05,
                "Type": "Episode",
                "SeriesId": SEVERANCE_SERIES,
                "UserData": {"LastPlayedDate": "2026-12-26T18:00:00.5000000Z"},
            },
            # Ignored entries: movie, missing SeriesId, missing UserData, bad date, non-dict
            {
                "Id": MOVIE_HEAT,
                "Type": "Movie",
                "SeriesId": "2" * 32,
                "UserData": {"LastPlayedDate": "2026-12-26T20:00:00Z"},
            },
            {
                "Id": "3" * 32,
                "Type": "Episode",
                "UserData": {"LastPlayedDate": "2026-12-26T20:00:00Z"},
            },
            {
                "Id": "4" * 32,
                "Type": "Episode",
                "SeriesId": "5" * 32,
                "UserData": "bad",
            },
            {
                "Id": "6" * 32,
                "Type": "Episode",
                "SeriesId": "7" * 32,
                "UserData": {"LastPlayedDate": "invalid"},
            },
            "junk",
        ]
    }
    client, requests = _make_jf(lambda req: httpx.Response(200, json=payload))
    with client:
        dates = client.recent_played_series_dates(USER_ID)

    assert len(requests) == 1
    req = requests[0]
    assert req.url.path == f"/Users/{USER_ID}/Items"
    assert req.url.params["IncludeItemTypes"] == "Episode"
    assert req.url.params["IsPlayed"] == "true"
    assert req.url.params["Recursive"] == "true"
    assert req.url.params["SortBy"] == "DatePlayed"
    assert req.url.params["SortOrder"] == "Descending"
    assert req.url.params["Limit"] == "24"
    assert req.url.params["EnableUserData"] == "true"
    assert req.url.params["EnableImages"] == "false"
    assert req.url.params["EnableTotalRecordCount"] == "false"
    assert req.extensions["timeout"]["read"] == NEXT_UP_TIMEOUT

    assert dates == {
        SLOW_HORSES_SERIES: _ts("2026-12-26T19:00:00+00:00"),
        SEVERANCE_SERIES: pytest.approx(_ts("2026-12-26T18:00:00.500000+00:00")),
    }


def test_silo_recent_played_series_dates_params_and_parsing():
    payload = {
        "Items": [
            {
                "Id": to_dashed(SLOW_HORSES_S03E02),
                "Type": "Episode",
                "SeriesId": to_dashed(SLOW_HORSES_SERIES),
                "UserData": {
                    "Played": True,
                    "PlayCount": 1,
                    "LastPlayedDate": "2026-12-26T19:29:00Z",
                },
            },
            {
                "Id": to_dashed(SEVERANCE_S02E04),
                "Type": "Episode",
                "SeriesId": to_dashed(SEVERANCE_SERIES),
                "UserData": {
                    "Played": True,
                    "LastPlayedDate": "2026-12-24T21:00:00Z",
                },
            },
            {
                # Non-UUID SeriesId ignored by Silo client
                "Id": to_dashed(SEVERANCE_S02E05),
                "Type": "Episode",
                "SeriesId": "not-a-uuid",
                "UserData": {"LastPlayedDate": "2026-12-26T20:00:00Z"},
            },
            {
                "Id": to_dashed(MOVIE_HEAT),
                "Type": "Movie",
                "UserData": {"LastPlayedDate": "2026-12-26T20:00:00Z"},
            },
        ],
        "TotalRecordCount": 4,
        "StartIndex": 0,
    }
    client, requests = _make_silo(lambda req: httpx.Response(200, json=payload))
    with client:
        dates = client.recent_played_series_dates(DASHED_USER_ID.upper(), limit=12)

    assert len(requests) == 1
    req = requests[0]
    assert req.url.path == f"/Users/{USER_ID}/Items"
    assert req.url.params["IncludeItemTypes"] == "Episode"
    assert req.url.params["IsPlayed"] == "true"
    assert req.url.params["Recursive"] == "true"
    assert req.url.params["SortBy"] == "DatePlayed"
    assert req.url.params["SortOrder"] == "Descending"
    assert req.url.params["Limit"] == "12"
    assert req.url.params["EnableUserData"] == "true"
    assert req.url.params["EnableImages"] == "false"
    assert req.url.params["EnableTotalRecordCount"] == "false"
    assert req.extensions["timeout"]["read"] == NEXT_UP_TIMEOUT

    assert dates == {
        SLOW_HORSES_SERIES: _ts("2026-12-26T19:29:00+00:00"),
        SEVERANCE_SERIES: _ts("2026-12-24T21:00:00+00:00"),
    }


@pytest.mark.parametrize("make_fn", [_make_jf, _make_silo])
@pytest.mark.parametrize(
    ("status", "expected"),
    [(401, "unauthorized"), (403, "key_scope"), (500, "unreachable"), (404, "bad_response")],
)
def test_recent_played_error_mapping_both_clients(make_fn, status, expected):
    client, _ = make_fn(lambda req: httpx.Response(status))
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.recent_played_series_dates(USER_ID)
    assert exc.value.kind == expected


@pytest.mark.parametrize("make_fn", [_make_jf, _make_silo])
def test_recent_played_timeout_and_invalid_user_id_both_clients(make_fn):
    client, requests = make_fn(lambda req: httpx.Response(200, json={"Items": []}))
    with client:
        with pytest.raises(ValueError):
            client.recent_played_series_dates("invalid-id")
    assert requests == []

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=req)

    client, _ = make_fn(timeout_handler)
    with client:
        with pytest.raises(JellyfinError) as exc:
            client.recent_played_series_dates(USER_ID)
    assert exc.value.kind == "unreachable"


def test_resume_items_parses_last_played_and_series_id_on_silo_and_jellyfin():
    silo_payload = {
        "Items": [
            {
                "Id": to_dashed(MOVIE_HEAT),
                "Type": "Movie",
                "Name": "Heat",
                "ProductionYear": 1995,
                "RunTimeTicks": 10200 * 10_000_000,
                "UserData": {
                    "PlaybackPositionTicks": 5400 * 10_000_000,
                    "LastPlayedDate": "2026-12-26T15:00:00Z",
                },
            },
            {
                "Id": to_dashed(SLOW_HORSES_S03E02),
                "Type": "Episode",
                "Name": "Hard Lessons",
                "SeriesId": to_dashed(SLOW_HORSES_SERIES),
                "SeriesName": "Slow Horses",
                "ParentIndexNumber": 3,
                "IndexNumber": 2,
                "RunTimeTicks": 2700 * 10_000_000,
                "UserData": {
                    "PlaybackPositionTicks": 600 * 10_000_000,
                    "LastPlayedDate": "2026-12-26T16:00:00Z",
                },
            },
        ],
        "TotalRecordCount": 2,
        "StartIndex": 0,
    }
    silo_client, _ = _make_silo(lambda req: httpx.Response(200, json=silo_payload))
    with silo_client:
        silo_items = silo_client.resume_items(USER_ID)

    assert silo_items[0]["series_id"] is None
    assert silo_items[0]["last_played"] == _ts("2026-12-26T15:00:00+00:00")
    assert silo_items[1]["series_id"] == SLOW_HORSES_SERIES
    assert silo_items[1]["last_played"] == _ts("2026-12-26T16:00:00+00:00")

    jf_client, _ = _make_jf(lambda req: httpx.Response(200, json=silo_payload))
    with jf_client:
        jf_items = jf_client.resume_items(USER_ID)

    assert jf_items[0]["series_id"] is None
    assert jf_items[0]["last_played"] == _ts("2026-12-26T15:00:00+00:00")
    assert jf_items[1]["series_id"] == SLOW_HORSES_SERIES
    assert jf_items[1]["last_played"] == _ts("2026-12-26T16:00:00+00:00")
