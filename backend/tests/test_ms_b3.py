"""Stage 3 part B3: SiloClient and authenticate_silo."""

import json

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.silo import SiloClient, authenticate_silo

BASE_URL = "http://silo.example.com"
API_KEY = "silo-key-SECRET-abcde"
USERNAME = "user-SECRET-name"
PASSWORD = "pw-SECRET-xyz"
ACCESS_TOKEN = "silo-token-SECRET-token"

ITEM_ID = "0123456789abcdef0123456789abcdef"
DASHED_ITEM_ID = "01234567-89ab-cdef-0123-456789abcdef"
PLAIN_PLAYBACK_ID = "02c00106e0f50d000000000000000000"
DASHED_PLAYBACK_ID = "02c00106-e0f5-0d00-0000-000000000000"
USER_ID = "fedcba9876543210fedcba9876543210"
DASHED_SERVER_ID = "550e8400-e29b-41d4-a716-446655440000"
PLAIN_SERVER_ID = "550e8400e29b41d4a716446655440000"
VERSION = "3589.0.1"


def _json_response(status: int, payload: object):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return handler


def _raw_response(status: int, content: bytes):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=content)

    return handler


def _network_error(req: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connect failed", request=req)


def _redirect(location: str):
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": location})

    return handler


def _dispatch(requests: list[httpx.Request], mapping: dict):
    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        factory = mapping.get(req.url.path)
        if factory is None:
            return httpx.Response(404)
        return factory(req)

    return handler


def _public_ok(payload: dict | None = None):
    data = {"Id": DASHED_SERVER_ID, "Version": VERSION, "ProductName": "Jellyfin Server"}
    if payload:
        data.update(payload)
    return _json_response(200, data)


def _users_me_ok(payload: dict | None = None):
    data = {"Id": USER_ID, "Name": "admin"}
    if payload:
        data.update(payload)
    return _json_response(200, data)


def _auth_ok(user_id: str = USER_ID, name: str = "Ann", token: str = ACCESS_TOKEN):
    return _json_response(200, {"User": {"Id": user_id, "Name": name}, "AccessToken": token})


def _silo_client(requests: list[httpx.Request], mapping: dict) -> SiloClient:
    return SiloClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(_dispatch(requests, mapping))
    )


def _kind(excinfo: pytest.ExceptionInfo[JellyfinError]) -> str:
    return excinfo.value.kind


def test_system_info_success_returns_version_and_checks_key():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _users_me_ok(),
            # A real Jellyfin would answer 200 here even with a wrong key;
            # SiloClient must not use this endpoint at all.
            "/System/Info": _json_response(200, {"Version": "12.4.0"}),
        },
    )
    with client:
        assert client.system_info() == VERSION

    assert [req.url.path for req in requests] == ["/System/Info/Public", "/Users/Me"]
    public_req, me_req = requests
    assert public_req.headers.get("Authorization") is None
    assert API_KEY not in str(public_req.headers)
    assert API_KEY not in str(dict(public_req.headers))
    assert API_KEY not in str(public_req.url)
    assert f'Token="{API_KEY}"' in me_req.headers["Authorization"]


def test_system_info_plain_hex_server_id_is_not_silo():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok({"Id": PLAIN_SERVER_ID}),
            "/Users/Me": _users_me_ok(),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "not_silo"
    # No /Users/Me call after a non-Silo public answer.
    assert [req.url.path for req in requests] == ["/System/Info/Public"]


def test_system_info_public_missing_id_is_not_silo():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests, {"/System/Info/Public": _json_response(200, {"Version": VERSION})}
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "not_silo"
    assert len(requests) == 1


def test_system_info_public_5xx_is_unreachable():
    requests: list[httpx.Request] = []
    client = _silo_client(requests, {"/System/Info/Public": _json_response(503, {})})
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "unreachable"
    assert len(requests) == 1


def test_system_info_public_network_error_is_unreachable():
    requests: list[httpx.Request] = []
    client = _silo_client(requests, {"/System/Info/Public": _network_error})
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "unreachable"


def test_system_info_public_non_200_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(requests, {"/System/Info/Public": _json_response(404, {})})
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"
    assert len(requests) == 1


def test_system_info_public_invalid_json_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(requests, {"/System/Info/Public": _raw_response(200, b"{not json")})
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"


def test_system_info_public_missing_version_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests, {"/System/Info/Public": _json_response(200, {"Id": DASHED_SERVER_ID})}
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"
    assert len(requests) == 1


def test_system_info_public_redirect_is_not_followed():
    requests: list[httpx.Request] = []
    client = _silo_client(requests, {"/System/Info/Public": _redirect("/System/Info")})
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"
    assert len(requests) == 1


def test_system_info_users_me_401_is_unauthorized():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(401, {}),
            "/System/Info": _json_response(200, {"Version": "12.4.0"}),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "unauthorized"
    # The key failed even though /System/Info would have said 200.
    assert "/System/Info" not in [req.url.path for req in requests]


