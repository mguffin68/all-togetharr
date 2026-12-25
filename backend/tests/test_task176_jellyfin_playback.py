"""Task 176: Jellyfin playback — authenticate_full, playback_info, report_playback, stream."""

import json
from typing import Any

import httpx
import pytest

from all_togetharr.media_server.jellyfin import (
    JellyfinClient,
    JellyfinError,
    authenticate_by_name,
    authenticate_full,
)

API_KEY = "jellyfin-api-key-abcde"
BASE_URL = "http://jellyfin.example.com"
USER_ID = "0123456789abcdef0123456789abcdef"
ITEM_ID = "abcdef0123456789abcdef0123456789"
MEDIA_SOURCE_ID = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def make_client(handler) -> JellyfinClient:
    return JellyfinClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# 1. authenticate_full / authenticate_by_name
# ---------------------------------------------------------------------------


def test_authenticate_full_returns_id_name_token():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "User": {"Id": USER_ID, "Name": "mike"},
                "AccessToken": "token-xyz",
            },
        )

    result = authenticate_full(BASE_URL, "mike", "pw", transport=httpx.MockTransport(handler))
    assert result == (USER_ID, "mike", "token-xyz")


@pytest.mark.parametrize(
    "payload",
    [
        {"User": {"Id": USER_ID, "Name": "mike"}},  # no AccessToken at all
        {"User": {"Id": USER_ID, "Name": "mike"}, "AccessToken": ""},  # empty
        {"User": {"Id": USER_ID, "Name": "mike"}, "AccessToken": 42},  # not a str
    ],
)
def test_authenticate_full_missing_token_raises_bad_response(payload):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with pytest.raises(JellyfinError, match="bad_response"):
        authenticate_full(BASE_URL, "mike", "pw", transport=httpx.MockTransport(handler))


def test_authenticate_full_401_raises_unauthorized():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    with pytest.raises(JellyfinError, match="unauthorized"):
        authenticate_full(BASE_URL, "mike", "pw", transport=httpx.MockTransport(handler))


def test_authenticate_by_name_still_returns_two_tuple():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "User": {"Id": USER_ID, "Name": "mike"},
                "AccessToken": "token-xyz",
            },
        )

    result = authenticate_by_name(BASE_URL, "mike", "pw", transport=httpx.MockTransport(handler))
    assert isinstance(result, tuple)
    assert len(result) == 2
    assert result == (USER_ID, "mike")


# ---------------------------------------------------------------------------
# 2. playback_info
# ---------------------------------------------------------------------------


def test_playback_info_posts_and_returns_dict():
    received: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        received["method"] = req.method
        received["path"] = req.url.path
        received["query"] = dict(req.url.params)
        received["body"] = json.loads(req.content.decode())
        return httpx.Response(
            200,
            json={
                "MediaSources": [{"Id": MEDIA_SOURCE_ID, "Name": "movie.mkv"}],
                "PlaySessionId": "ps-1",
            },
        )

    with make_client(handler) as client:
        info = client.playback_info(USER_ID, ITEM_ID)

    assert received["method"] == "POST"
    assert received["path"] == f"/Items/{ITEM_ID}/PlaybackInfo"
    assert received["query"] == {"UserId": USER_ID}
    assert received["body"] == {
        "UserId": USER_ID,
        "IsPlayback": True,
        "AutoOpenLiveStream": True,
    }
    assert info["MediaSources"][0]["Id"] == MEDIA_SOURCE_ID
    assert info["PlaySessionId"] == "ps-1"


@pytest.mark.parametrize(
    "payload",
    [
        {"MediaSources": []},  # empty list
        {"MediaSources": "nope"},  # not a list
        {},  # missing key
        [],  # not a dict
    ],
)
def test_playback_info_bad_payload_raises_bad_response(payload):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.playback_info(USER_ID, ITEM_ID)


@pytest.mark.parametrize("status", [401, 403])
def test_playback_info_auth_error_raises_unauthorized(status):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="unauthorized"):
            client.playback_info(USER_ID, ITEM_ID)


@pytest.mark.parametrize(
    "user_id,item_id",
    [
        ("not-an-id", ITEM_ID),  # bad user id
        (USER_ID, "NOTANID"),  # bad item id
        (USER_ID, "ABCDEF0123456789ABCDEF0123456789"),  # uppercase hex rejected
    ],
)
def test_playback_info_invalid_ids_raise_before_request(user_id, item_id):
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, json={"MediaSources": [{"Id": "x"}]})

    with make_client(handler) as client:
        with pytest.raises(ValueError):
            client.playback_info(user_id, item_id)
    assert calls == []


