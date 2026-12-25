"""Stage 3 B27: SiloNativeClient reads paged admin sessions for Now Playing."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.silo_native import SiloNativeClient

BASE_URL = "http://silo-native.test:8090"
API_KEY = "sa_SECRET_NATIVE_KEY_123"


def make_client(handler) -> tuple[SiloNativeClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    client = SiloNativeClient(BASE_URL, API_KEY, transport=httpx.MockTransport(recording_handler))
    return client, requests


def page(items, *, has_more=False, next_cursor=None):
    body = {"has_more": has_more}
    if next_cursor is not None:
        body["next_cursor"] = next_cursor
    return {"items": items, "page": body}


def row(**overrides):
    base = {
        "session_id": "sess-1",
        "user_id": "7",
        "username": "alice",
        "profile_id": "p1",
        "profile_name": "Alice",
        "media_type": "movie",
        "media_title": "Heat",
        "file_duration": 600,
        "position_seconds": 120,
        "is_paused": False,
        "effective_play_method": "direct",
        "source_video_codec": "h264",
        "source_audio_codec": "aac",
        "client_name": "Silo Web",
        "device_id": "dev-1",
        "device_platform": "web",
        "is_jellyfin_client": False,
    }
    base.update(overrides)
    return base


def expected(**overrides):
    base = {
        "id": "sess-1",
        "user": "alice",
        "user_id": "5aa3bec561ec556f800d2099448a5f1b",
        "client": "Silo Web",
        "device": "web",
        "kind": "movie",
        "title": "Heat",
        "position_seconds": 120,
        "runtime_seconds": 600,
        "paused": False,
        "play_method": "direct_play",
        "transcode_reasons": [],
        "video_codec": None,
        "audio_codec": None,
        "poster_item_id": None,
    }
    base.update(overrides)
    return base


def _assert_key_only_in_auth_header(request: httpx.Request) -> None:
    assert request.url.host == "silo-native.test"
    assert request.url.port == 8090
    assert request.url.path == "/api/v2/admin/sessions"
    assert API_KEY not in str(request.url)
    assert request.headers["authorization"] == f"Bearer {API_KEY}"


def test_two_pages_are_followed_and_key_only_goes_to_native_url():
    def handler(request):
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json=page(
                    [row(session_id="s1", username="alice", media_title="Alpha")],
                    has_more=True,
                    next_cursor="c1",
                ),
            )
        assert request.url.params["cursor"] == "c1"
        return httpx.Response(
            200,
            json=page([row(session_id="s2", username="bob", media_title="Beta")]),
        )

    client, requests = make_client(handler)
    with client:
        result = client.active_sessions()

    assert [item["id"] for item in result] == ["s1", "s2"]
    assert len(requests) == 2
    for request in requests:
        _assert_key_only_in_auth_header(request)
    assert "cursor" not in requests[0].url.params
    assert requests[1].url.params["cursor"] == "c1"


def test_three_pages_are_followed():
    def handler(request):
        cursor = request.url.params.get("cursor")
        if cursor is None:
            return httpx.Response(
                200,
                json=page(
                    [row(session_id="s1", media_title="A")],
                    has_more=True,
                    next_cursor="c1",
                ),
            )
        if cursor == "c1":
            return httpx.Response(
                200,
                json=page(
                    [row(session_id="s2", media_title="B")],
                    has_more=True,
                    next_cursor="c2",
                ),
            )
        assert cursor == "c2"
        return httpx.Response(200, json=page([row(session_id="s3", media_title="C")]))

    client, requests = make_client(handler)
    with client:
        result = client.active_sessions()

    assert [item["id"] for item in result] == ["s1", "s2", "s3"]
    assert [request.url.params.get("cursor") for request in requests] == [None, "c1", "c2"]


def test_repeated_cursor_stops_paging():
    def handler(request):
        if "cursor" not in request.url.params:
            return httpx.Response(
                200,
                json=page(
                    [row(session_id="s1", media_title="First")],
                    has_more=True,
                    next_cursor="loop",
                ),
            )
        assert request.url.params["cursor"] == "loop"
        return httpx.Response(
            200,
            json=page(
                [row(session_id="s2", media_title="Second")],
                has_more=True,
                next_cursor="loop",
            ),
        )

    client, requests = make_client(handler)
    with client:
        result = client.active_sessions()

    assert [item["id"] for item in result] == ["s1", "s2"]
    assert len(requests) == 2


def test_page_limit_stops_paging():
    max_pages = SiloNativeClient.MAX_PAGES

    def handler(request):
        if len(requests) > max_pages + 2:
            raise AssertionError("paging did not stop at the page limit")
        number = len(requests)
        return httpx.Response(
            200,
            json=page(
                [row(session_id=f"s{number}", username=f"u{number}", media_title=f"T{number}")],
                has_more=True,
                next_cursor=f"c{number}",
            ),
        )

    requests: list[httpx.Request] = []

    def recording_handler(request):
        requests.append(request)
        return handler(request)

    client = SiloNativeClient(BASE_URL, API_KEY, transport=httpx.MockTransport(recording_handler))
    with client:
        result = client.active_sessions()

    assert len(requests) == max_pages
    assert len(result) == max_pages


def test_empty_list_returns_empty():
    def handler(request):
        return httpx.Response(200, json={"items": [], "page": {"has_more": False}})

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    assert result == []


def test_movie_and_episode_rows_normalise_and_sort():
    movie = row(session_id="m1", username="Bob", media_title="Heat")
    episode = row(
        session_id="e1",
        username="Alice",
        media_type="episode",
        media_title="Pilot",
        series_title="Severance",
        season_number=1,
        episode_number=1,
        file_duration=3300,
        position_seconds=990,
        effective_play_method="transcode",
        adaptation_reasons=["VideoCodecNotSupported", "AudioCodecNotSupported"],
    )

    def handler(request):
        return httpx.Response(200, json=page([movie, episode]))

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    assert result == [
        expected(
            id="e1",
            user="Alice",
            user_id="5aa3bec561ec556f800d2099448a5f1b",
            kind="episode",
            title="Severance · S01E01 · Pilot",
            position_seconds=990,
            runtime_seconds=3300,
            play_method="transcode",
            transcode_reasons=["VideoCodecNotSupported", "AudioCodecNotSupported"],
        ),
        expected(
            id="m1",
            user="Bob",
            user_id="5aa3bec561ec556f800d2099448a5f1b",
            kind="movie",
            title="Heat",
        ),
    ]


def test_paused_and_position_zero():
    def handler(request):
        return httpx.Response(
            200,
            json=page(
                [
                    row(
                        session_id="p1",
                        is_paused=True,
                        position_seconds=0,
                        is_jellyfin_client=True,
                        effective_play_method="direct_stream",
                    )
                ]
            ),
        )

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    assert result == [
        expected(
            id="p1",
            paused=True,
            position_seconds=0,
            play_method="direct_stream",
        )
    ]


def test_remux_maps_to_direct_stream():
    def handler(request):
        return httpx.Response(
            200, json=page([row(effective_play_method="remux", position_seconds=42.9)])
        )

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    assert result[0]["play_method"] == "direct_stream"
    assert result[0]["position_seconds"] == 42


def test_transcode_returns_target_codecs_only_when_transcoding():
    transcode = row(
        session_id="t1",
        effective_play_method="transcode",
        source_video_codec="hevc",
        source_audio_codec="dts",
        target_video_codec="h264",
        target_audio_codec="aac",
    )
    direct = row(
        session_id="d1",
        effective_play_method="direct",
        target_video_codec="h264",
        target_audio_codec="aac",
    )
    remux = row(
        session_id="r1",
        effective_play_method="remux",
        target_video_codec="h264",
        target_audio_codec="aac",
    )
    direct_stream = row(
        session_id="s1",
        effective_play_method="direct_stream",
        target_video_codec="h264",
        target_audio_codec="aac",
    )
    missing_targets = row(
        session_id="t2",
        effective_play_method="transcode",
        target_video_codec="",
        target_audio_codec=5,
    )

    def handler(request):
        return httpx.Response(
            200, json=page([transcode, direct, remux, direct_stream, missing_targets])
        )

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    by_id = {item["id"]: item for item in result}
    assert by_id["t1"]["play_method"] == "transcode"
    assert by_id["t1"]["video_codec"] == "h264"
    assert by_id["t1"]["audio_codec"] == "aac"
    for session_id in ("d1", "r1", "s1"):
        assert by_id[session_id]["video_codec"] is None
        assert by_id[session_id]["audio_codec"] is None
    assert by_id["t2"]["video_codec"] is None
    assert by_id["t2"]["audio_codec"] is None


def test_device_uses_platform_never_device_id():
    only_device_id = row(session_id="a1")
    only_device_id.pop("device_platform")
    platform = row(session_id="a2", device_platform="android")
    bad_platform = row(session_id="a3", device_id="device-9", device_platform=7)

    def handler(request):
        return httpx.Response(200, json=page([only_device_id, platform, bad_platform]))

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    by_id = {item["id"]: item for item in result}
    assert by_id["a1"]["device"] == ""
    assert by_id["a2"]["device"] == "android"
    assert by_id["a3"]["device"] == ""
    for item in result:
        assert item["device"] != "dev-1"
        assert item["device"] != "device-9"


def test_missing_optional_fields_use_empty_or_none():
    minimal_movie = {
        "session_id": "min-1",
        "username": "min",
        "media_type": "movie",
        "media_title": "Bare Movie",
    }
    minimal_episode = {
        "session_id": "min-2",
        "username": "min",
        "media_type": "episode",
        "media_title": "Bare Episode",
    }
    episode_with_series = {
        "session_id": "min-3",
        "username": "min",
        "media_type": "episode",
        "media_title": "Bare Episode",
        "series_title": "Show",
        "season_number": True,
        "episode_number": 2,
        "file_duration": True,
        "position_seconds": True,
        "effective_play_method": 7,
        "source_video_codec": 3,
        "adaptation_reasons": "nope",
    }

    def handler(request):
        return httpx.Response(
            200,
            json=page([minimal_movie, minimal_episode, episode_with_series]),
        )

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    by_id = {item["id"]: item for item in result}
    assert by_id["min-1"] == expected(
        id="min-1",
        user="min",
        user_id="",
        client="",
        device="",
        kind="movie",
        title="Bare Movie",
        position_seconds=0,
        runtime_seconds=None,
        paused=False,
        play_method="direct_play",
        transcode_reasons=[],
        video_codec=None,
        audio_codec=None,
        poster_item_id=None,
    )
    assert by_id["min-2"] == expected(
        id="min-2",
        user="min",
        user_id="",
        client="",
        device="",
        kind="episode",
        title="Bare Episode",
        position_seconds=0,
        runtime_seconds=None,
        play_method="direct_play",
        transcode_reasons=[],
        video_codec=None,
        audio_codec=None,
        poster_item_id=None,
    )
    assert by_id["min-3"] == expected(
        id="min-3",
        user="min",
        user_id="",
        client="",
        device="",
        kind="episode",
        title="Show · Bare Episode",
        position_seconds=0,
        runtime_seconds=None,
        play_method="direct_play",
        transcode_reasons=[],
        video_codec=None,
        audio_codec=None,
        poster_item_id=None,
    )


def test_malformed_rows_are_skipped():
    items = [
        "junk",
        42,
        {},
        {"media_type": "movie", "media_title": "No Id"},
        {"session_id": "", "media_type": "movie", "media_title": "Empty Id"},
        {"session_id": "no-title", "media_type": "movie"},
        {"session_id": "no-type", "media_title": "No Type"},
        {"session_id": 5, "media_type": "movie", "media_title": "Bad Id"},
        row(session_id="good", username="good-user", media_title="Good"),
    ]

    def handler(request):
        return httpx.Response(200, json=page(items))

    client, _ = make_client(handler)
    with client:
        result = client.active_sessions()

    assert [item["id"] for item in result] == ["good"]


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "not a dict",
        {},
        {"items": "nope", "page": {"has_more": False}},
        {"items": []},
        {"items": [], "page": []},
        {"items": [], "page": {"has_more": "no"}},
        {"items": [], "page": {"has_more": True}},
        {"items": [], "page": {"has_more": True, "next_cursor": ""}},
        {"items": [], "page": {"has_more": False, "next_cursor": 5}},
    ],
)
def test_malformed_pages_raise_bad_response(payload):
    def handler(request):
        return httpx.Response(200, json=payload)

    client, requests = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "bad_response"
    assert len(requests) == 1
    assert API_KEY not in str(excinfo.value)


def test_invalid_json_is_bad_response():
    def handler(request):
        return httpx.Response(200, text="not json")

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "bad_response"
    assert API_KEY not in str(excinfo.value)


def test_401_is_unauthorized_without_key_in_error():
    def handler(request):
        return httpx.Response(401, json={"title": "Unauthorized"})

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "unauthorized"
    assert API_KEY not in str(excinfo.value)


def test_403_is_key_scope_without_key_in_error():
    def handler(request):
        return httpx.Response(403, json={"title": "Forbidden"})

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "key_scope"
    assert API_KEY not in str(excinfo.value)


@pytest.mark.parametrize("status_code", [500, 502, 503])
def test_5xx_is_unreachable_without_key_in_error(status_code):
    def handler(request):
        return httpx.Response(status_code)

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "unreachable"
    assert API_KEY not in str(excinfo.value)


@pytest.mark.parametrize(
    "error",
    [httpx.ConnectError("boom"), httpx.ReadTimeout("slow")],
)
def test_network_failure_is_unreachable_without_key_in_error(error):
    def handler(request):
        raise error

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "unreachable"
    assert API_KEY not in str(excinfo.value)


def test_redirect_is_not_followed():
    def handler(request):
        assert request.url.host == "silo-native.test"
        return httpx.Response(
            302, headers={"Location": "http://other-host.test:8090/api/v2/admin/sessions"}
        )

    client, requests = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "bad_response"
    assert len(requests) == 1
    assert requests[0].url.host == "silo-native.test"
    assert API_KEY not in str(excinfo.value)


def test_other_non_200_is_bad_response_without_key_in_error():
    def handler(request):
        return httpx.Response(404)

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.active_sessions()

    assert excinfo.value.kind == "bad_response"
    assert API_KEY not in str(excinfo.value)
