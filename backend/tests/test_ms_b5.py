"""Stage 3 B5: Silo resume, playback position, reports, stream and posters."""

import json

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.playback import plan_playback
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed

BASE_URL = "http://silo-compat.example.com:8098"
NATIVE_URL = "http://silo-web.example.com:8090"
API_KEY = "silo-admin-api-key-abcde"
USER_ID = "fedcba9876543210fedcba9876543210"
ITEM_ID = "0123456789abcdef0123456789abcdef"
DASHED_ITEM_ID = to_dashed(ITEM_ID)
SERIES_ID = "abcdef0123456789abcdef0123456789"
DASHED_SERIES_ID = to_dashed(SERIES_ID)


def _client(handler, *, native_url=None):
    return SiloClient(
        BASE_URL,
        API_KEY,
        native_url=native_url,
        transport=httpx.MockTransport(handler),
    )


# ---------------------------------------------------------------------------
# resume_items
# ---------------------------------------------------------------------------


def test_resume_items_returns_jellyfin_shape_with_plain_hex_ids():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path != f"/Users/{USER_ID}/Items/Resume":
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "Items": [
                    {
                        "Id": DASHED_ITEM_ID,
                        "Type": "Movie",
                        "Name": "Film",
                        "ProductionYear": 2020,
                        "RunTimeTicks": 6000 * 10_000_000,
                        "UserData": {"PlaybackPositionTicks": 125 * 10_000_000},
                    },
                    {
                        "Id": to_dashed("11111111111111111111111111111111"),
                        "Type": "Episode",
                        "Name": "Pilot",
                        "SeriesName": "Show",
                        "SeriesId": DASHED_SERIES_ID,
                        "ParentIndexNumber": 1,
                        "IndexNumber": 2,
                        "RunTimeTicks": 3000 * 10_000_000,
                        "UserData": {"PlaybackPositionTicks": 30 * 10_000_000},
                    },
                ],
                "TotalRecordCount": 2,
                "StartIndex": 0,
            },
        )

    with _client(handler) as client:
        resume = client.resume_items(USER_ID)

    assert resume == [
        {
            "id": ITEM_ID,
            "kind": "movie",
            "title": "Film (2020)",
            "position_seconds": 125,
            "runtime_seconds": 6000,
            "poster_item_id": ITEM_ID,
            "series_id": None,
            "last_played": None,
        },
        {
            "id": "11111111111111111111111111111111",
            "kind": "episode",
            "title": "Show · S01E02 · Pilot",
            "position_seconds": 30,
            "runtime_seconds": 3000,
            "poster_item_id": SERIES_ID,
            "series_id": SERIES_ID,
            "last_played": None,
        },
    ]
    assert len(requests) == 1
    assert requests[0].url.params["Limit"] == "8"
    assert requests[0].url.params["MediaTypes"] == "Video"
    assert requests[0].url.params["Recursive"] == "true"


def test_resume_items_episode_without_series_id_uses_own_poster_and_defaults():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "Items": [
                    {
                        "Id": DASHED_ITEM_ID,
                        "Type": "Episode",
                        "Name": "Pilot",
                        "SeriesName": "Show",
                        "UserData": {"PlaybackPositionTicks": -1},
                    },
                    "junk",
                    {"Id": "not-a-uuid", "Type": "Movie"},
                ],
                "TotalRecordCount": 3,
            },
        )

    with _client(handler) as client:
        resume = client.resume_items(USER_ID)

    assert resume == [
        {
            "id": ITEM_ID,
            "kind": "episode",
            "title": "Show · Pilot",
            "position_seconds": 0,
            "runtime_seconds": None,
            "poster_item_id": ITEM_ID,
            "series_id": None,
            "last_played": None,
        }
    ]