def test_system_info_users_me_403_is_key_scope():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(403, {}),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "key_scope"


def test_system_info_users_me_5xx_is_unreachable():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(500, {}),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "unreachable"


def test_system_info_users_me_network_error_is_unreachable():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _network_error,
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "unreachable"


def test_system_info_users_me_non_200_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(404, {}),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"


def test_system_info_users_me_redirect_is_not_followed():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _redirect("/Users/Me"),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"
    assert len(requests) == 2


def test_system_info_users_me_invalid_json_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _raw_response(200, b"not json"),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"


def test_system_info_users_me_dashed_id_is_bad_response():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _users_me_ok({"Id": DASHED_SERVER_ID}),
        },
    )
    with client, pytest.raises(JellyfinError) as excinfo:
        client.system_info()
    assert _kind(excinfo) == "bad_response"


def test_system_info_users_me_uppercase_hex_id_succeeds():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _users_me_ok({"Id": USER_ID.upper()}),
        },
    )
    with client:
        assert client.system_info() == VERSION


def test_system_info_errors_do_not_leak_secrets():
    cases = [
        # Public endpoint errors.
        {"/System/Info/Public": _json_response(503, {})},
        {"/System/Info/Public": _network_error},
        {"/System/Info/Public": _json_response(404, {})},
        {"/System/Info/Public": _raw_response(200, b"not json")},
        {"/System/Info/Public": _json_response(200, {"Id": DASHED_SERVER_ID})},
        {"/System/Info/Public": _redirect("/System/Info")},
        {"/System/Info/Public": _public_ok({"Id": PLAIN_SERVER_ID})},
        {"/System/Info/Public": _json_response(200, {"Version": VERSION})},
        # /Users/Me errors (public answers first).
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(401, {}),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(403, {}),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(500, {}),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _network_error,
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _json_response(404, {}),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _redirect("/Users/Me"),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _raw_response(200, b"not json"),
        },
        {
            "/System/Info/Public": _public_ok(),
            "/Users/Me": _users_me_ok({"Id": DASHED_SERVER_ID}),
        },
    ]
    for mapping in cases:
        requests: list[httpx.Request] = []
        client = _silo_client(requests, mapping)
        with client, pytest.raises(JellyfinError) as excinfo:
            client.system_info()
        for secret in (API_KEY, USERNAME, PASSWORD, ACCESS_TOKEN):
            assert secret not in str(excinfo.value)
            assert secret not in repr(excinfo.value)


def test_silo_client_item_ref_is_dashed():
    client = SiloClient(
        BASE_URL, API_KEY, transport=httpx.MockTransport(lambda req: httpx.Response(404))
    )
    assert client._item_ref(ITEM_ID) == DASHED_ITEM_ID
    client.close()


def test_silo_client_playback_info_uses_dashed_id():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            f"/Items/{DASHED_ITEM_ID}/PlaybackInfo": _json_response(
                200, {"MediaSources": [{"Id": "src1"}]}
            ),
            f"/UserItems/{DASHED_ITEM_ID}/UserData": _json_response(
                200, {"PlaybackPositionTicks": 6000000000}
            ),
        },
    )
    with client:
        assert client.playback_info(USER_ID, ITEM_ID) == {
            "MediaSources": [{"Id": "src1"}],
            "UserData": {"PlaybackPositionTicks": 6000000000},
        }
    assert [req.url.path for req in requests] == [
        f"/Items/{DASHED_ITEM_ID}/PlaybackInfo",
        f"/UserItems/{DASHED_ITEM_ID}/UserData",
    ]
    assert json.loads(requests[0].content.decode())["UserId"] == USER_ID


def test_silo_client_playback_info_dashes_the_specified_plain_id():
    requests: list[httpx.Request] = []
    client = _silo_client(
        requests,
        {
            f"/Items/{DASHED_PLAYBACK_ID}/PlaybackInfo": _json_response(
                200, {"MediaSources": [{"Id": "src1"}]}
            ),
            f"/UserItems/{DASHED_PLAYBACK_ID}/UserData": _json_response(
                200, {"PlaybackPositionTicks": 6000000000}
            ),
        },
    )
    with client:
        assert client.playback_info(USER_ID, PLAIN_PLAYBACK_ID) == {
            "MediaSources": [{"Id": "src1"}],
            "UserData": {"PlaybackPositionTicks": 6000000000},
        }
    assert [req.url.path for req in requests] == [
        f"/Items/{DASHED_PLAYBACK_ID}/PlaybackInfo",
        f"/UserItems/{DASHED_PLAYBACK_ID}/UserData",
    ]


