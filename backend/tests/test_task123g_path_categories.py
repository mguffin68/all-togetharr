"""Tests for per-path ``.Categories`` narrowing (Task 123g).

Prowlarr narrows ``.Categories`` for each search path in
``CardigannRequestGenerator.GetRequest``: a path runs only when its
``categories`` intersect the search's categories (inverted by a leading
``"!"``) and renders with the intersection in the search's order.
"""

from __future__ import annotations

from typing import Any

from all_togetharr.indexers.cardigann.search import build_requests

BASE_URL = "https://t.test/"

#: A torrentdd-like search block: two paths with int categories, one input.
SEARCH: dict[str, Any] = {
    "paths": [
        {"path": "browse.php", "categories": [1, 2, 3]},
        {"path": "browse18.php", "categories": [34, 35]},
    ],
    "inputs": {"cate": '{{ join .Categories "," }}'},
}


def _urls(requests: list[dict[str, Any]]) -> list[str]:
    return [r["url"] for r in requests]


def test_path_categories_narrows_each_path() -> None:
    requests = build_requests(SEARCH, {"Categories": ["1", "34"]}, base_url=BASE_URL)
    assert _urls(requests) == [
        "https://t.test/browse.php?cate=1",
        "https://t.test/browse18.php?cate=34",
    ]


def test_path_categories_intersection_in_search_order() -> None:
    requests = build_requests(SEARCH, {"Categories": ["3", "2"]}, base_url=BASE_URL)
    assert _urls(requests) == ["https://t.test/browse.php?cate=3%2C2"]


def test_path_categories_empty_search_keeps_both_paths() -> None:
    requests = build_requests(SEARCH, {"Categories": []}, base_url=BASE_URL)
    assert _urls(requests) == [
        "https://t.test/browse.php",
        "https://t.test/browse18.php",
    ]


def test_path_categories_int_categories_on_both_sides() -> None:
    requests = build_requests(SEARCH, {"Categories": [1]}, base_url=BASE_URL)
    assert _urls(requests) == ["https://t.test/browse.php?cate=1"]


def test_path_categories_bang_path_runs_with_empty_categories() -> None:
    search = {
        "paths": [{"path": "other.php", "categories": ["!", 34]}],
        "inputs": {"cate": '{{ join .Categories "," }}'},
    }
    requests = build_requests(search, {"Categories": ["1"]}, base_url=BASE_URL)
    assert _urls(requests) == ["https://t.test/other.php"]
    requests = build_requests(search, {"Categories": ["34"]}, base_url=BASE_URL)
    assert _urls(requests) == []


def test_path_without_categories_renders_full_list() -> None:
    search = {
        "paths": [{"path": "all.php"}],
        "inputs": {"cate": '{{ join .Categories "," }}'},
    }
    requests = build_requests(search, {"Categories": ["1", "34"]}, base_url=BASE_URL)
    assert _urls(requests) == ["https://t.test/all.php?cate=1%2C34"]


def test_path_categories_narrows_path_template() -> None:
    search = {
        "paths": [{"path": 'c/{{ join .Categories "-" }}/', "categories": [1, 2]}],
    }
    requests = build_requests(search, {"Categories": ["1", "2", "34"]}, base_url=BASE_URL)
    assert _urls(requests) == ["https://t.test/c/1-2/"]
