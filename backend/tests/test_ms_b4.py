"""Stage 3 B4: Silo paged lists, played items, users refusal and refresh."""

import json

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed

BASE_URL = "http://silo.example.com:8098"
API_KEY = "silo-admin-api-key-abcde"
USER_ID = "fedcba9876543210fedcba9876543210"


def _plain(n: int) -> str:
    return f"{n:032x}"


def _item(n: int, *, provider_ids=None, **extra):
    item = {"Id": to_dashed(_plain(n))}
    if provider_ids is not None:
        item["ProviderIds"] = provider_ids
    item.update(extra)
    return item


def _paged_items_handler(items, *, record_path=None):
    """Serve ``items`` by explicit StartIndex and Limit, recording requests."""

    def handler(req: httpx.Request) -> httpx.Response:
        if record_path is not None:
            record_path.append(req)
        if req.url.path != "/Items":
            return httpx.Response(404)
        start = int(req.url.params["StartIndex"])
        limit = int(req.url.params["Limit"])
        return httpx.Response(
            200,
            json={
                "Items": items[start : start + limit],
                "TotalRecordCount": len(items),
                "StartIndex": start,
            },
        )

    return handler


def test_more_than_1000_movies_are_read_across_pages():
    items = [_item(n) for n in range(1, 1002)]
    requests: list[httpx.Request] = []
    client = SiloClient(
        BASE_URL,
        API_KEY,
        transport=httpx.MockTransport(_paged_items_handler(items, record_path=requests)),
    )
    with client:
        movies = client.list_movies()

    assert len(movies) == 1001
    assert [movie["id"] for movie in movies] == [_plain(n) for n in range(1, 1002)]
    assert len(requests) == 2
    assert [req.url.params["StartIndex"] for req in requests] == ["0", "1000"]
    assert [req.url.params["Limit"] for req in requests] == ["1000", "1000"]
    assert requests[0].url.params["Recursive"] == "true"
    assert requests[0].url.params["IncludeItemTypes"] == "Movie"
    assert requests[0].url.params["Fields"] == "ProviderIds"


def test_exactly_1000_movies_need_no_second_page():
    items = [_item(n) for n in range(1, 1001)]
    requests: list[httpx.Request] = []
    client = SiloClient(
        BASE_URL,
        API_KEY,
        transport=httpx.MockTransport(_paged_items_handler(items, record_path=requests)),
    )
    with client:
        movies = client.list_movies()

    assert len(movies) == 1000
    assert len(requests) == 1
    assert requests[0].url.params["StartIndex"] == "0"
    assert requests[0].url.params["Limit"] == "1000"


def test_empty_library_is_empty_with_one_page():
    requests: list[httpx.Request] = []
    client = SiloClient(
        BASE_URL,
        API_KEY,
        transport=httpx.MockTransport(_paged_items_handler([], record_path=requests)),
    )
    with client:
        assert client.list_movies() == []
    assert len(requests) == 1


def test_total_rising_between_pages_is_not_truncated():
    page_items = {
        0: [_item(1), _item(2)],
        2: [_item(3), _item(4)],
        4: [_item(5)],
    }
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        start = int(req.url.params["StartIndex"])
        total = 3 if start == 0 else 5
        return httpx.Response(
            200,
            json={
                "Items": page_items.get(start, []),
                "TotalRecordCount": total,
                "StartIndex": start,
            },
        )

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        movies = client.list_movies()

    assert [movie["id"] for movie in movies] == [_plain(n) for n in range(1, 6)]
    assert [req.url.params["StartIndex"] for req in requests] == ["0", "2", "4"]


def test_total_falling_between_pages_stops_at_the_latest_count():
    page_items = {
        0: [_item(1), _item(2)],
        2: [_item(3), _item(4)],
    }
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        start = int(req.url.params["StartIndex"])
        total = 5 if start == 0 else 4
        return httpx.Response(
            200,
            json={
                "Items": page_items.get(start, []),
                "TotalRecordCount": total,
                "StartIndex": start,
            },
        )

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        movies = client.list_movies()

    assert [movie["id"] for movie in movies] == [_plain(n) for n in range(1, 5)]
    assert [req.url.params["StartIndex"] for req in requests] == ["0", "2"]


