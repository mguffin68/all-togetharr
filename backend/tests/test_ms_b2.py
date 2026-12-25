"""Stage 3 part B2: JellyfinClient._item_ref is a pass-through by default."""

import json

import httpx

from all_togetharr.media_server.jellyfin import JellyfinClient

BASE_URL = "http://jellyfin.example.com"
API_KEY = "jellyfin-api-key-abcde"
ITEM_ID = "0123456789abcdef0123456789abcdef"
USER_ID = "fedcba9876543210fedcba9876543210"


class ConvertingClient(JellyfinClient):
    def _item_ref(self, item_id: str) -> str:
        return f"ref-{item_id}"


def _recording_handler(requests: list[httpx.Request]):
    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path.startswith("/Items/") and req.url.path.endswith("/Images/Primary"):
            return httpx.Response(
                200, content=b"\xff\xd8\xff", headers={"Content-Type": "image/jpeg"}
            )
        if req.url.path.startswith("/Items/") and req.url.path.endswith("/PlaybackInfo"):
            return httpx.Response(200, json={"MediaSources": [{"Id": "src1"}]})
        if req.url.path in (
            "/Sessions/Playing",
            "/Sessions/Playing/Progress",
            "/Sessions/Playing/Stopped",
        ):
            return httpx.Response(204)
        if req.url.path.startswith("/Videos/") and req.url.path.endswith("/stream"):
            return httpx.Response(200, content=b"stream-data")
        return httpx.Response(404)

    return handler


def _body(req: httpx.Request) -> dict:
    return json.loads(req.content.decode())


def test_base_item_ref_returns_id_unchanged():
    client = JellyfinClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(lambda req: httpx.Response(404))
    )
    assert client._item_ref(ITEM_ID) == ITEM_ID
    client.close()


def test_base_client_calls_use_plain_item_id():
    requests: list[httpx.Request] = []
    client = JellyfinClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(_recording_handler(requests))
    )
    with client:
        assert client.primary_image(ITEM_ID) == (b"\xff\xd8\xff", "image/jpeg")
        assert client.playback_info(USER_ID, ITEM_ID) == {"MediaSources": [{"Id": "src1"}]}
        client.report_playback(
            "start", ITEM_ID, position_ticks=123, play_session_id="sess1", media_source_id="src1"
        )
        with client.stream(ITEM_ID, "src1", "bytes=0-") as resp:
            assert resp.status_code == 200

    assert [req.url.path for req in requests] == [
        f"/Items/{ITEM_ID}/Images/Primary",
        f"/Items/{ITEM_ID}/PlaybackInfo",
        "/Sessions/Playing",
        f"/Videos/{ITEM_ID}/stream",
    ]
    assert requests[0].url.params["fillHeight"] == "330"
    assert requests[0].url.params["quality"] == "90"
    assert requests[1].url.params["UserId"] == USER_ID
    assert _body(requests[1]) == {
        "UserId": USER_ID,
        "IsPlayback": True,
        "AutoOpenLiveStream": True,
    }
    assert _body(requests[2]) == {
        "ItemId": ITEM_ID,
        "PositionTicks": 123,
        "PlayMethod": "DirectPlay",
        "CanSeek": True,
        "IsPaused": False,
        "PlaySessionId": "sess1",
        "MediaSourceId": "src1",
    }
    assert requests[3].url.params["static"] == "true"
    assert requests[3].url.params["MediaSourceId"] == "src1"
    assert requests[3].headers["Range"] == "bytes=0-"


def test_subclass_item_ref_converts_id_in_all_four_calls():
    requests: list[httpx.Request] = []
    client = ConvertingClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(_recording_handler(requests))
    )
    with client:
        client.primary_image(ITEM_ID)
        client.playback_info(USER_ID, ITEM_ID)
        client.report_playback(
            "progress", ITEM_ID, position_ticks=456, play_session_id=None, media_source_id=None
        )
        with client.stream(ITEM_ID, None, None) as resp:
            assert resp.status_code == 200

    converted = f"ref-{ITEM_ID}"
    assert [req.url.path for req in requests] == [
        f"/Items/{converted}/Images/Primary",
        f"/Items/{converted}/PlaybackInfo",
        "/Sessions/Playing/Progress",
        f"/Videos/{converted}/stream",
    ]
    assert _body(requests[2]) == {
        "ItemId": converted,
        "PositionTicks": 456,
        "PlayMethod": "DirectPlay",
        "CanSeek": True,
        "IsPaused": False,
    }
    assert requests[3].url.params["static"] == "true"
    assert "MediaSourceId" not in requests[3].url.params
