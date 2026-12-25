"""Task 100a: fanart.tv + TMDB artwork source clients and fanart settings."""

import logging

import httpx
import pytest

import all_togetharr.platform.settings_routes as settings_routes
from all_togetharr.catalog.models import TitleType
from all_togetharr.metadata.artwork_types import ArtworkImage
from all_togetharr.metadata.fanart import (
    FanartArtwork,
    FanartClient,
    FanartError,
    FanartErrorKind,
    _parse_likes,
)
from all_togetharr.metadata.tmdb import (
    TmdbClient,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

API_KEY = "test-fanart-api-key-do-not-leak"
CLIENT_KEY = "test-fanart-client-key-do-not-leak"

def img(url, lang="en", likes=0, **extra):
    # The real fanart.tv API sends likes as strings (e.g. "12"), so mimic that.
    item = {"id": 1, "url": url, "lang": lang, "likes": str(likes)}
    item.update(extra)
    return item


MOVIE_BODY = {
    "movieposter": [
        img("https://fanart.tv/fanart/movies/603/movieposter/1/low.jpg", "en", 5),
        img("https://fanart.tv/fanart/movies/603/movieposter/2/high.jpg", "en", 20),
        img("https://fanart.tv/fanart/movies/603/movieposter/3/mid.jpg", "fr", 10),
    ],
    "moviebackground": [
        img("https://fanart.tv/fanart/movies/603/moviebackground/1/bg.jpg", "en", 3),
    ],
    "hdmovielogo": [
        img("https://fanart.tv/fanart/movies/603/hdmovielogo/1/logo.png", "en", 8),
    ],
    "moviethumb": [
        img("https://fanart.tv/fanart/movies/603/moviethumb/1/thumb.jpg", "en", 1),
    ],
    "moviebanner": [
        img("https://fanart.tv/fanart/movies/603/moviebanner/1/banner.jpg", "en", 2),
    ],
}

TV_BODY = {
    "tvposter": [
        img("https://fanart.tv/fanart/tv/1396/tvposter/1/a.jpg", "en", 7),
        img("https://fanart.tv/fanart/tv/1396/tvposter/2/b.jpg", "en", 9),
    ],
    "showbackground": [
        img("https://fanart.tv/fanart/tv/1396/showbackground/1/bg.jpg", "en", 4),
    ],
    "hdtvlogo": [
        img("https://fanart.tv/fanart/tv/1396/hdtvlogo/1/logo.png", "en", 6),
    ],
    "seasonposter": [
        img("https://fanart.tv/fanart/tv/1396/seasonposter/1/s1.jpg", "en", 2, season=1),
    ],
    "tvthumb": [
        img("https://fanart.tv/fanart/tv/1396/tvthumb/1/t.jpg", "en", 1),
    ],
}


def art(url, lang, likes):
    return ArtworkImage("fanart", url, url, lang, likes)


def fanart_client(handler, **kwargs):
    return FanartClient(API_KEY, transport=httpx.MockTransport(handler), **kwargs)


def fanart_client_with_keys(handler, client_key=CLIENT_KEY):
    return FanartClient(API_KEY, client_key, transport=httpx.MockTransport(handler))


def movie_handler(request):
    if request.url.path == "/v3/movies/603":
        return httpx.Response(200, json=MOVIE_BODY)
    return httpx.Response(404, json={"error": "not found"})


def tv_handler(request):
    if request.url.path == "/v3/tv/1396":
        return httpx.Response(200, json=TV_BODY)
    return httpx.Response(404, json={"error": "not found"})


# --- fanart movie parsing ---


def test_movie_artwork_parses_posters_backgrounds_logos():
    with fanart_client(movie_handler) as client:
        artwork = client.movie_artwork(603)

    assert artwork.posters == [
        art("https://fanart.tv/fanart/movies/603/movieposter/2/high.jpg", "en", 20),
        art("https://fanart.tv/fanart/movies/603/movieposter/3/mid.jpg", "fr", 10),
        art("https://fanart.tv/fanart/movies/603/movieposter/1/low.jpg", "en", 5),
    ]
    assert artwork.backgrounds == [
        art("https://fanart.tv/fanart/movies/603/moviebackground/1/bg.jpg", "en", 3),
    ]
    assert artwork.logos == [
        art("https://fanart.tv/fanart/movies/603/hdmovielogo/1/logo.png", "en", 8),
    ]


def test_movie_artwork_sends_the_key_as_a_query_param():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("api_key"))
        return httpx.Response(200, json=MOVIE_BODY)

    with fanart_client(handler) as client:
        client.movie_artwork(603)

    assert seen == [API_KEY]


