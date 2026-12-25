"""Task 38d: Jellyfin refresh — path notice followed by a full library refresh."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError, auth_header

API_KEY = "jellyfin-api-key-abcde"
BASE_URL = "http://jellyfin.example.com"


def test_refresh_path_sends_media_updated_then_full_refresh():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        client.refresh_path("/media/movies/movie.mp4")

    assert [r.method for r in requests] == ["POST", "POST"]
    assert [r.url.path for r in requests] == [
        "/Library/Media/Updated",
        "/Library/Refresh",
    ]
    assert requests[1].content == b""


def test_refresh_path_requests_carry_api_token():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        client.refresh_path("/media/movies/movie.mp4")

    assert len(requests) == 2
    for req in requests:
        assert req.headers.get("Authorization") == auth_header(API_KEY)


def test_refresh_path_401_on_media_updated_skips_refresh():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Library/Media/Updated":
            return httpx.Response(401)
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unauthorized"):
            client.refresh_path("/media/movies/movie.mp4")

    assert [r.url.path for r in requests] == ["/Library/Media/Updated"]


def test_refresh_path_500_on_refresh_gives_unreachable():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/Library/Media/Updated":
            return httpx.Response(204)
        return httpx.Response(500)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unreachable"):
            client.refresh_path("/media/movies/movie.mp4")


def test_refresh_path_404_on_refresh_gives_bad_response():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/Library/Media/Updated":
            return httpx.Response(204)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="bad_response"):
            client.refresh_path("/media/movies/movie.mp4")


def test_refresh_path_connection_error_on_refresh_gives_unreachable():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/Library/Media/Updated":
            return httpx.Response(204)
        raise httpx.ConnectError("fail")

    transport = httpx.MockTransport(handler)
    client = JellyfinClient(BASE_URL, API_KEY, transport=transport)
    with client:
        with pytest.raises(JellyfinError, match="unreachable"):
            client.refresh_path("/media/movies/movie.mp4")
