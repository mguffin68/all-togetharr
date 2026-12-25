"""Task 51: Jellyfin 12.x auth header — Authorization: MediaBrowser Token=..."""

import httpx

from all_togetharr.media_server.jellyfin import JellyfinClient, auth_header

API_KEY = "jellyfin-api-key-abcde"
BASE_URL = "http://jellyfin.example.com"


def test_auth_header_format():
    assert auth_header(API_KEY) == (
        'MediaBrowser Client="all-togetharr", Device="all-togetharr", '
        f'DeviceId="all-togetharr", Version="1.0", Token="{API_KEY}"'
    )


def test_every_client_call_sends_authorization_header_and_no_x_emby_token():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        path = req.url.path
        if path == "/System/Info":
            return httpx.Response(200, json={"Version": "12.4.0"})
        if path == "/Items":
            return httpx.Response(
                200, json={"Items": [{"Id": "movie-1", "Path": "/data/movies/a.mkv"}]}
            )
        if path == "/Users":
            return httpx.Response(200, json=[{"Id": "user-1", "Name": "admin"}])
        if path == "/Users/user-1/Items":
            return httpx.Response(200, json={"Items": [{"Id": "movie-1"}]})
        if path in ("/Library/Media/Updated", "/Library/Refresh"):
            return httpx.Response(204)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        assert client.system_info() == "12.4.0"
        assert client.list_movies() == [{"id": "movie-1", "path": "/data/movies/a.mkv"}]
        assert client.list_users() == [{"id": "user-1", "name": "admin"}]
        assert client.played_item_ids("user-1") == {"movie-1"}
        client.refresh_path("/data/movies/a.mkv")

    assert len(requests) == 6
    for req in requests:
        assert req.headers.get("Authorization") == auth_header(API_KEY)
        assert req.headers.get("X-Emby-Token") is None
