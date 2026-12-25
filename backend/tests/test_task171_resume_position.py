"""Task 171: resume position comes from UserData.PlaybackPositionTicks.

Jellyfin's /Users/{id}/Items/Resume sends the resume point as
``UserData.PlaybackPositionTicks`` (plus ``PlayedPercentage``), never as
``UserData.PositionTicks``. Reading the wrong key made every resume
position 0. Active sessions are different: they use
``PlayState.PositionTicks`` and must keep doing so.
"""

import json
from pathlib import Path

import httpx

from all_togetharr.media_server.jellyfin import JellyfinClient

BASE_URL = "http://jf.test"
API_KEY = "SECRETKEY"
USER_ID = "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"


def make_client(handler) -> tuple[JellyfinClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = JellyfinClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(recording_handler)
    )
    return client, requests


def json_handler(payload, status_code: int = 200):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=payload)

    return handler


def test_real_fixture_resume_payload_gives_position_seconds():
    fixture_text = (
        Path(__file__).parent / "fixtures" / "jellyfin" / "user_items_resume.json"
    ).read_text()
    payload = json.loads(fixture_text)
    client, requests = make_client(json_handler(payload))
    with client:
        result = client.resume_items(USER_ID)
    assert len(requests) == 1
    assert requests[0].url.path == f"/Users/{USER_ID}/Items/Resume"
    first = result[0]
    # The fixture's first item carries PlaybackPositionTicks 12000000000.
    assert first["position_seconds"] == 1200


def test_wrong_key_position_ticks_is_ignored():
    item = {
        "Id": "m1",
        "Type": "Movie",
        "Name": "Heat",
        "ProductionYear": 1995,
        "RunTimeTicks": 102000000000,
        "UserData": {"PositionTicks": 9900000000},
    }
    client, _ = make_client(json_handler({"Items": [item]}))
    with client:
        result = client.resume_items(USER_ID)
    assert result[0]["position_seconds"] == 0
    assert result[0]["runtime_seconds"] == 10200


def test_playback_position_ticks_and_runtime_normalised():
    item = {
        "Id": "m2",
        "Type": "Movie",
        "Name": "Heat",
        "ProductionYear": 1995,
        "RunTimeTicks": 102000000000,
        "UserData": {"PlaybackPositionTicks": 54000000000},
    }
    client, _ = make_client(json_handler({"Items": [item]}))
    with client:
        result = client.resume_items(USER_ID)
    assert result[0]["position_seconds"] == 5400
    assert result[0]["runtime_seconds"] == 10200


def test_active_sessions_still_use_play_state_position_ticks():
    payload = [
        {
            "Id": "s1",
            "UserName": "alice",
            "UserId": USER_ID,
            "NowPlayingItem": {
                "Name": "Heat",
                "Type": "Movie",
                "ProductionYear": 1995,
                "RunTimeTicks": 102000000000,
            },
            "PlayState": {
                "PositionTicks": 990 * 10_000_000,
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        },
    ]
    client, requests = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert len(requests) == 1
    assert requests[0].url.path == "/Sessions"
    assert len(result) == 1
    assert result[0]["position_seconds"] == 990
    assert result[0]["runtime_seconds"] == 10200