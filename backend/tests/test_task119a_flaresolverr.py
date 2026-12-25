"""Tests for backend/src/all_togetharr/indexers/cardigann/flaresolverr.py."""

import json

import httpx
import pytest

from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.flaresolverr import FlareSolverrClient, is_challenge

BASE_URL = "http://fs.test:8191/"


def _make_client(handler, **kwargs):
    transport = httpx.MockTransport(handler)
    return FlareSolverrClient(BASE_URL, transport=transport, **kwargs)


# 1. is_challenge: True cases

def test_is_challenge_403_cloudflare():
    resp = httpx.Response(
        403,
        headers={"server": "cloudflare"},
        text="<html><title>Just a moment...</title></html>",
    )
    assert is_challenge(resp) is True


def test_is_challenge_503_ddos_guard():
    resp = httpx.Response(
        503,
        headers={"server": "ddos-guard"},
        text="<html><title>DDOS-GUARD</title></html>",
    )
    assert is_challenge(resp) is True


# 2. is_challenge: False cases

def test_is_challenge_403_wrong_server():
    resp = httpx.Response(
        403,
        headers={"server": "nginx"},
        text="<html><title>Just a moment...</title></html>",
    )
    assert is_challenge(resp) is False


def test_is_challenge_200_cloudflare_marker():
    resp = httpx.Response(
        200,
        headers={"server": "cloudflare"},
        text="<html><title>Just a moment...</title></html>",
    )
    assert is_challenge(resp) is False


def test_is_challenge_403_cloudflare_no_marker():
    resp = httpx.Response(
        403,
        headers={"server": "cloudflare"},
        text="<html>Forbidden</html>",
    )
    assert is_challenge(resp) is False


# 3. solve GET

def test_solve_get_request_and_solution():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "message": "",
                "solution": {
                    "url": "https://tracker.test/browse.php",
                    "status": 200,
                    "response": "<html>ok</html>",
                    "cookies": [{"name": "cf_clearance", "value": "abc", "domain": "tracker.test"}],
                    "userAgent": "Mozilla/5.0 FS",
                },
            },
        )

    client = _make_client(handler)
    sol = client.solve("GET", "https://tracker.test/browse.php")

    assert len(requests) == 1
    req = requests[0]
    assert str(req.url) == "http://fs.test:8191/v1"
    body = json.loads(req.content)
    assert body == {
        "cmd": "request.get",
        "url": "https://tracker.test/browse.php",
        "maxTimeout": 60000,
    }

    assert sol.url == "https://tracker.test/browse.php"
    assert sol.status == 200
    assert sol.html == "<html>ok</html>"
    assert sol.cookies == {"cf_clearance": "abc"}
    assert sol.user_agent == "Mozilla/5.0 FS"


# 4. solve POST

def test_solve_post_body():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(
            200,
            json={
                "status": "ok",
                "message": "",
                "solution": {
                    "url": "https://tracker.test/browse.php",
                    "status": 200,
                    "response": "",
                    "cookies": [],
                    "userAgent": "",
                },
            },
        )

    client = _make_client(handler)
    client.solve("POST", "https://tracker.test/browse.php", data={"a": "1", "b": "2"})

    body = json.loads(requests[0].content)
    assert body["cmd"] == "request.post"
    assert body["postData"] == "a=1&b=2"


# 5. unreachable

def test_solve_unreachable():
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    client = _make_client(handler)
    with pytest.raises(CardigannError) as exc_info:
        client.solve("GET", "https://tracker.test/browse.php")
    assert exc_info.value.kind == ErrorKind.UNREACHABLE
    assert exc_info.value.detail == "FlareSolverr unreachable at http://fs.test:8191"


# 6. bad responses

def test_solve_error_status_json():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"status": "error", "message": "Challenge not solved"},
        )

    client = _make_client(handler)
    with pytest.raises(CardigannError) as exc_info:
        client.solve("GET", "https://tracker.test/browse.php")
    assert exc_info.value.kind == ErrorKind.BAD_RESPONSE
    assert exc_info.value.detail == "FlareSolverr: Challenge not solved"


def test_solve_500_non_json_body():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="oops")

    client = _make_client(handler)
    with pytest.raises(CardigannError) as exc_info:
        client.solve("GET", "https://tracker.test/browse.php")
    assert exc_info.value.kind == ErrorKind.BAD_RESPONSE