def test_movie_artwork_sends_the_client_key_only_when_set():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("client_key"))
        return httpx.Response(200, json=MOVIE_BODY)

    with fanart_client_with_keys(handler) as client:
        client.movie_artwork(603)

    assert seen == [CLIENT_KEY]


def test_movie_artwork_omits_the_client_key_when_not_set():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("client_key"))
        return httpx.Response(200, json=MOVIE_BODY)

    with fanart_client(handler) as client:
        client.movie_artwork(603)

    assert seen == [None]


def test_movie_artwork_sorts_each_list_by_likes_desc():
    body = {
        "movieposter": [
            img("https://fanart.tv/fanart/movies/603/movieposter/1/a.jpg", "en", 1),
            img("https://fanart.tv/fanart/movies/603/movieposter/2/b.jpg", "en", 99),
            img("https://fanart.tv/fanart/movies/603/movieposter/3/c.jpg", "en", 50),
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert [img.likes for img in artwork.posters] == [99, 50, 1]


def test_string_likes_sort_like_the_real_api():
    """fanart.tv sends likes as strings; "12" must outrank "7" and "3"."""
    body = {
        "movieposter": [
            {"id": 1, "url": "https://fanart.tv/fanart/movies/603/movieposter/1/a.jpg",
             "lang": "en", "likes": "3"},
            {"id": 2, "url": "https://fanart.tv/fanart/movies/603/movieposter/2/b.jpg",
             "lang": "en", "likes": "12"},
            {"id": 3, "url": "https://fanart.tv/fanart/movies/603/movieposter/3/c.jpg",
             "lang": "en", "likes": "7"},
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert [item.likes for item in artwork.posters] == [12, 7, 3]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("12", 12),          # real API: likes are strings
        (" 3 ", 3),          # surrounding whitespace is stripped
        ("12.0", 12),        # numeric float strings
        ("12.7", 12),        # float strings truncate via int(float(...))
        (12, 12),            # plain int still accepted
        (7.9, 7),            # float truncates, not rounds
        ("many", 0),         # non-numeric string
        ("", 0),
        (None, 0),
        (True, 0),           # bools are rejected
        (False, 0),
        (-5, 0),             # negatives become 0
        ("-5", 0),
        (["12"], 0),         # wrong types
        ({"likes": 12}, 0),
    ],
)
def test_parse_likes_accepts_strings_floats_and_ints(value, expected):
    assert _parse_likes(value) == expected


def test_movie_artwork_skips_missing_and_odd_fields():
    body = {
        "movieposter": [
            {"id": 1, "url": "", "lang": "en", "likes": 5},
            img("https://fanart.tv/fanart/movies/603/movieposter/2/ok.jpg", "en", 5),
            {"id": 3, "url": "https://fanart.tv/fanart/movies/603/movieposter/3/no-likes.jpg",
             "lang": "en"},
            {"id": 4, "url": "https://fanart.tv/fanart/movies/603/movieposter/4/no-lang.jpg",
             "likes": "many"},
            "not-a-dict",
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert [img.url for img in artwork.posters] == [
        "https://fanart.tv/fanart/movies/603/movieposter/2/ok.jpg",
        "https://fanart.tv/fanart/movies/603/movieposter/3/no-likes.jpg",
        "https://fanart.tv/fanart/movies/603/movieposter/4/no-lang.jpg",
    ]
    assert artwork.posters[1].likes == 0
    assert artwork.posters[2].likes == 0
    assert artwork.posters[2].lang is None


def test_movie_artwork_empty_lists_give_empty_artwork():
    def handler(request):
        return httpx.Response(200, json={
            "movieposter": [],
            "moviebackground": [],
            "hdmovielogo": [],
        })

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert artwork == FanartArtwork(posters=[], backgrounds=[], logos=[])


def test_movie_artwork_missing_keys_give_empty_artwork():
    def handler(request):
        return httpx.Response(200, json={"some_other_key": []})

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert artwork == FanartArtwork(posters=[], backgrounds=[], logos=[])


def test_movie_artwork_404_returns_empty_artwork():
    def handler(request):
        return httpx.Response(404, json={"error": "not found"})

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603)

    assert artwork == FanartArtwork(posters=[], backgrounds=[], logos=[])


def test_movie_artwork_falls_back_to_imdb_id_on_404():
    requests = []

    def handler(request):
        requests.append(request.url.path)
        if request.url.path == "/v3/movies/tt0133093":
            return httpx.Response(200, json=MOVIE_BODY)
        return httpx.Response(404, json={"error": "not found"})

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603, imdb_id="tt0133093")

    assert requests == ["/v3/movies/603", "/v3/movies/tt0133093"]
    assert artwork.posters[0].likes == 20


def test_movie_artwork_imdb_fallback_404_returns_empty_artwork():
    def handler(request):
        return httpx.Response(404, json={"error": "not found"})

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603, imdb_id="tt0133093")

    assert artwork == FanartArtwork(posters=[], backgrounds=[], logos=[])


def test_movie_artwork_does_not_try_imdb_when_tmdb_id_succeeds():
    requests = []

    def handler(request):
        requests.append(request.url.path)
        return httpx.Response(200, json=MOVIE_BODY)

    with fanart_client(handler) as client:
        artwork = client.movie_artwork(603, imdb_id="tt0133093")

    assert requests == ["/v3/movies/603"]
    assert artwork.posters[0].likes == 20


# --- fanart tv parsing ---


def test_tv_artwork_parses_posters_backgrounds_logos():
    with fanart_client(tv_handler) as client:
        artwork = client.tv_artwork(1396)

    assert [img.likes for img in artwork.posters] == [9, 7]
    assert artwork.posters[0].url == "https://fanart.tv/fanart/tv/1396/tvposter/2/b.jpg"
    assert artwork.backgrounds == [
        art("https://fanart.tv/fanart/tv/1396/showbackground/1/bg.jpg", "en", 4),
    ]
    assert artwork.logos == [
        art("https://fanart.tv/fanart/tv/1396/hdtvlogo/1/logo.png", "en", 6),
    ]


def test_tv_artwork_404_returns_empty_artwork():
    def handler(request):
        return httpx.Response(404, json={"error": "not found"})

    with fanart_client(handler) as client:
        artwork = client.tv_artwork(1396)

    assert artwork == FanartArtwork(posters=[], backgrounds=[], logos=[])


# --- fanart error kinds ---


@pytest.mark.parametrize("status", [401, 403])
def test_unauthorized_raises_typed_error(status):
    def handler(request):
        return httpx.Response(status, json={"error": "bad key"})

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.UNAUTHORIZED
    assert "unauthorized" in str(caught.value).lower() or caught.value.detail


def test_rate_limited_raises_typed_error_with_retry_after():
    def handler(request):
        return httpx.Response(429, json={"error": "slow down"}, headers={"Retry-After": "7"})

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.RATE_LIMITED
    assert caught.value.retry_after == 7


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_errors_raise_unreachable(status):
    def handler(request):
        return httpx.Response(status, text="bad")

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.UNREACHABLE


@pytest.mark.parametrize(
    "exception",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("timed out"),
    ],
)
def test_transport_errors_raise_unreachable(exception):
    def handler(request):
        raise exception

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.UNREACHABLE


