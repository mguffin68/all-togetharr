"""Task 165d: JellyfinClient.favorite_tmdb_ids — favourites reader."""

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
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


def test_happy_path_filters_types_and_dedupes():
    payload = {
        "Items": [
            {"Id": "a1", "Type": "Movie", "ProviderIds": {"Tmdb": "603", "Imdb": "tt0133093"}},
            {"Id": "b2", "Type": "Series", "ProviderIds": {"Tmdb": "1396"}},
            {"Id": "c3", "Type": "Episode", "ProviderIds": {"Tmdb": "5"}},
            {"Id": "d4", "Type": "Movie"},
            {"Id": "e5", "Type": "Movie", "ProviderIds": {"Tmdb": "abc"}},
            {"Id": "f6", "Type": "Movie", "ProviderIds": {"tmdb": 27205}},
            {"Id": "g7", "Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
        ],
        "TotalRecordCount": 7,
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.favorite_tmdb_ids(USER_ID)
    assert result == [(603, TitleType.MOVIE), (1396, TitleType.SERIES), (27205, TitleType.MOVIE)]


def test_request_path_and_params_and_key_not_in_url():
    client, requests = make_client(json_handler({"Items": [], "TotalRecordCount": 0}))
    with client:
        client.favorite_tmdb_ids(USER_ID)
    assert len(requests) == 1
    request = requests[0]
    assert request.url.path == f"/Users/{USER_ID}/Items"
    assert request.url.params["Filters"] == "IsFavorite"
    assert request.url.params["IncludeItemTypes"] == "Movie,Series"
    assert request.url.params["Recursive"] == "true"
    assert request.url.params["Fields"] == "ProviderIds"
    assert "SECRETKEY" not in str(request.url)
    assert "SECRETKEY" in request.headers["Authorization"]


def test_dashed_uuid_user_id_accepted():
    dashed = "0f8e6c3a-9b2d-4e5f-8a7b-6c5d4e3f2a1b"
    payload = {"Items": [{"Id": "a1", "Type": "Movie", "ProviderIds": {"Tmdb": "603"}}]}
    client, requests = make_client(json_handler(payload))
    with client:
        result = client.favorite_tmdb_ids(dashed)
    assert result == [(603, TitleType.MOVIE)]
    assert requests[0].url.path == f"/Users/{dashed}/Items"


@pytest.mark.parametrize(
    "user_id",
    [
        "../System/Info",
        "abc",
        f"{USER_ID}/x",
        "",
        f"{USER_ID}\n",
        f"{USER_ID}?x=1",
        f"{USER_ID}%2Fx",
        f"{USER_ID[:16]}\n{USER_ID[16:]}",
    ],
)
def test_invalid_user_id_raises_before_any_request(user_id):
    client, requests = make_client(json_handler({"Items": []}))
    with client:
        with pytest.raises(ValueError, match="invalid Jellyfin user id"):
            client.favorite_tmdb_ids(user_id)
    assert requests == []


def test_items_not_a_list_is_bad_response():
    client, _ = make_client(json_handler({"Items": {}}))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.favorite_tmdb_ids(USER_ID)
    assert excinfo.value.kind == "bad_response"


def test_401_is_unauthorized():
    client, _ = make_client(json_handler({"Message": "nope"}, status_code=401))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.favorite_tmdb_ids(USER_ID)
    assert excinfo.value.kind == "unauthorized"


def test_500_is_unreachable():
    client, _ = make_client(json_handler({"error": "boom"}, status_code=500))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.favorite_tmdb_ids(USER_ID)
    assert excinfo.value.kind == "unreachable"


def test_non_ascii_digit_tmdb_id_is_skipped_but_valid_item_kept():
    payload = {
        "Items": [
            {"Id": "a1", "Type": "Movie", "ProviderIds": {"Tmdb": "²"}},
            {"Id": "b2", "Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
        ]
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.favorite_tmdb_ids(USER_ID)
    assert result == [(603, TitleType.MOVIE)]


def test_bool_and_non_positive_tmdb_ids_are_skipped():
    payload = {
        "Items": [
            {"Id": "a1", "Type": "Movie", "ProviderIds": {"Tmdb": True}},
            {"Id": "b2", "Type": "Movie", "ProviderIds": {"Tmdb": 0}},
            {"Id": "c3", "Type": "Movie", "ProviderIds": {"Tmdb": "-5"}},
        ],
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.favorite_tmdb_ids(USER_ID)
    assert result == []


def test_non_dict_items_are_skipped():
    payload = {
        "Items": [
            "junk",
            42,
            None,
            {"Id": "a1", "Type": "Movie", "ProviderIds": {"Tmdb": "603"}},
        ]
    }
    client, _ = make_client(json_handler(payload))
    with client:
        result = client.favorite_tmdb_ids(USER_ID)
    assert result == [(603, TitleType.MOVIE)]


def test_top_level_non_dict_is_bad_response():
    client, _ = make_client(json_handler([1, 2, 3]))
    with client:
        with pytest.raises(JellyfinError) as excinfo:
            client.favorite_tmdb_ids(USER_ID)
    assert excinfo.value.kind == "bad_response"