def test_authenticate_silo_success_lowercases_id_and_strips_email_domain():
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(
        _dispatch(
            requests,
            {
                "/Users/AuthenticateByName": _auth_ok(
                    user_id=USER_ID.upper(), name="ann@example.com#Kids"
                )
            },
        )
    )
    user_id, display_name, token = authenticate_silo(
        BASE_URL, USERNAME, PASSWORD, transport=transport
    )
    assert user_id == USER_ID
    assert display_name == "ann#Kids"
    assert token == ACCESS_TOKEN
    assert len(requests) == 1
    req = requests[0]
    assert req.method == "POST"
    assert req.url.path == "/Users/AuthenticateByName"
    assert json.loads(req.content.decode()) == {"Username": USERNAME, "Pw": PASSWORD}
    assert "Token=" not in req.headers["Authorization"]


@pytest.mark.parametrize(
    ("raw_name", "expected"),
    [
        ("ann@example.com#Kids", "ann#Kids"),
        ("Ann#Kids", "Ann#Kids"),
        ("ann@example.com", "ann"),
        ("Ann", "Ann"),
        ("ann#Kids", "ann#Kids"),
        ("  Ann  ", "Ann"),
        (" ann@example.com ", "ann"),
    ],
)
def test_authenticate_silo_display_name_cases(raw_name: str, expected: str):
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _auth_ok(name=raw_name)})
    )
    assert authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport) == (
        USER_ID,
        expected,
        ACCESS_TOKEN,
    )


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "unauthorized"),
        (403, "unauthorized"),
        (400, "login_rejected"),
        (429, "rate_limited"),
        (500, "unreachable"),
        (503, "unreachable"),
        (404, "bad_response"),
    ],
)
def test_authenticate_silo_status_mapping(status: int, expected: str):
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _json_response(status, {})})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == expected


def test_authenticate_silo_network_error_is_unreachable():
    transport = httpx.MockTransport(_dispatch([], {"/Users/AuthenticateByName": _network_error}))
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "unreachable"


def test_authenticate_silo_redirect_is_not_followed():
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(
        _dispatch(requests, {"/Users/AuthenticateByName": _redirect("/Users/AuthenticateByName")})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "bad_response"
    assert len(requests) == 1


def test_authenticate_silo_invalid_json_is_bad_response():
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _raw_response(200, b"{not json")})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "bad_response"


def test_authenticate_silo_non_dict_json_is_bad_response():
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _json_response(200, ["x"])})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "bad_response"


def test_authenticate_silo_missing_user_or_token_is_bad_response():
    for payload in (
        {"AccessToken": ACCESS_TOKEN},
        {"User": {"Id": USER_ID, "Name": "Ann"}},
        {"User": {"Id": USER_ID, "Name": "Ann"}, "AccessToken": ""},
        {"User": "Ann", "AccessToken": ACCESS_TOKEN},
    ):
        transport = httpx.MockTransport(
            _dispatch([], {"/Users/AuthenticateByName": _json_response(200, payload)})
        )
        with pytest.raises(JellyfinError) as excinfo:
            authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
        assert _kind(excinfo) == "bad_response"


def test_authenticate_silo_dashed_user_id_is_bad_response():
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _auth_ok(user_id=DASHED_SERVER_ID)})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "bad_response"


@pytest.mark.parametrize(
    "raw_name", ["", "@", "@example.com", "   ", "  @example.com  "]
)
def test_authenticate_silo_empty_display_name_is_bad_response(raw_name: str):
    transport = httpx.MockTransport(
        _dispatch([], {"/Users/AuthenticateByName": _auth_ok(name=raw_name)})
    )
    with pytest.raises(JellyfinError) as excinfo:
        authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
    assert _kind(excinfo) == "bad_response"


def test_authenticate_silo_errors_do_not_leak_secrets():
    factories = [
        _json_response(401, {}),
        _json_response(403, {}),
        _json_response(400, {}),
        _json_response(429, {}),
        _json_response(500, {}),
        _json_response(503, {}),
        _json_response(404, {}),
        _network_error,
        _redirect("/Users/AuthenticateByName"),
        _raw_response(200, b"not json"),
        _json_response(200, ["x"]),
        _json_response(200, {"AccessToken": ACCESS_TOKEN}),
        _json_response(200, {"User": {"Id": USER_ID, "Name": "Ann"}}),
        _json_response(
            200,
            {"User": {"Id": USER_ID, "Name": "Ann"}, "AccessToken": ""},
        ),
        _json_response(200, {"User": "Ann", "AccessToken": ACCESS_TOKEN}),
        _auth_ok(user_id=DASHED_SERVER_ID),
        _auth_ok(name="@example.com"),
    ]
    for factory in factories:
        transport = httpx.MockTransport(_dispatch([], {"/Users/AuthenticateByName": factory}))
        with pytest.raises(JellyfinError) as excinfo:
            authenticate_silo(BASE_URL, USERNAME, PASSWORD, transport=transport)
        for secret in (API_KEY, USERNAME, PASSWORD, ACCESS_TOKEN):
            assert secret not in str(excinfo.value)
            assert secret not in repr(excinfo.value)