def test_empty_page_before_total_is_bad_response():
    def handler(req: httpx.Request) -> httpx.Response:
        start = int(req.url.params["StartIndex"])
        if start == 0:
            return httpx.Response(
                200,
                json={
                    "Items": [_item(1), _item(2)],
                    "TotalRecordCount": 5,
                    "StartIndex": 0,
                },
            )
        return httpx.Response(
            200,
            json={"Items": [], "TotalRecordCount": 5, "StartIndex": start},
        )

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_movies()
    assert exc_info.value.kind == "bad_response"


def test_first_page_empty_with_positive_total_is_bad_response():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Items": [], "TotalRecordCount": 1, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_movies()
    assert exc_info.value.kind == "bad_response"


@pytest.mark.parametrize(
    "total",
    [None, "5", True, -1, 2.5],
)
def test_malformed_total_record_count_is_bad_response(total):
    body = {"Items": [_item(1)]}
    if total is not None:
        body["TotalRecordCount"] = total

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_movies()
    assert exc_info.value.kind == "bad_response"


def test_bad_items_or_json_is_bad_response():
    bodies = [
        {"TotalRecordCount": 0},
        {"Items": "nope", "TotalRecordCount": 0},
        [],
    ]
    for body in bodies:

        def handler(req: httpx.Request, body=body) -> httpx.Response:
            return httpx.Response(200, json=body)

        client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
        with client:
            with pytest.raises(JellyfinError) as exc_info:
                client.list_movies()
        assert exc_info.value.kind == "bad_response"


def test_page_limit_raises_instead_of_returning_a_short_list():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        start = int(req.url.params["StartIndex"])
        return httpx.Response(
            200,
            json={
                "Items": [_item(start + n) for n in range(1, 1001)],
                "TotalRecordCount": 5000,
                "StartIndex": start,
            },
        )

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    client.MAX_PAGES = 2
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_movies()
    assert exc_info.value.kind == "bad_response"
    assert len(requests) == 2


def test_page_limit_is_never_above_1000():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    client.PAGE_SIZE = 5000
    with client:
        assert client.list_movies() == []
    assert requests[0].url.params["Limit"] == "1000"