def test_html_response_raises_bad_response():
    def handler(request):
        return httpx.Response(200, text="<html><body>not json</body></html>",
                              headers={"content-type": "text/html"})

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.BAD_RESPONSE
    assert "web page" in caught.value.detail


def test_garbage_response_raises_bad_response():
    def handler(request):
        return httpx.Response(200, text="not json at all")

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.BAD_RESPONSE


def test_non_object_response_raises_bad_response():
    def handler(request):
        return httpx.Response(200, json=["not", "an", "object"])

    with fanart_client(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert caught.value.kind is FanartErrorKind.BAD_RESPONSE


def test_errors_never_carry_the_keys(caplog):
    def handler(request):
        return httpx.Response(500, text=f"echo {API_KEY} {CLIENT_KEY}")

    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with fanart_client_with_keys(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert API_KEY not in str(caught.value)
    assert CLIENT_KEY not in str(caught.value)
    assert API_KEY not in caught.value.detail
    assert CLIENT_KEY not in caught.value.detail
    assert API_KEY not in caplog.text
    assert CLIENT_KEY not in caplog.text


def test_errors_never_carry_the_keys_on_transport_error(caplog):
    def handler(request):
        raise httpx.ConnectError(
            f"failed: /v3/movies/603?api_key={API_KEY}&client_key={CLIENT_KEY}"
        )

    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with fanart_client_with_keys(handler) as client, pytest.raises(FanartError) as caught:
        client.movie_artwork(603)

    assert API_KEY not in str(caught.value)
    assert CLIENT_KEY not in str(caught.value)
    assert API_KEY not in caught.value.detail
    assert CLIENT_KEY not in caught.value.detail
    assert API_KEY not in caplog.text
    assert CLIENT_KEY not in caplog.text


# --- TMDB additions ---

TMDB_KEY = "test-tmdb-key-do-not-leak"


def tmdb_client(handler, **kwargs):
    return TmdbClient(TMDB_KEY, transport=httpx.MockTransport(handler), **kwargs)


def test_details_parse_backdrop_path():
    def handler(request):
        if request.url.path == "/3/movie/603":
            return httpx.Response(200, json={
                "id": 603,
                "title": "The Matrix",
                "release_date": "1999-03-31",
                "overview": "A hacker learns what the world really is.",
                "poster_path": "/poster1.jpg",
                "backdrop_path": "/backdrop1.jpg",
                "runtime": 136,
                "external_ids": {"imdb_id": "tt0133093", "tvdb_id": None},
            })
        return httpx.Response(404, json={})

    with tmdb_client(handler) as client:
        details = client.details(603, TitleType.MOVIE)

    assert details.backdrop_path == "/backdrop1.jpg"


def test_details_backdrop_path_is_optional():
    def handler(request):
        return httpx.Response(200, json={
            "id": 603,
            "title": "The Matrix",
            "release_date": "1999-03-31",
            "overview": "A hacker learns what the world really is.",
            "poster_path": "/poster1.jpg",
            "runtime": 136,
            "external_ids": {"imdb_id": "tt0133093", "tvdb_id": None},
        })

    with tmdb_client(handler) as client:
        details = client.details(603, TitleType.MOVIE)

    assert details.backdrop_path is None


def test_preview_parses_backdrop_path():
    def handler(request):
        return httpx.Response(200, json={
            "id": 603,
            "title": "The Matrix",
            "release_date": "1999-03-31",
            "overview": "A hacker learns what the world really is.",
            "poster_path": "/poster1.jpg",
            "backdrop_path": "/backdrop1.jpg",
        })

    with tmdb_client(handler) as client:
        preview = client.preview(603, TitleType.MOVIE)

    assert preview.backdrop_path == "/backdrop1.jpg"


def test_images_parse_posters_and_backdrops():
    def handler(request):
        if request.url.path == "/3/movie/603/images":
            return httpx.Response(200, json={
                "id": 603,
                "posters": [
                    {"file_path": "/p1.jpg", "iso_639_1": "en",
                     "vote_count": 12.4, "width": 500, "height": 750},
                    {"file_path": "/p2.jpg", "iso_639_1": "fr",
                     "vote_count": 3.6, "width": 500, "height": 750},
                ],
                "backdrops": [
                    {"file_path": "/b1.jpg", "iso_639_1": "en",
                     "vote_count": 9, "width": 1920, "height": 1080},
                ],
            })
        return httpx.Response(404, json={})

    with tmdb_client(handler) as client:
        images = client.images(603, TitleType.MOVIE)

    assert images.posters == [
        ArtworkImage("tmdb", "https://image.tmdb.org/t/p/original/p1.jpg",
                     "https://image.tmdb.org/t/p/w342/p1.jpg", "en", 12, 500, 750),
        ArtworkImage("tmdb", "https://image.tmdb.org/t/p/original/p2.jpg",
                     "https://image.tmdb.org/t/p/w342/p2.jpg", "fr", 4, 500, 750),
    ]
    assert images.backdrops == [
        ArtworkImage("tmdb", "https://image.tmdb.org/t/p/original/b1.jpg",
                     "https://image.tmdb.org/t/p/w780/b1.jpg", "en", 9, 1920, 1080),
    ]


def test_images_send_the_configured_language_two_letter_code():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("include_image_language"))
        return httpx.Response(200, json={"posters": [], "backdrops": []})

    with tmdb_client(handler, language="fr-FR") as client:
        client.images(603, TitleType.MOVIE)

    assert seen == ["fr,null"]


def test_images_use_en_null_for_the_default_language():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("include_image_language"))
        return httpx.Response(200, json={"posters": [], "backdrops": []})

    with tmdb_client(handler) as client:
        client.images(1396, TitleType.SERIES)

    assert seen == ["en,null"]


