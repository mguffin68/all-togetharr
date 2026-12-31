"""Task 168a: JellyfinClient.resume_items and the session's user_id."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError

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


EPISODE = {
    "Id": "e1",
    "Type": "Episode",
    "Name": "Pilot",
    "SeriesName": "Severance",
    "ParentIndexNumber": 1,
    "IndexNumber": 1,
    "RunTimeTicks": 33000000000,
    "UserData": {"PlaybackPositionTicks": 9900000000},
}
MOVIE = {
    "Id": "m1",
    "Type": "Movie",
    "Name": "Heat",
    "ProductionYear": 1995,
    "RunTimeTicks": 102000000000,
    "UserData": {"PlaybackPositionTicks": 54000000000},
}


def test_episode_and_movie_normalised():
    payload = {"Items": [EPISODE, MOVIE], "TotalRecordCount": 2}
    client, requests = make_client(json_handler(payload))
    with client:
        result = client.resume_items(USER_ID)
    assert result == [
        {
            "id": "e1",
            "kind": "episode",
            "title": "Severance · S01E01 · Pilot",
            "position_seconds": 990,
            "runtime_seconds": 3300,
            "poster_item_id": None,
            "series_id": None,
            "last_played": None,
        },
        {
            "id": "m1",
            "kind": "movie",
            "title": "Heat (1995)",
            "position_seconds": 5400,
            "runtime_seconds": 10200,
            "poster_item_id": None,
            "series_id": None,
            "last_played": None,
        },
    ]
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == f"/Users/{USER_ID}/Items/Resume"
    assert request.url.params["Limit"] == "8"
    assert request.url.params["MediaTypes"] == "Video"
    assert request.url.params["Recursive"] == "true"


def test_order_kept_as_given_and_limit_passed_through():
    # Jellyfin's order is kept, not re-sorted: m1 first when sent first,
    # and e1 first when sent first even though "Heat (1995)" would sort
    # before "Severance · S01E01 · Pilot".
    client, requests = make_client(json_handler({"Items": [MOVIE, EPISODE]}))
    with client:
        result = client.resume_items(USER_ID, limit=1)
    assert [item["id"] for item in result] == ["m1"]
    assert requests[0].url.params["Limit"] == "1"

    client, _ = make_client(json_handler({"Items": [EPISODE, MOVIE]}))
    with client:
        result = client.resume_items(USER_ID)
    assert [item["id"] for item in result] == ["e1", "m1"]


def test_non_dict_and_id_less_items_skipped_and_ticks_defaults():
    payload = {
        "Items": [
            "junk",
            42,
            None,
            {"Type": "Movie", "Name": "No Id", "RunTimeTicks": 5000000000},
            {"Id": 7, "Type": "Movie", "Name": "Non-str Id"},
            {"Id": "x1", "Type": "Movie", "Name": "NoUserData"},
            {
                "Id": "x2",
                "Type": "Movie",
                "Name": "BadUserData",
                "UserData": "nope",
                "RunTimeTicks": 5000000000,
            },
            {
                "Id": "x3",
                "Type": "Episode",
                "Name": "Pilot",
                "SeriesName": "Severance",
                "ParentIndexNumber": 1,
                "IndexNumber": 2,
                "UserData": {"PlaybackPositionTicks": 1000000000},
            },
        ]
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.resume_items(USER_ID)
    assert result == [
        {
            "id": "x1",
            "kind": "movie",
            "title": "NoUserData",
            "position_seconds": 0,
            "runtime_seconds": None,
            "poster_item_id": None,
            "series_id": None,
            "last_played": None,
        },
        {
            "id": "x2",
            "kind": "movie",
            "title": "BadUserData",
            "position_seconds": 0,
            "runtime_seconds": 500,
            "poster_item_id": None,
            "series_id": None,
            "last_played": None,
        },
        {
            "id": "x3",
            "kind": "episode",
            "title": "Severance · S01E02 · Pilot",
            "position_seconds": 100,
            "runtime_seconds": None,
            "poster_item_id": None,
            "series_id": None,
            "last_played": None,
        },
    ]


@pytest.mark.parametrize(
    "user_id",
    [
        "../x",
        "abc",
        f"{USER_ID}\n",
        "",
        f"{USER_ID}/x",
    ],
)
def test_invalid_user_id_raises_before_any_request(user_id):
    client, requests = make_client(json_handler({"Items": []}))
    with client:
        with pytest.raises(ValueError, match="invalid Jellyfin user id"):
            client.resume_items(user_id)
    assert requests == []


def test_items_not_a_list_is_bad_response():
    client, _ = make_client(json_handler({"Items": "x"}))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.resume_items(USER_ID)
    assert excinfo.value.kind == "bad_response"


def test_top_level_non_dict_is_bad_response():
    client, _ = make_client(json_handler([]))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.resume_items(USER_ID)
    assert excinfo.value.kind == "bad_response"


def test_401_is_unauthorized():
    client, _ = make_client(json_handler({"Message": "nope"}, status_code=401))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.resume_items(USER_ID)
    assert excinfo.value.kind == "unauthorized"


def test_active_sessions_includes_user_id():
    payload = [
        {
            "Id": "s1",
            "UserName": "alice",
            "UserId": USER_ID,
            "NowPlayingItem": {
                "Name": "Heat",
                "Type": "Movie",
                "ProductionYear": 1995,
            },
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        },
        {
            "Id": "s2",
            "UserName": "bob",
            "UserId": 42,  # non-str -> ""
            "NowPlayingItem": {
                "Name": "Pilot",
                "Type": "Episode",
                "SeriesName": "Severance",
            },
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        },
        {
            "Id": "s3",
            "UserName": "carol",
            "NowPlayingItem": {"Name": "Z", "Type": "Movie"},
            "PlayState": {
                "PositionTicks": 0,
                "IsPaused": False,
                "PlayMethod": "DirectPlay",
            },
        },
    ]
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.active_sessions()
    by_id = {item["id"]: item for item in result}
    assert by_id["s1"]["user_id"] == USER_ID
    assert by_id["s2"]["user_id"] == ""
    assert by_id["s3"]["user_id"] == ""