def test_resume_items_respects_limit_and_rejects_malformed_payload():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "Items": [
                    {"Id": to_dashed("1" * 32), "Type": "Movie", "Name": "One"},
                    {"Id": to_dashed("2" * 32), "Type": "Movie", "Name": "Two"},
                ],
                "TotalRecordCount": 2,
            },
        )

    with _client(handler) as client:
        assert len(client.resume_items(USER_ID, limit=1)) == 1

    def bad_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Items": "nope"})

    with _client(bad_handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.resume_items(USER_ID)
    assert exc_info.value.kind == "bad_response"


# ---------------------------------------------------------------------------
# playback_info
# ---------------------------------------------------------------------------


def test_playback_info_reads_saved_position_from_user_data():
    requests: list[httpx.Request] = []
    position_ticks = 1234 * 10_000_000

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == f"/Items/{DASHED_ITEM_ID}/PlaybackInfo":
            return httpx.Response(
                200,
                json={
                    "MediaSources": [
                        {
                            "Id": "source-1",
                            "RunTimeTicks": 6000 * 10_000_000,
                            "SupportsDirectPlay": True,
                            "Container": "mp4",
                            "MediaStreams": [
                                {"Type": "Video", "Codec": "h264"},
                                {"Type": "Audio", "Codec": "aac"},
                            ],
                        }
                    ],
                    "PlaySessionId": "play-session-1",
                },
            )
        if req.url.path == f"/UserItems/{DASHED_ITEM_ID}/UserData":
            return httpx.Response(
                200,
                json={
                    "PlaybackPositionTicks": position_ticks,
                    "Played": False,
                    "PlayCount": 1,
                },
            )
        return httpx.Response(404)

    with _client(handler) as client:
        info = client.playback_info(USER_ID, ITEM_ID)

    assert info["UserData"]["PlaybackPositionTicks"] == position_ticks
    assert plan_playback(info).position_seconds == 1234
    assert [req.url.path for req in requests] == [
        f"/Items/{DASHED_ITEM_ID}/PlaybackInfo",
        f"/UserItems/{DASHED_ITEM_ID}/UserData",
    ]
    assert all(req.headers.get("authorization") for req in requests)
    assert json.loads(requests[0].content.decode())["UserId"] == USER_ID


def test_playback_info_server_error_on_user_data_still_returns_with_zero():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/PlaybackInfo"):
            return httpx.Response(200, json={"MediaSources": [{"Id": "source-1"}]})
        if req.url.path.endswith("/UserData"):
            return httpx.Response(500)
        return httpx.Response(404)

    with _client(handler) as client:
        info = client.playback_info(USER_ID, ITEM_ID)

    assert info["MediaSources"] == [{"Id": "source-1"}]
    assert info["UserData"]["PlaybackPositionTicks"] == 0
    assert plan_playback(info).position_seconds == 0


def test_playback_info_user_data_unauthorized_still_raises():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/PlaybackInfo"):
            return httpx.Response(200, json={"MediaSources": [{"Id": "source-1"}]})
        if req.url.path.endswith("/UserData"):
            return httpx.Response(401)
        return httpx.Response(404)

    with _client(handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.playback_info(USER_ID, ITEM_ID)
    assert exc_info.value.kind == "unauthorized"


def test_playback_info_user_data_malformed_falls_back_to_zero():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/PlaybackInfo"):
            return httpx.Response(200, json={"MediaSources": [{"Id": "source-1"}]})
        return httpx.Response(200, json=["not", "a", "dict"])

    with _client(handler) as client:
        info = client.playback_info(USER_ID, ITEM_ID)
    assert info["UserData"]["PlaybackPositionTicks"] == 0


def test_playback_info_validates_ids_before_any_request():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json={"MediaSources": [{"Id": "source-1"}]})

    with _client(handler) as client:
        with pytest.raises(ValueError):
            client.playback_info(USER_ID, "bad")
        with pytest.raises(ValueError):
            client.playback_info("bad", ITEM_ID)
    assert requests == []


# ---------------------------------------------------------------------------
# Inherited reports and stream use dashed item ids
# ---------------------------------------------------------------------------


def test_report_playback_and_stream_work_with_dashed_silo_ids():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Sessions/Playing/Progress":
            return httpx.Response(204)
        if req.url.path == f"/Videos/{DASHED_ITEM_ID}/stream":
            return httpx.Response(206, content=b"chunk")
        return httpx.Response(404)

    with _client(handler) as client:
        client.report_playback(
            "progress",
            ITEM_ID,
            position_ticks=500,
            play_session_id="session-1",
            media_source_id="source-1",
            is_paused=True,
        )
        with client.stream(ITEM_ID, "source-1", "bytes=0-4") as resp:
            assert resp.status_code == 206

    assert [req.url.path for req in requests] == [
        "/Sessions/Playing/Progress",
        f"/Videos/{DASHED_ITEM_ID}/stream",
    ]
    body = json.loads(requests[0].content.decode())
    assert body["ItemId"] == DASHED_ITEM_ID
    assert body["PositionTicks"] == 500
    assert body["IsPaused"] is True
    assert requests[1].url.params["MediaSourceId"] == "source-1"
    assert requests[1].headers["Range"] == "bytes=0-4"


# ---------------------------------------------------------------------------
# primary_image
# ---------------------------------------------------------------------------


def test_primary_image_direct_200_keeps_size_and_type():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(
            200,
            content=b"\xff\xd8\xffjpeg",
            headers={"Content-Type": "image/jpeg; charset=binary"},
        )

    with _client(handler) as client:
        body, content_type = client.primary_image(ITEM_ID)

    assert body == b"\xff\xd8\xffjpeg"
    assert content_type == "image/jpeg"
    assert len(requests) == 1
    assert requests[0].url.path == f"/Items/{DASHED_ITEM_ID}/Images/Primary"
    assert requests[0].url.params["fillHeight"] == "330"
    assert requests[0].url.params["quality"] == "90"


def test_primary_image_follows_one_redirect_to_same_origin_without_key():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path.endswith("/Images/Primary"):
            return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/redirected.webp"})
        if str(req.url) == f"{BASE_URL}/images/redirected.webp":
            return httpx.Response(200, content=b"RIFFwebp", headers={"Content-Type": "image/webp"})
        return httpx.Response(404)

    with _client(handler) as client:
        body, content_type = client.primary_image(ITEM_ID)

    assert (body, content_type) == (b"RIFFwebp", "image/webp")
    assert len(requests) == 2
    first, followed = requests
    assert first.headers.get("authorization") is not None
    assert followed.url == httpx.URL(f"{BASE_URL}/images/redirected.webp")
    assert "authorization" not in followed.headers
    assert "x-emby-token" not in followed.headers
    assert "x-emby-authorization" not in followed.headers
    assert "x-mediabrowser-token" not in followed.headers
    assert API_KEY not in str(followed.url)
    assert API_KEY not in followed.headers.get("authorization", "")


def test_primary_image_follows_relative_redirect_on_same_origin_without_key():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path.endswith("/Images/Primary"):
            return httpx.Response(301, headers={"Location": "/poster/xyz.png"})
        return httpx.Response(200, content=b"png", headers={"Content-Type": "image/png"})

    with _client(handler) as client:
        body, content_type = client.primary_image(ITEM_ID)

    assert (body, content_type) == (b"png", "image/png")
    assert len(requests) == 2
    assert requests[1].url.path == "/poster/xyz.png"
    assert "authorization" not in requests[1].headers


def test_primary_image_follows_redirect_to_native_url_when_given():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.host == "silo-compat.example.com":
            return httpx.Response(307, headers={"Location": f"{NATIVE_URL}/media/poster.webp"})
        if req.url.host == "silo-web.example.com":
            return httpx.Response(
                200, content=b"native-webp", headers={"Content-Type": "image/webp"}
            )
        return httpx.Response(404)

    with _client(handler, native_url=NATIVE_URL) as client:
        body, content_type = client.primary_image(ITEM_ID)

    assert (body, content_type) == (b"native-webp", "image/webp")
    assert len(requests) == 2
    assert requests[1].url == httpx.URL(f"{NATIVE_URL}/media/poster.webp")
    assert "authorization" not in requests[1].headers
    assert API_KEY not in requests[1].url.params.values()
    assert API_KEY not in str(requests[1].url)


def test_primary_image_rejects_redirect_to_native_url_when_not_configured():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if len(requests) == 1:
            return httpx.Response(302, headers={"Location": f"{NATIVE_URL}/poster.webp"})
        return httpx.Response(200, content=b"leak", headers={"Content-Type": "image/webp"})

    with _client(handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)

    assert exc_info.value.kind == "bad_response"
    assert len(requests) == 1
    assert API_KEY not in str(exc_info.value)
    assert API_KEY not in repr(exc_info.value.args)


@pytest.mark.parametrize(
    "location",
    [
        "http://other-host.example.com:8098/images/poster.webp",
        "http://silo-compat.example.com:8099/images/poster.webp",
        "https://silo-compat.example.com:8098/images/poster.webp",
        "http://user:pass@silo-compat.example.com:8098/images/poster.webp",
        "ftp://silo-compat.example.com:8098/images/poster.webp",
    ],
)
def test_primary_image_rejects_redirect_to_other_origin(location):
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if len(requests) == 1:
            return httpx.Response(302, headers={"Location": location})
        return httpx.Response(200, content=b"leak", headers={"Content-Type": "image/webp"})

    with _client(handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)

    assert exc_info.value.kind == "bad_response"
    assert len(requests) == 1
    assert API_KEY not in str(exc_info.value)


def test_primary_image_rejects_second_redirect():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if len(requests) == 1:
            return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/first.webp"})
        return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/second.webp"})

    with _client(handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)

    assert exc_info.value.kind == "bad_response"
    assert len(requests) == 2
    assert "authorization" not in requests[1].headers
    assert API_KEY not in str(exc_info.value)


def test_primary_image_rejects_redirect_without_location():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(302)

    with _client(handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)

    assert exc_info.value.kind == "bad_response"
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("status", "kind"),
    [(401, "unauthorized"), (403, "unauthorized"), (404, "not_found"), (500, "unreachable")],
)
def test_primary_image_maps_statuses_from_direct_or_followed_request(status, kind):
    def direct_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    with _client(direct_handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)
    assert exc_info.value.kind == kind

    def redirect_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/Images/Primary"):
            return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/poster.jpg"})
        return httpx.Response(status)

    with _client(redirect_handler) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)
    assert exc_info.value.kind == kind
    assert API_KEY not in str(exc_info.value)


def test_primary_image_keeps_type_and_size_limits_after_redirect():
    def bad_type(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/Images/Primary"):
            return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/poster.txt"})
        return httpx.Response(200, content=b"text", headers={"Content-Type": "text/plain"})

    with _client(bad_type) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)
    assert exc_info.value.kind == "bad_response"

    def too_big(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/Images/Primary"):
            return httpx.Response(302, headers={"Location": f"{BASE_URL}/images/poster.webp"})
        return httpx.Response(
            200,
            content=b"x" * 2_000_001,
            headers={"Content-Type": "image/webp"},
        )

    with _client(too_big) as client:
        with pytest.raises(JellyfinError) as exc_info:
            client.primary_image(ITEM_ID)
    assert exc_info.value.kind == "bad_response"


def test_primary_image_validates_item_id_before_any_request():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200)

    with _client(handler) as client:
        with pytest.raises(ValueError):
            client.primary_image("bad-id")
    assert requests == []
