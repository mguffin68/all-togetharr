"""Route tests for GET /api/v1/discover/title/{type}/{tmdb_id}/extras."""

import json
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.discover_routes import (
    get_tmdb_client as discover_get_tmdb_client,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError, TmdbErrorKind
from all_togetharr.metadata.ttl_cache import EXTRAS_CACHE
from all_togetharr.platform import image_proxy
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.image_proxy import proxy_image_url

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"

URL = "/api/v1/discover/title"


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


def movie_body(**overrides):
    body = {
        "id": 603,
        "title": "A Made-up Movie",
        "tagline": "Nobody leaves the tower.",
        "runtime": 116,
        "vote_average": 8.26,
        "genres": [{"id": 18, "name": "Drama"}, {"id": 878, "name": "Sci-Fi"}],
        "release_dates": {
            "results": [
                {
                    "iso_3166_1": "DE",
                    "release_dates": [{"type": 3, "certification": "12"}],
                },
                {
                    "iso_3166_1": "US",
                    "release_dates": [{"type": 3, "certification": "PG-13"}],
                },
            ],
        },
        "credits": {
            "crew": [
                {
                    "id": 9001,
                    "name": "Mira Testwood",
                    "job": "Director",
                    "profile_path": None,
                },
                {
                    "id": 9001,
                    "name": "Mira Testwood",
                    "job": "Screenplay",
                    "profile_path": None,
                },
            ],
            "cast": [
                {
                    "id": 9002,
                    "name": "Odo Samplefield",
                    "character": "Keeper Vance",
                    "order": 0,
                    "profile_path": "/odo.jpg",
                },
            ],
        },
        "videos": {
            "results": [
                {
                    "key": "abcdefghijk",
                    "name": "Official Trailer",
                    "site": "YouTube",
                    "type": "Trailer",
                    "official": True,
                    "iso_639_1": "en",
                    "published_at": "2024-01-01T00:00:00.000Z",
                },
            ],
        },
    }
    body.update(overrides)
    return body


def series_body(**overrides):
    body = {
        "id": 1396,
        "name": "A Made-up Series",
        "tagline": None,
        "vote_average": 8.0,
        "episode_run_time": [52],
        "genres": [{"id": 18, "name": "Drama"}],
        "content_ratings": {
            "results": [{"iso_3166_1": "US", "rating": "TV-MA"}],
        },
        "created_by": [{"id": 9001, "name": "Mira Testwood", "profile_path": None}],
        "aggregate_credits": {
            "cast": [
                {
                    "id": 9002,
                    "name": "Odo Samplefield",
                    "order": 0,
                    "profile_path": "/odo.jpg",
                    "roles": [
                        {"character": "Young Vance", "episode_count": 2},
                        {"character": "Keeper Vance", "episode_count": 20},
                    ],
                },
            ],
        },
        "videos": {"results": []},
    }
    body.update(overrides)
    return body


class FakeExtrasTmdb:
    """Serves made-up extras bodies and records every request."""

    def __init__(self):
        self.requests = []
        self.bodies = {
            "/3/movie/603": movie_body(),
            "/3/movie/999": {"id": 999, "title": "Nothing Extra"},
            "/3/tv/1396": series_body(),
        }
        self.error_status = None
        self.error_body = None
        self.raw_response = None

    def __call__(self, request):
        self.requests.append(request)
        if self.error_status is not None:
            status = self.error_status
            body = self.error_body
            self.error_status = None
            self.error_body = None
            return httpx.Response(status, json=body)
        if self.raw_response is not None:
            return self.raw_response
        body = self.bodies.get(request.url.path)
        if body is None:
            return httpx.Response(404, json=_fixture("error_404.json"))
        return httpx.Response(200, json=body)


@pytest.fixture(autouse=True)
def clear_extras_cache():
    EXTRAS_CACHE.clear()
    yield
    EXTRAS_CACHE.clear()


@pytest.fixture
def fake():
    return FakeExtrasTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    client.app.dependency_overrides[discover_get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


def login_as(client, role=Role.VIEWER, name="Viewer"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert response.status_code == 200


def use_client(client, tmdb_client):
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb_client
    client.app.dependency_overrides[discover_get_tmdb_client] = lambda: tmdb_client


# --- Access ---


@pytest.mark.parametrize(
    "role",
    [Role.VIEWER, Role.REQUESTER, Role.MANAGER, Role.ADMIN],
)
def test_each_signed_in_role_gets_200(api, role):
    login_as(api, role)
    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200


def test_signed_out_gets_401(client):
    response = client.get(f"{URL}/movie/603/extras")
    assert response.status_code == 401


@pytest.mark.parametrize(
    "path",
    [
        f"{URL}/book/603/extras",
        f"{URL}/movie/0/extras",
        f"{URL}/movie/2147483648/extras",
    ],
)
def test_invalid_type_or_id_is_422(api, path):
    login_as(api)
    assert api.get(path).status_code == 422


# --- Response shape ---


def test_movie_extras_shape(api):
    login_as(api)
    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    body = response.json()

    assert set(body) == {
        "tagline",
        "certification",
        "runtime_minutes",
        "genres",
        "score",
        "people",
        "trailers",
    }
    assert body["tagline"] == "Nobody leaves the tower."
    assert body["certification"] == {"rating": "PG-13", "country": "US"}
    assert body["runtime_minutes"] == 116
    assert body["genres"] == ["Drama", "Sci-Fi"]
    assert body["score"] == 8.26
    assert body["people"] == [
        {
            "id": 9001,
            "name": "Mira Testwood",
            "roles": ["Director", "Writer"],
            "photo_path": None,
        },
        {
            "id": 9002,
            "name": "Odo Samplefield",
            "roles": ["Keeper Vance"],
            "photo_path": "/odo.jpg",
        },
    ]
    assert body["trailers"] == [
        {
            "youtube_id": "abcdefghijk",
            "name": "Official Trailer",
            "kind": "trailer",
            "language": None,
            "thumbnail_url": (
                "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2F"
                "abcdefghijk%2Fmqdefault.jpg&size=preview"
            ),
        },
    ]


def test_empty_title_returns_all_fields_empty(api):
    login_as(api)
    response = api.get(f"{URL}/movie/999/extras")
    assert response.status_code == 200
    assert response.json() == {
        "tagline": None,
        "certification": None,
        "runtime_minutes": None,
        "genres": [],
        "score": None,
        "people": [],
        "trailers": [],
    }


def test_every_trailer_has_thumbnail_url(api, fake):
    fake.bodies["/3/movie/603"]["videos"]["results"] = [
        {
            "key": "abcdefghijk",
            "name": "Trailer One",
            "site": "YouTube",
            "type": "Trailer",
            "official": True,
            "iso_639_1": "en",
            "published_at": "2024-01-01T00:00:00.000Z",
        },
        {
            "key": "abc_EFG-123",
            "name": "Teaser One",
            "site": "YouTube",
            "type": "Teaser",
            "official": True,
            "iso_639_1": "en",
            "published_at": "2024-01-02T00:00:00.000Z",
        },
    ]
    login_as(api)
    body = api.get(f"{URL}/movie/603/extras").json()
    assert len(body["trailers"]) == 2
    for trailer in body["trailers"]:
        assert "thumbnail_url" in trailer
        assert trailer["thumbnail_url"] == proxy_image_url(
            f"https://i.ytimg.com/vi/{trailer['youtube_id']}/mqdefault.jpg",
            "preview",
        )
    assert body["trailers"][0]["thumbnail_url"] == (
        "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2F"
        "abcdefghijk%2Fmqdefault.jpg&size=preview"
    )
    assert body["trailers"][1]["thumbnail_url"] == (
        "/api/v1/images?src=https%3A%2F%2Fi.ytimg.com%2Fvi%2F"
        "abc_EFG-123%2Fmqdefault.jpg&size=preview"
    )


def test_series_extras_shape(api):
    login_as(api)
    body = api.get(f"{URL}/series/1396/extras").json()
    assert body["certification"] == {"rating": "TV-MA", "country": "US"}
    assert body["runtime_minutes"] == 52
    assert body["people"][0]["roles"] == ["Creator"]
    assert body["people"][1]["roles"] == ["Keeper Vance", "Young Vance"]


# --- Caching ---


def test_one_tmdb_request_then_cache(api, fake):
    login_as(api)
    first = api.get(f"{URL}/movie/603/extras")
    assert first.status_code == 200
    assert len(fake.requests) == 1

    second = api.get(f"{URL}/movie/603/extras")
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(fake.requests) == 1

    request = fake.requests[0]
    assert request.url.path == "/3/movie/603"
    assert request.url.params["append_to_response"] == "credits,videos,release_dates"
    assert request.url.params["include_video_language"] == "en"


def test_series_request_parameters_in_german(api, fake):
    login_as(api)
    with TmdbClient(
        "key", "de-DE", transport=httpx.MockTransport(fake)
    ) as tmdb_de:
        use_client(api, tmdb_de)
        response = api.get(f"{URL}/series/1396/extras")
    assert response.status_code == 200
    assert len(fake.requests) == 1
    request = fake.requests[0]
    assert request.url.path == "/3/tv/1396"
    assert request.url.params["append_to_response"] == (
        "aggregate_credits,videos,content_ratings"
    )
    assert request.url.params["include_video_language"] == "de,en"


def test_language_change_is_not_served_from_cache(api, fake):
    login_as(api)
    with TmdbClient(
        "key", "en-US", transport=httpx.MockTransport(fake)
    ) as tmdb_en, TmdbClient(
        "key", "de-DE", transport=httpx.MockTransport(fake)
    ) as tmdb_de:
        use_client(api, tmdb_en)
        assert api.get(f"{URL}/series/1396/extras").status_code == 200
        assert len(fake.requests) == 1

        use_client(api, tmdb_de)
        assert api.get(f"{URL}/series/1396/extras").status_code == 200
        assert len(fake.requests) == 2

        assert api.get(f"{URL}/series/1396/extras").status_code == 200
        assert len(fake.requests) == 2


def test_region_change_is_not_served_from_cache(api, fake):
    login_as(api)
    with TmdbClient(
        "key", "en-US", transport=httpx.MockTransport(fake)
    ) as tmdb_us, TmdbClient(
        "key", "en-US", transport=httpx.MockTransport(fake), region="DE"
    ) as tmdb_de:
        use_client(api, tmdb_us)
        assert api.get(f"{URL}/movie/603/extras").json()["certification"] == {
            "rating": "PG-13",
            "country": "US",
        }
        assert len(fake.requests) == 1

        use_client(api, tmdb_de)
        assert api.get(f"{URL}/movie/603/extras").json()["certification"] == {
            "rating": "12",
            "country": "DE",
        }
        assert len(fake.requests) == 2

        assert api.get(f"{URL}/movie/603/extras").status_code == 200
        assert len(fake.requests) == 2


def test_errors_are_not_cached(api, fake):
    login_as(api)
    fake.error_status = 500
    first = api.get(f"{URL}/movie/603/extras")
    assert first.status_code == 502
    assert first.json()["code"] == "network"
    assert len(fake.requests) == 1
    assert len(EXTRAS_CACHE._store) == 0

    second = api.get(f"{URL}/movie/603/extras")
    assert second.status_code == 200
    assert len(fake.requests) == 2
    assert len(EXTRAS_CACHE._store) == 1


def test_not_found_error_contract(api, fake):
    login_as(api)
    fake.error_status = 404
    fake.error_body = _fixture("error_404.json")
    response = api.get(f"{URL}/movie/424242/extras")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
    assert len(EXTRAS_CACHE._store) == 0


def test_rate_limited_error_contract(api, fake):
    login_as(api)
    fake.error_status = 429
    fake.error_body = {}
    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 503
    assert response.json()["code"] == "rate_limited"


def test_unauthorized_error_contract(api, fake):
    login_as(api)
    fake.error_status = 401
    fake.error_body = {}
    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 502
    assert response.json()["code"] == "unauthorized"


def test_bad_response_error_contract(api, fake):
    login_as(api)
    fake.raw_response = httpx.Response(200, json=[1, 2, 3])
    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 502
    assert response.json()["code"] == "bad_response"


def test_not_configured_error_contract(client):
    login_as(client)

    def missing_key():
        raise TmdbError(TmdbErrorKind.NOT_CONFIGURED)

    client.app.dependency_overrides[get_tmdb_client] = missing_key
    client.app.dependency_overrides[discover_get_tmdb_client] = missing_key
    try:
        response = client.get(f"{URL}/movie/603/extras")
    finally:
        client.app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["code"] == "not_configured"


def test_extras_cache_is_bounded():
    assert EXTRAS_CACHE._max_entries == 300
    assert EXTRAS_CACHE._ttl == 21600


# --- Malformed parts ---


@pytest.mark.parametrize(
    "bad_value",
    [None, [], "x", "missing"],
)
@pytest.mark.parametrize(
    ("part", "field"),
    [
        ("credits", "people"),
        ("videos", "trailers"),
        ("release_dates", "certification"),
    ],
)
def test_malformed_part_is_empty_and_others_intact(api, fake, part, field, bad_value):
    body = movie_body()
    if bad_value == "missing":
        body.pop(part)
    else:
        body[part] = bad_value
    fake.bodies["/3/movie/603"] = body
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    data = response.json()
    if field == "trailers":
        assert data[field] == []
        assert data["people"]
        assert data["certification"] is not None
    elif field == "people":
        assert data[field] == []
        assert data["trailers"]
        assert data["certification"] is not None
    else:
        assert data[field] is None
        assert data["people"]
        assert data["trailers"]


# --- Odd numbers and dates from TMDB never fail the answer ---


def test_route_huge_score_400_digits_returns_empty_score(api, fake):
    fake.bodies["/3/movie/603"] = movie_body(vote_average=10**400)
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    data = response.json()
    assert data["score"] is None
    assert data["tagline"] == "Nobody leaves the tower."
    assert data["runtime_minutes"] == 116
    assert data["people"]
    assert data["trailers"]


def test_route_score_above_ten_is_null_and_ten_is_kept(api, fake):
    login_as(api)
    fake.bodies["/3/movie/603"] = movie_body(vote_average=10.5)
    assert api.get(f"{URL}/movie/603/extras").json()["score"] is None

    EXTRAS_CACHE.clear()
    fake.bodies["/3/movie/603"] = movie_body(vote_average=10)
    assert api.get(f"{URL}/movie/603/extras").json()["score"] == 10.0


@pytest.mark.parametrize("runtime", [10**400, 100_001, -5, 0])
def test_route_huge_or_too_long_runtime_is_null(api, fake, runtime):
    fake.bodies["/3/movie/603"] = movie_body(runtime=runtime)
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    data = response.json()
    assert data["runtime_minutes"] is None
    assert data["tagline"] == "Nobody leaves the tower."
    assert data["people"]


def test_route_huge_person_id_leaves_people_empty_and_rest_intact(api, fake):
    body = movie_body()
    body["credits"] = {
        "crew": [],
        "cast": [
            {
                "id": 10**400,
                "name": "Huge Id",
                "character": "X",
                "order": 0,
                "profile_path": None,
            },
        ],
    }
    fake.bodies["/3/movie/603"] = body
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    data = response.json()
    assert data["people"] == []
    assert data["tagline"] == "Nobody leaves the tower."
    assert data["trailers"]
    assert data["certification"] is not None


def test_route_huge_episode_count_leaves_roles_empty_and_rest_intact(api, fake):
    body = series_body()
    body["aggregate_credits"]["cast"][0]["roles"] = [
        {"character": "Huge Count", "episode_count": 10**400},
    ]
    fake.bodies["/3/tv/1396"] = body
    login_as(api)

    response = api.get(f"{URL}/series/1396/extras")
    assert response.status_code == 200
    data = response.json()
    odo = next(p for p in data["people"] if p["id"] == 9002)
    assert odo["roles"] == []
    assert data["runtime_minutes"] == 52
    assert data["certification"] == {"rating": "TV-MA", "country": "US"}


def test_route_extreme_published_dates_do_not_fail(api, fake):
    body = movie_body()
    body["videos"]["results"] = [
        {
            "key": "abcdefghijk",
            "name": "Extreme One",
            "site": "YouTube",
            "type": "Trailer",
            "official": True,
            "iso_639_1": "en",
            "published_at": "0001-01-01T00:00:00+23:59",
        },
        {
            "key": "abc_EFG-123",
            "name": "Extreme Two",
            "site": "YouTube",
            "type": "Trailer",
            "official": True,
            "iso_639_1": "en",
            "published_at": "9999-12-31T23:59:59-23:59",
        },
    ]
    fake.bodies["/3/movie/603"] = body
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    assert len(response.json()["trailers"]) == 2


def test_route_boolean_or_float_release_type_is_not_a_rating(api, fake):
    body = movie_body(release_dates={
        "results": [
            {
                "iso_3166_1": "US",
                "release_dates": [
                    {"type": True, "certification": "BOOL"},
                    {"type": 3.0, "certification": "FLOAT"},
                ],
            },
        ],
    })
    fake.bodies["/3/movie/603"] = body
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    assert response.json()["certification"] is None


@pytest.mark.parametrize("bad_score", [float("nan"), float("inf"), float("-inf")])
def test_route_non_finite_score_is_null(api, fake, bad_score):
    raw = json.dumps(movie_body(vote_average=bad_score)).encode()
    fake.raw_response = httpx.Response(
        200, content=raw, headers={"content-type": "application/json"}
    )
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    assert response.json()["score"] is None


def test_route_combined_odd_numbers_and_dates_returns_200(api, fake):
    body = movie_body(
        vote_average=10**400,
        runtime=10**400,
        release_dates={
            "results": [
                {
                    "iso_3166_1": "US",
                    "release_dates": [
                        {"type": 3.0, "certification": "PG-13"},
                        {"type": True, "certification": "R"},
                    ],
                },
            ],
        },
        credits={
            "crew": [{"id": 10**400, "name": "Huge", "job": "Director"}],
            "cast": [
                {
                    "id": 10**400,
                    "name": "Huge",
                    "character": "X",
                    "order": 10**400,
                },
            ],
        },
        videos={
            "results": [
                {
                    "key": "abcdefghijk",
                    "name": "Extreme",
                    "site": "YouTube",
                    "type": "Trailer",
                    "official": True,
                    "iso_639_1": "en",
                    "published_at": "0001-01-01T00:00:00+23:59",
                },
            ],
        },
    )
    fake.bodies["/3/movie/603"] = body
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 200
    data = response.json()
    assert data["score"] is None
    assert data["runtime_minutes"] is None
    assert data["certification"] is None
    assert data["people"] == []
    assert len(data["trailers"]) == 1
    assert data["tagline"] == "Nobody leaves the tower."


def test_route_unreadable_json_with_5000_digit_integer_is_502(api, fake):
    raw = b'{"id": 603, "title": "x", "runtime": ' + b"9" * 5000 + b"}"
    fake.raw_response = httpx.Response(
        200, content=raw, headers={"content-type": "application/json"}
    )
    login_as(api)

    response = api.get(f"{URL}/movie/603/extras")
    assert response.status_code == 502
    assert response.json()["code"] == "bad_response"


# --- Closes review fault O-B1: YouTube thumbnail fetch timeout ---


def test_youtube_thumbnail_fetch_uses_three_second_timeout(monkeypatch):
    seen = []

    class FakeResponse:
        status_code = 200
        headers = {"content-type": "image/jpeg"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def iter_bytes(self, size):
            yield b"\xff\xd8\xff\xe0"

    class FakeClient:
        def __init__(self, timeout=None, **kwargs):
            seen.append(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url):
            return FakeResponse()

    monkeypatch.setattr(image_proxy.httpx, "Client", FakeClient)
    content, content_type = image_proxy.fetch_image(
        "https://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg"
    )
    assert content == b"\xff\xd8\xff\xe0"
    assert content_type == "image/jpeg"
    image_proxy.fetch_image("https://image.tmdb.org/t/p/w342/poster.jpg")
    assert seen == [3.0, 10.0]
