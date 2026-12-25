"""Task 165c: TmdbClient.list_items reads a TMDB list across pages.

Every request goes to a fake transport, never to real TMDB.
"""

import httpx
import pytest

from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError, TmdbErrorKind

API_KEY = "test-api-key-do-not-leak"


def make_client(handler):
    return TmdbClient(API_KEY, transport=httpx.MockTransport(handler))


def item(id_, media_type):
    return {"id": id_, "media_type": media_type}


def test_two_pages_dedupes_and_skips_people():
    requests = []

    def handler(request):
        requests.append(request)
        page = request.url.params["page"]
        if page == "1":
            body = {
                "id": 8227,
                "name": "Classics",
                "items": [
                    item(603, "movie"),
                    item(1396, "tv"),
                    item(287, "person"),
                ],
                "page": 1,
                "total_pages": 2,
            }
        else:
            body = {
                "id": 8227,
                "name": "Classics",
                "items": [
                    item(27205, "movie"),
                    item(603, "movie"),  # duplicate of page 1
                ],
                "page": 2,
                "total_pages": 2,
            }
        return httpx.Response(200, json=body)

    with make_client(handler) as client:
        result = client.list_items(8227)

    assert result == [
        (603, TitleType.MOVIE),
        (1396, TitleType.SERIES),
        (27205, TitleType.MOVIE),
    ]
    assert len(requests) == 2
    assert [r.url.path for r in requests] == ["/3/list/8227", "/3/list/8227"]
    assert [r.url.params["page"] for r in requests] == ["1", "2"]
    for request in requests:
        # The key appears only as the api_key query param, never elsewhere.
        assert request.url.params["api_key"] == API_KEY
        assert API_KEY not in request.url.path
        assert API_KEY not in str(request.url).replace(f"api_key={API_KEY}", "")


def test_missing_total_pages_reads_one_page():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={"id": 8227, "items": [item(603, "movie")], "page": 1},
        )

    with make_client(handler) as client:
        result = client.list_items(8227)

    assert result == [(603, TitleType.MOVIE)]
    assert len(requests) == 1


def test_total_pages_500_is_capped_at_50_requests():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": 8227,
                "items": [item(603, "movie")],
                "page": request.url.params["page"],
                "total_pages": 500,
            },
        )

    with make_client(handler) as client:
        result = client.list_items(8227)

    assert len(requests) == 50
    assert [r.url.params["page"] for r in requests] == [
        str(p) for p in range(1, 51)
    ]
    # Deduped across all 50 pages.
    assert result == [(603, TitleType.MOVIE)]


def test_bad_items_are_skipped_not_errors():
    def handler(request):
        return httpx.Response(
            200,
            json={
                "id": 8227,
                "items": [
                    item("603", "movie"),  # id as string
                    item(0, "movie"),
                    item(-1, "movie"),
                    item(True, "movie"),  # bool id
                    item(None, "movie"),
                    "not a dict",
                    {"media_type": "movie"},  # missing id
                    {"id": 603},  # missing media_type
                    item(1396, "tv"),  # the only good one
                ],
                "page": 1,
                "total_pages": 1,
            },
        )

    with make_client(handler) as client:
        result = client.list_items(8227)

    assert result == [(1396, TitleType.SERIES)]


def test_items_not_a_list_is_bad_response():
    def handler(request):
        return httpx.Response(200, json={"id": 8227, "items": {}, "page": 1})

    with make_client(handler) as client:
        with pytest.raises(TmdbError) as exc_info:
            client.list_items(8227)

    assert exc_info.value.kind == TmdbErrorKind.BAD_RESPONSE


def test_404_and_401_map_to_typed_errors_without_leaking_key():
    def not_found_handler(request):
        return httpx.Response(404, json={"status_code": 404})

    with make_client(not_found_handler) as client:
        with pytest.raises(TmdbError) as exc_info:
            client.list_items(8227)
    assert exc_info.value.kind == TmdbErrorKind.NOT_FOUND
    assert API_KEY not in str(exc_info.value)

    def unauthorized_handler(request):
        return httpx.Response(401, json={"status_code": 401})

    with make_client(unauthorized_handler) as client:
        with pytest.raises(TmdbError) as exc_info:
            client.list_items(8227)
    assert exc_info.value.kind == TmdbErrorKind.UNAUTHORIZED
    assert API_KEY not in str(exc_info.value)