def test_images_skip_odd_items_and_missing_categories():
    def handler(request):
        return httpx.Response(200, json={
            "posters": [
                {"file_path": "/p1.jpg", "iso_639_1": "en",
                 "vote_count": 1, "width": 500, "height": 750},
                {"file_path": "", "iso_639_1": "en", "vote_count": 1},
                {"iso_639_1": "en", "vote_count": 1},
                "not-a-dict",
            ],
        })

    with tmdb_client(handler) as client:
        images = client.images(603, TitleType.MOVIE)

    assert [img.url for img in images.posters] == ["https://image.tmdb.org/t/p/original/p1.jpg"]
    assert images.backdrops == []


def test_images_tv_uses_the_tv_endpoint():
    seen = []

    def handler(request):
        seen.append(request.url.path)
        return httpx.Response(200, json={"posters": [], "backdrops": []})

    with tmdb_client(handler) as client:
        client.images(1396, TitleType.SERIES)

    assert seen == ["/3/tv/1396/images"]


# --- settings: fanart keys are secrets ---

PASSWORD = "correct horse battery"
SECRET = "super-secret-fanart-key-123"
CLIENT_SECRET = "super-secret-fanart-client-key-456"
SETTINGS_URL = "/api/v1/settings"


def login_as(client, role=Role.ADMIN, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def test_fanart_keys_are_secret_and_never_returned(client):
    login_as(client)

    put_key = client.put(f"{SETTINGS_URL}/fanart.api_key", json={"value": SECRET})
    put_client = client.put(f"{SETTINGS_URL}/fanart.client_key", json={"value": CLIENT_SECRET})
    one_key = client.get(f"{SETTINGS_URL}/fanart.api_key")
    one_client = client.get(f"{SETTINGS_URL}/fanart.client_key")
    everything = client.get(SETTINGS_URL)

    assert put_key.status_code == 200
    assert put_client.status_code == 200
    assert one_key.json() == {
        "key": "fanart.api_key", "value": None, "secret": True, "is_set": True,
    }
    assert one_client.json() == {
        "key": "fanart.client_key", "value": None, "secret": True, "is_set": True,
    }
    for response in (put_key, put_client, one_key, one_client, everything):
        assert SECRET not in response.text
        assert CLIENT_SECRET not in response.text


def test_fanart_enabled_defaults_to_false_and_round_trips(client):
    login_as(client)

    default = client.get(f"{SETTINGS_URL}/fanart.enabled")
    assert default.json()["value"] is False
    assert default.json()["secret"] is False

    put = client.put(f"{SETTINGS_URL}/fanart.enabled", json={"value": True})
    assert put.status_code == 200
    assert put.json()["value"] is True
    assert client.get(f"{SETTINGS_URL}/fanart.enabled").json()["value"] is True

    put_back = client.put(f"{SETTINGS_URL}/fanart.enabled", json={"value": False})
    assert put_back.status_code == 200
    assert client.get(f"{SETTINGS_URL}/fanart.enabled").json()["value"] is False


def test_fanart_enabled_appears_in_the_settings_list(client):
    login_as(client)

    items = {item["key"]: item for item in client.get(SETTINGS_URL).json()}

    assert items["fanart.enabled"] == {
        "key": "fanart.enabled",
        "value": False,
        "secret": False,
        "is_set": False,
    }
    assert items["fanart.api_key"]["secret"] is True
    assert items["fanart.client_key"]["secret"] is True


# --- settings: fanart test route ---

TEST_URL = "/api/v1/settings/fanart/test"


def fake_fanart(handler):
    def factory(api_key, client_key=None, **kwargs):
        return FanartClient(
            api_key,
            client_key,
            transport=httpx.MockTransport(handler),
            base_url="http://fakes:8000/v3",
        )

    return factory


def ok_handler(request):
    return httpx.Response(200, json=MOVIE_BODY)


def unauthorized_handler(request):
    return httpx.Response(401, json={"error": "bad key"})


def test_fanart_test_endpoint_ok_for_accepted_key(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "FanartClient", fake_fanart(ok_handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_fanart_test_endpoint_unauthorized_on_401(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "FanartClient", fake_fanart(unauthorized_handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "unauthorized"
    assert response.json()["detail"]
    assert SECRET not in response.text


def test_fanart_test_endpoint_uses_the_stored_key_when_no_body_key(client, monkeypatch):
    seen = []

    def handler(request):
        seen.append(request.url.params.get("api_key"))
        return httpx.Response(200, json=MOVIE_BODY)

    monkeypatch.setattr(settings_routes, "FanartClient", fake_fanart(handler))
    login_as(client)
    client.put(f"{SETTINGS_URL}/fanart.api_key", json={"value": SECRET})

    response = client.post(TEST_URL)

    assert response.json() == {"ok": True}
    assert seen == [SECRET]


def test_fanart_test_endpoint_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "FanartClient", fake_fanart(ok_handler))
    login_as(client)

    response = client.post(TEST_URL)

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "not_configured"


def test_fanart_test_endpoint_non_admin_gets_403(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "FanartClient", fake_fanart(ok_handler))
    login_as(client, role=Role.MANAGER, name="Manager")

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 403


# --- http -> https scheme upgrade for fanart image URLs ---
#
# The fanart.tv API sometimes returns image URLs with an http scheme. The
# image proxy only accepts https, so parsing must upgrade the scheme for the
# fanart hosts the proxy allows, and leave everything else untouched.


def test_movie_artwork_upgrades_http_fanart_urls_to_https():
    body = {
        "movieposter": [
            img("http://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg", "en", 3),
        ],
        "moviebackground": [
            img("http://fanart.tv/fanart/movies/603/moviebackground/y.jpg", "en", 1),
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as fa_client:
        artwork = fa_client.movie_artwork(603)

    poster = artwork.posters[0]
    assert poster.url == "https://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg"
    assert poster.thumb_url == poster.url
    assert artwork.backgrounds[0].url == (
        "https://fanart.tv/fanart/movies/603/moviebackground/y.jpg"
    )


def test_movie_artwork_leaves_http_urls_on_other_hosts_unchanged():
    body = {
        "movieposter": [
            img("http://example.com/fanart/movies/603/movieposter/x.jpg", "en", 3),
            img("http://image.tmdb.org/t/p/w342/poster.jpg", "en", 2),
            img("http://assets.fanart.tv.evil.com/x.jpg", "en", 1),
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as fa_client:
        posters = fa_client.movie_artwork(603).posters

    assert [p.url for p in posters] == [
        "http://example.com/fanart/movies/603/movieposter/x.jpg",
        "http://image.tmdb.org/t/p/w342/poster.jpg",
        "http://assets.fanart.tv.evil.com/x.jpg",
    ]


def test_movie_artwork_leaves_https_urls_unchanged():
    body = {
        "movieposter": [
            img("https://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg", "en", 3),
        ],
    }

    def handler(request):
        return httpx.Response(200, json=body)

    with fanart_client(handler) as fa_client:
        poster = fa_client.movie_artwork(603).posters[0]

    assert poster.url == "https://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg"
    assert poster.thumb_url == poster.url