def test_matching_fields_include_provider_ids_and_keep_items_without_them():
    items = [
        _item(1, provider_ids={"Tmdb": "123", "Tvdb": "456", "Imdb": "TT0012345"}),
        _item(2, provider_ids={"tmdb": "0", "tvdb": "bad", "imdb": "123"}),
        _item(3),
        _item(4, provider_ids=["not", "a", "dict"]),
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Items": items, "TotalRecordCount": 4, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        movies = client.list_movies()

    assert movies == [
        {
            "id": _plain(1),
            "tmdb_id": 123,
            "tvdb_id": 456,
            "imdb_id": "tt0012345",
        },
        {"id": _plain(2), "tmdb_id": None, "tvdb_id": None, "imdb_id": None},
        {"id": _plain(3), "tmdb_id": None, "tvdb_id": None, "imdb_id": None},
        {"id": _plain(4), "tmdb_id": None, "tvdb_id": None, "imdb_id": None},
    ]


def test_list_series_requests_series_and_parses_fields():
    items = [
        _item(
            10,
            provider_ids={"Tmdb": "270633", "Tvdb": "301824", "Imdb": "tt1234567"},
        )
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.params["IncludeItemTypes"] == "Series"
        return httpx.Response(200, json={"Items": items, "TotalRecordCount": 1, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        series = client.list_series()

    assert series == [
        {
            "id": _plain(10),
            "tmdb_id": 270633,
            "tvdb_id": 301824,
            "imdb_id": "tt1234567",
        }
    ]


def test_episodes_add_plain_series_id_and_numbers():
    items = [
        _item(
            20,
            provider_ids={"Tmdb": "99", "Tvdb": "88", "Imdb": "tt0000099"},
            SeriesId=to_dashed(_plain(10)),
            ParentIndexNumber=2,
            IndexNumber=3,
        ),
        _item(21, SeriesId="not-an-id", ParentIndexNumber="2", IndexNumber=-1),
        _item(22, SeriesId=None, ParentIndexNumber=True, IndexNumber=None),
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.params["IncludeItemTypes"] == "Episode"
        return httpx.Response(200, json={"Items": items, "TotalRecordCount": 3, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        episodes = client.list_episodes()

    assert episodes[0] == {
        "id": _plain(20),
        "tmdb_id": 99,
        "tvdb_id": 88,
        "imdb_id": "tt0000099",
        "series_id": _plain(10),
        "season": 2,
        "episode": 3,
    }
    assert episodes[1] == {
        "id": _plain(21),
        "tmdb_id": None,
        "tvdb_id": None,
        "imdb_id": None,
        "series_id": None,
        "season": None,
        "episode": None,
    }
    assert episodes[2]["series_id"] is None
    assert episodes[2]["season"] is None
    assert episodes[2]["episode"] is None


def test_malformed_item_rows_are_skipped():
    items = [
        "not a dict",
        {"ProviderIds": {"Tmdb": "1"}},
        {"Id": "not-a-uuid", "ProviderIds": {"Tmdb": "2"}},
        _item(1),
    ]

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Items": items, "TotalRecordCount": 4, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        movies = client.list_movies()

    assert [movie["id"] for movie in movies] == [_plain(1)]


def test_played_item_ids_are_paged_and_plain_hex_for_the_token_owner():
    pages = {
        0: [_item(1), _item(2)],
        2: [_item(3), "junk", {"Id": "bad"}],
    }
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path != f"/Users/{USER_ID}/Items":
            return httpx.Response(404)
        start = int(req.url.params["StartIndex"])
        return httpx.Response(
            200,
            json={
                "Items": pages.get(start, []),
                "TotalRecordCount": 5,
                "StartIndex": start,
            },
        )

    personal_token = "silo-personal-token"
    client = SiloClient(BASE_URL, personal_token, transport=httpx.MockTransport(handler))
    with client:
        played = client.played_item_ids(USER_ID)

    assert played == {_plain(1), _plain(2), _plain(3)}
    assert len(requests) == 2
    for req in requests:
        assert req.headers["Authorization"].endswith(f'Token="{personal_token}"')
        assert req.url.params["Recursive"] == "true"
        assert req.url.params["IncludeItemTypes"] == "Movie,Episode"
        assert req.url.params["IsPlayed"] == "true"
        assert req.url.params["Limit"] == "1000"
    assert [req.url.params["StartIndex"] for req in requests] == ["0", "2"]


def test_played_item_ids_fails_on_empty_page_before_total():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"Items": [], "TotalRecordCount": 1, "StartIndex": 0})

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.played_item_ids(USER_ID)
    assert exc_info.value.kind == "bad_response"


def test_list_users_refuses_without_calling_the_server():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json=[])

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.list_users()

    assert exc_info.value.kind == "bad_response"
    assert requests == []


def test_refresh_path_sends_only_media_updated_without_full_refresh():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        client.refresh_path("/media/movies/film.mkv")

    assert [req.method for req in requests] == ["POST"]
    assert [req.url.path for req in requests] == ["/Library/Media/Updated"]
    assert json.loads(requests[0].content.decode()) == {
        "Updates": [{"Path": "/media/movies/film.mkv", "UpdateType": "Created"}]
    }
    assert all(req.url.path != "/Library/Refresh" for req in requests)


def test_refresh_path_maps_errors_like_other_posts():
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    client = SiloClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        with pytest.raises(JellyfinError) as exc_info:
            client.refresh_path("/media/movies/film.mkv")
    assert exc_info.value.kind == "unauthorized"