# ---------------------------------------------------------------------------
# 3. report_playback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "event,path",
    [
        ("start", "/Sessions/Playing"),
        ("progress", "/Sessions/Playing/Progress"),
        ("stop", "/Sessions/Playing/Stopped"),
    ],
)
def test_report_playback_paths_and_body(event, path):
    received: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        received["path"] = req.url.path
        received["body"] = json.loads(req.content.decode())
        return httpx.Response(204)

    with make_client(handler) as client:
        client.report_playback(
            event,
            ITEM_ID,
            position_ticks=12345,
            play_session_id="ps-1",
            media_source_id=MEDIA_SOURCE_ID,
        )

    assert received["path"] == path
    assert received["body"] == {
        "ItemId": ITEM_ID,
        "PositionTicks": 12345,
        "PlaySessionId": "ps-1",
        "MediaSourceId": MEDIA_SOURCE_ID,
        "PlayMethod": "DirectPlay",
        "CanSeek": True,
        "IsPaused": False,
    }


def test_report_playback_omits_none_ids_and_sets_paused():
    received: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        received["body"] = json.loads(req.content.decode())
        return httpx.Response(204)

    with make_client(handler) as client:
        client.report_playback(
            "progress",
            ITEM_ID,
            position_ticks=0,
            play_session_id=None,
            media_source_id=None,
            is_paused=True,
        )

    assert "PlaySessionId" not in received["body"]
    assert "MediaSourceId" not in received["body"]
    assert received["body"]["PositionTicks"] == 0
    assert received["body"]["IsPaused"] is True


@pytest.mark.parametrize(
    "status,expected",
    [
        (401, "unauthorized"),
        (500, "unreachable"),
    ],
)
def test_report_playback_errors_are_mapped(status, expected):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match=expected):
            client.report_playback(
                "start",
                ITEM_ID,
                position_ticks=0,
                play_session_id=None,
                media_source_id=None,
            )


def test_report_playback_unknown_event_raises_without_request():
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(204)

    with make_client(handler) as client:
        with pytest.raises(ValueError):
            client.report_playback(
                "pause",
                ITEM_ID,
                position_ticks=0,
                play_session_id=None,
                media_source_id=None,
            )
    assert calls == []


@pytest.mark.parametrize("ticks", [-1, "100", 1.5, None, True])
def test_report_playback_bad_ticks_raise_without_request(ticks):
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(204)

    with make_client(handler) as client:
        with pytest.raises(ValueError):
            client.report_playback(
                "start",
                ITEM_ID,
                position_ticks=ticks,
                play_session_id=None,
                media_source_id=None,
            )
    assert calls == []


def test_report_playback_invalid_item_id_raises_without_request():
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(204)

    with make_client(handler) as client:
        with pytest.raises(ValueError):
            client.report_playback(
                "start",
                "../etc/passwd",
                position_ticks=0,
                play_session_id=None,
                media_source_id=None,
            )
    assert calls == []


# ---------------------------------------------------------------------------
# 4. stream
# ---------------------------------------------------------------------------


def test_stream_yields_response_body_with_range_and_static():
    received: dict[str, Any] = {}
    body = b"fake-video-bytes"

    def handler(req: httpx.Request) -> httpx.Response:
        received["path"] = req.url.path
        received["query"] = dict(req.url.params)
        received["range"] = req.headers.get("range")
        return httpx.Response(
            206,
            content=body,
            headers={"Content-Range": f"bytes 0-{len(body) - 1}/{len(body)}"},
        )

    with make_client(handler) as client:
        with client.stream(ITEM_ID, MEDIA_SOURCE_ID, "bytes=0-1023") as resp:
            assert resp.status_code == 206
            data = b"".join(resp.iter_bytes())

    assert data == body
    assert received["path"] == f"/Videos/{ITEM_ID}/stream"
    assert received["query"] == {"static": "true", "MediaSourceId": MEDIA_SOURCE_ID}
    assert received["range"] == "bytes=0-1023"


def test_stream_without_media_source_or_range():
    received: dict[str, Any] = {}

    def handler(req: httpx.Request) -> httpx.Response:
        received["query"] = dict(req.url.params)
        received["range"] = req.headers.get("range")
        return httpx.Response(200, content=b"x")

    with make_client(handler) as client:
        with client.stream(ITEM_ID, None, None) as resp:
            data = b"".join(resp.iter_bytes())

    assert data == b"x"
    assert received["query"] == {"static": "true"}
    assert received["range"] is None


def test_stream_404_raises_not_found():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="not_found"):
            with client.stream(ITEM_ID, None, None):
                pass


def test_stream_403_raises_unauthorized():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="unauthorized"):
            with client.stream(ITEM_ID, None, None):
                pass


def test_stream_other_status_raises_bad_response():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="bad_response"):
            with client.stream(ITEM_ID, None, None):
                pass


def test_stream_500_raises_unreachable():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    with make_client(handler) as client:
        with pytest.raises(JellyfinError, match="unreachable"):
            with client.stream(ITEM_ID, None, None):
                pass


def test_stream_invalid_item_id_raises_before_request():
    calls: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        return httpx.Response(200, content=b"x")

    with make_client(handler) as client:
        with pytest.raises(ValueError):
            with client.stream("bad-id", None, None):
                pass
    assert calls == []
