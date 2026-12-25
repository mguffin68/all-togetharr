"""Task 170a: Jellyfin poster ids and the primary image (Gitea #116)."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError

BASE_URL = "http://jf.test"
API_KEY = "SECRETKEY"
USER_ID = "0f8e6c3a9b2d4e5f8a7b6c5d4e3f2a1b"

MOVIE_ID = "a" * 32
EPISODE_ID = "b" * 32
SERIES_ID = "c" * 32
EPISODE_NO_SERIES_ID = "d" * 32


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


def _play_state() -> dict:
    return {"PositionTicks": 0, "IsPaused": False, "PlayMethod": "DirectPlay"}


def _session(sid: str, user: str, item: dict) -> dict:
    return {
        "Id": sid,
        "UserName": user,
        "NowPlayingItem": item,
        "PlayState": _play_state(),
    }


# --- active_sessions poster_item_id ---


def test_sessions_poster_item_id():
    payload = [
        _session("s1", "alice", {"Id": MOVIE_ID, "Type": "Movie", "Name": "Heat"}),
        _session(
            "s2",
            "bob",
            {
                "Id": EPISODE_ID,
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesId": SERIES_ID,
            },
        ),
        _session(
            "s3",
            "carol",
            {"Id": EPISODE_NO_SERIES_ID, "Type": "Episode", "Name": "Pilot"},
        ),
        _session("s4", "dave", {"Id": "../x", "Type": "Movie", "Name": "X"}),
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    by_session = {item["id"]: item for item in result}
    assert by_session["s1"]["poster_item_id"] == MOVIE_ID
    assert by_session["s2"]["poster_item_id"] == SERIES_ID
    assert by_session["s3"]["poster_item_id"] == EPISODE_NO_SERIES_ID
    assert by_session["s4"]["poster_item_id"] is None


# --- resume_items poster_item_id ---


def test_resume_poster_item_id():
    payload = {
        "Items": [
            {"Id": MOVIE_ID, "Type": "Movie", "Name": "Heat"},
            {
                "Id": EPISODE_ID,
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesId": SERIES_ID,
            },
            {"Id": EPISODE_NO_SERIES_ID, "Type": "Episode", "Name": "Pilot"},
            {"Id": "../x", "Type": "Movie", "Name": "X"},
        ]
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.resume_items(USER_ID)
    assert [item["poster_item_id"] for item in result] == [
        MOVIE_ID,
        SERIES_ID,
        EPISODE_NO_SERIES_ID,
        None,
    ]


# --- poster_item_id rejects 32-hex prefixes with extra characters ---


def test_sessions_poster_item_id_rejects_overlong_ids():
    payload = [
        _session("s1", "alice", {"Id": "a" * 33, "Type": "Movie", "Name": "Heat"}),
        _session(
            "s2",
            "bob",
            {
                "Id": "b" * 32,
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesId": "c" * 33,
            },
        ),
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    by_session = {item["id"]: item for item in result}
    assert by_session["s1"]["poster_item_id"] is None
    assert by_session["s2"]["poster_item_id"] == "b" * 32


def test_resume_poster_item_id_rejects_overlong_ids():
    payload = {
        "Items": [
            {"Id": "a" * 33, "Type": "Movie", "Name": "Heat"},
            {
                "Id": "b" * 32,
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesId": "c" * 33,
            },
        ]
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.resume_items(USER_ID)
    # resume_items keeps items whose Id is a string even when it is not
    # valid 32-char hex; only the poster id is None.
    assert [item["poster_item_id"] for item in result] == [None, "b" * 32]
    assert [item["id"] for item in result] == ["a" * 33, "b" * 32]


# --- primary_image success ---


def test_primary_image_returns_bytes_and_normalised_content_type():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"jpegbytes",
            headers={"content-type": "image/jpeg; charset=binary"},
        )

    client, requests = make_client(handler)
    with client:
        data, content_type = client.primary_image(MOVIE_ID)
    assert data == b"jpegbytes"
    assert content_type == "image/jpeg"
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == f"/Items/{MOVIE_ID}/Images/Primary"
    assert request.url.params["fillHeight"] == "330"
    assert request.url.params["quality"] == "90"


def test_primary_image_max_height_passed_through():
    client, requests = make_client(
        lambda request: httpx.Response(
            200, content=b"x", headers={"content-type": "image/png"}
        )
    )
    with client:
        client.primary_image(MOVIE_ID, max_height=500)
    assert requests[0].url.params["fillHeight"] == "500"


# --- primary_image invalid id (must raise before any request) ---


@pytest.mark.parametrize("bad_id", ["../etc", "A" * 32, "a" * 31])
def test_primary_image_invalid_id_raises_before_request(bad_id):
    client, requests = make_client(json_handler({}))
    with client:
        with pytest.raises(ValueError, match="invalid Jellyfin item id"):
            client.primary_image(bad_id)
    assert requests == []


# --- primary_image error mapping ---


def test_primary_image_404_is_not_found():
    client, _ = make_client(json_handler({}, status_code=404))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "not_found"


def test_primary_image_401_is_unauthorized():
    client, _ = make_client(json_handler({}, status_code=401))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "unauthorized"


def test_primary_image_500_is_unreachable():
    client, _ = make_client(json_handler({}, status_code=500))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "unreachable"


def test_primary_image_transport_error_is_unreachable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    client, _ = make_client(handler)
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "unreachable"


def test_primary_image_html_content_type_is_bad_response():
    client, _ = make_client(
        lambda request: httpx.Response(
            200, content=b"<html></html>", headers={"content-type": "text/html"}
        )
    )
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "bad_response"


def test_primary_image_too_large_is_bad_response():
    client, _ = make_client(
        lambda request: httpx.Response(
            200,
            content=b"x" * 2_000_001,
            headers={"content-type": "image/jpeg"},
        )
    )
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.primary_image(MOVIE_ID)
    assert excinfo.value.kind == "bad_response"