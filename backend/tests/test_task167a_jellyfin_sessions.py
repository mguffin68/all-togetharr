"""Task 167a: JellyfinClient.active_sessions — normalised active sessions."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError

BASE_URL = "http://jf.test"
API_KEY = "SECRETKEY"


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


def test_episode_example_normalises_and_requests_sessions():
    payload = [
        {
            "Id": "s1",
            "UserName": "alice",
            "Client": "Jellyfin Web",
            "DeviceName": "Firefox",
            "NowPlayingItem": {
                "Name": "Pilot",
                "Type": "Episode",
                "SeriesName": "Severance",
                "ParentIndexNumber": 1,
                "IndexNumber": 1,
                "ProductionYear": 2022,
                "RunTimeTicks": 33000000000,
            },
            "PlayState": {
                "PositionTicks": 9900000000,
                "IsPaused": False,
                "PlayMethod": "Transcode",
            },
            "TranscodingInfo": {
                "VideoCodec": "h264",
                "AudioCodec": "aac",
                "TranscodeReasons": [
                    "VideoCodecNotSupported",
                    "AudioCodecNotSupported",
                ],
            },
        }
    ]
    client, requests = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert result == [
        {
            "id": "s1",
            "user": "alice",
            "user_id": "",
            "client": "Jellyfin Web",
            "device": "Firefox",
            "kind": "episode",
            "title": "Severance · S01E01 · Pilot",
            "position_seconds": 990,
            "runtime_seconds": 3300,
            "paused": False,
            "play_method": "transcode",
            "transcode_reasons": [
                "VideoCodecNotSupported",
                "AudioCodecNotSupported",
            ],
            "video_codec": "h264",
            "audio_codec": "aac",
            "poster_item_id": None,
        }
    ]
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == "/Sessions"
    assert request.url.params["ActiveWithinSeconds"] == "960"


def test_movie_direct_play_no_transcoding_info():
    payload = [
        {
            "Id": "s2",
            "UserName": "bob",
            "Client": "Jellyfin Web",
            "DeviceName": "Chrome",
            "NowPlayingItem": {
                "Name": "Heat",
                "Type": "Movie",
                "ProductionYear": 1995,
                "RunTimeTicks": 10000000000,
            },
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": True,
                "PlayMethod": "DirectPlay",
            },
        }
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert result == [
        {
            "id": "s2",
            "user": "bob",
            "user_id": "",
            "client": "Jellyfin Web",
            "device": "Chrome",
            "kind": "movie",
            "title": "Heat (1995)",
            "position_seconds": 0,
            "runtime_seconds": 1000,
            "paused": True,
            "play_method": "direct_play",
            "transcode_reasons": [],
            "video_codec": None,
            "audio_codec": None,
            "poster_item_id": None,
        }
    ]


def test_idle_and_non_dict_and_missing_id_are_skipped():
    payload = [
        "junk",
        42,
        {"Id": "s3", "UserName": "carol"},  # no NowPlayingItem -> idle
        {"UserName": "dave", "NowPlayingItem": {"Name": "X", "Type": "Movie"}},  # no Id
        {
            "Id": "s4",
            "UserName": "erin",
            "NowPlayingItem": {"Name": "Y", "Type": "Movie"},
            "PlayState": {"PositionTicks": 0, "IsPaused": False, "PlayMethod": "DirectPlay"},
        },
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert [item["id"] for item in result] == ["s4"]


def test_comma_separated_transcode_reasons_string_is_split():
    payload = [
        {
            "Id": "s5",
            "UserName": "frank",
            "NowPlayingItem": {"Name": "Z", "Type": "Movie"},
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "Transcode",
            },
            "TranscodingInfo": {
                "TranscodeReasons": "ContainerNotSupported, AudioCodecNotSupported,",
            },
        }
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert result[0]["transcode_reasons"] == [
        "ContainerNotSupported",
        "AudioCodecNotSupported",
    ]


def test_missing_and_bool_ticks_and_bool_index_number():
    payload = [
        {
            "Id": "s6",
            "UserName": "grace",
            "NowPlayingItem": {
                "Name": "Pilot",
                "Type": "Episode",
                "SeriesName": "Severance",
                "ParentIndexNumber": 1,
                "IndexNumber": True,  # bool -> not a valid episode number
            },
            "PlayState": {
                "PositionTicks": True,  # bool -> position_seconds 0
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        }
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert result[0]["position_seconds"] == 0
    assert result[0]["runtime_seconds"] is None
    assert result[0]["title"] == "Severance · Pilot"


def test_direct_stream_maps_to_direct_stream():
    payload = [
        {
            "Id": "s7",
            "UserName": "heidi",
            "Client": "Jellyfin Web",
            "DeviceName": "Chrome",
            "NowPlayingItem": {"Name": "Heat", "Type": "Movie"},
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "DirectStream",
            },
            "TranscodingInfo": {
                "VideoCodec": "hevc",
                "AudioCodec": "eac3",
            },
        }
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert result == [
        {
            "id": "s7",
            "user": "heidi",
            "user_id": "",
            "client": "Jellyfin Web",
            "device": "Chrome",
            "kind": "movie",
            "title": "Heat",
            "position_seconds": 0,
            "runtime_seconds": None,
            "paused": False,
            "play_method": "direct_stream",
            "transcode_reasons": [],
            "video_codec": "hevc",
            "audio_codec": "eac3",
            "poster_item_id": None,
        }
    ]


def test_sort_is_casefolded_by_user_then_title():
    def session(sid, user, title):
        return {
            "Id": sid,
            "UserName": user,
            "NowPlayingItem": {"Name": title, "Type": "Movie"},
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        }

    payload = [
        session("s1", "bob", "Zebra"),
        session("s2", "Alice", "alpha"),
        session("s3", "alice", "Beta"),
        # ASCII order: Alice < Zara < adam < alice < bob, but casefold
        # order puts adam first, so a plain (non-casefolded) sort fails.
        session("s4", "adam", "Gamma"),
        session("s5", "Zara", "Omega"),
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    assert [(item["user"], item["title"]) for item in result] == [
        ("adam", "Gamma"),
        ("Alice", "alpha"),
        ("alice", "Beta"),
        ("bob", "Zebra"),
        ("Zara", "Omega"),
    ]


def test_non_list_response_is_bad_response():
    client, _ = make_client(json_handler({"not": "a list"}))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()
    assert excinfo.value.kind == "bad_response"
    assert "SECRETKEY" not in str(excinfo.value)


def test_401_is_unauthorized():
    client, _ = make_client(json_handler({"Message": "nope"}, status_code=401))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()
    assert excinfo.value.kind == "unauthorized"
    assert "SECRETKEY" not in str(excinfo.value)


def test_transport_error_is_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()
    assert excinfo.value.kind == "unreachable"
    assert "SECRETKEY" not in str(excinfo.value)
