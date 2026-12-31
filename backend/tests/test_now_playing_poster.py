"""Issue #143: Now playing shows the same poster as Continue watching."""

import httpx
import pytest

from all_togetharr.media_server.jellyfin import JellyfinClient
from all_togetharr.media_server.servers import build_client
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
    get_silo_sessions_factory,
)
from all_togetharr.media_server.silo_ids import poster_item_id, to_dashed
from all_togetharr.media_server.silo_native import SiloNativeClient, silo_user_id
from all_togetharr.platform.auth.models import Role
from tests.test_ms_b18 import JF_URL, add_server, add_user, login

PERSON = silo_user_id("7", "p1")
SERIES = "02c10306fea11b000000000000000000"  # series-tvdb-446718
EPISODE = "02c30306fea11b030300000000000000"  # episode-tvdb-446718-3-3
MOVIE = "02c00106bbf829000000000000000000"  # movie-tmdb-687163
LOCAL_EPISODE = "02c4" + "ab" * 14
LOCAL_SERIES = "02c4" + "cd" * 14
LOCAL_CONTENT = "local-" + "ab" * 14
MISSING = object()


def poster(item_id):
    return f"/api/v1/watching/posters/{item_id}"


def episode(item_id, series_id):
    return {"Id": item_id, "Type": "Episode", "Name": "Tigers", "SeriesId": series_id}


def silo_row(media_item_id, media_type):
    row = {
        "session_id": "s1",
        "user_id": "7",
        "profile_id": "p1",
        "username": "mike",
        "media_type": media_type,
        "media_title": "Tigers",
    }
    if media_item_id is not MISSING:
        row["media_item_id"] = media_item_id
    return row


def watching(client, *, kind, live, resume, role=Role.REQUESTER):
    """Return the /watching body and the paths the media server was asked for."""
    paths = []

    def handler(request):
        path = request.url.path
        paths.append(path)
        if path == "/api/v2/admin/sessions":
            return httpx.Response(200, json={"items": [live], "page": {"has_more": False}})
        if path == "/Sessions":
            return httpx.Response(200, json=[live])
        if path.endswith("/Items/Resume"):
            return httpx.Response(200, json={"Items": resume})
        if path == "/Shows/NextUp":
            return httpx.Response(200, json={"Items": []})
        if path.endswith("/Images/Primary"):
            return httpx.Response(200, content=b"jpg", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    overrides = client.app.dependency_overrides
    overrides[get_silo_sessions_factory] = lambda: (
        lambda url, key: SiloNativeClient(url, key, transport=transport)
    )
    overrides[get_silo_client_factory] = lambda: (
        lambda config, key: build_client(config, key, transport=transport)
    )
    overrides[get_jellyfin_factory] = lambda: (
        lambda url, key: JellyfinClient(url, key, transport=transport)
    )
    if kind == "silo":
        add_server(client)
        add_user(client, "mike", role=role, silo_user_id=PERSON, silo_token="token")
    else:
        add_server(client, kind="jellyfin", base_url=JF_URL, native_url=None)
        add_user(client, "mike", role=role, jellyfin_user_id=PERSON)
    login(client, "mike")
    response = client.get("/api/v1/watching")
    assert response.status_code == 200
    return response.json(), paths


@pytest.mark.parametrize(
    ("content", "media_type", "item", "want"),
    [
        (
            "episode-tvdb-446718-3-3",
            "episode",
            episode(to_dashed(EPISODE), to_dashed(SERIES)),
            SERIES,
        ),
        ("movie-tmdb-687163", "movie", {"Id": to_dashed(MOVIE), "Type": "Movie"}, MOVIE),
        (
            LOCAL_CONTENT,
            "episode",
            episode(to_dashed(LOCAL_EPISODE), to_dashed(LOCAL_SERIES)),
            LOCAL_SERIES,
        ),
    ],
    ids=["episode", "movie", "unmatched-episode"],
)
def test_silo_live_and_resume_share_a_poster_that_loads(client, content, media_type, item, want):
    body, paths = watching(client, kind="silo", live=silo_row(content, media_type), resume=[item])

    assert body["resume"][0]["poster_url"] == poster(want)
    assert body["live"][0]["poster_url"] == poster(want)
    assert content not in str(body["live"])
    assert client.get(body["live"][0]["poster_url"]).content == b"jpg"
    assert paths[-1] == f"/Items/{to_dashed(want)}/Images/Primary"


@pytest.mark.parametrize(
    ("item", "want"),
    [(episode(EPISODE, SERIES), SERIES), ({"Id": MOVIE, "Type": "Movie"}, MOVIE)],
    ids=["episode", "movie"],
)
def test_jellyfin_live_and_resume_share_a_poster(client, item, want):
    live = {"Id": "s1", "UserId": PERSON, "UserName": "mike", "NowPlayingItem": item}
    body, _ = watching(client, kind="jellyfin", live=live, resume=[item])

    assert body["live"][0]["poster_url"] == body["resume"][0]["poster_url"] == poster(want)


def test_silo_episode_shows_the_series_poster_when_it_is_not_in_continue_watching(client):
    body, _ = watching(
        client, kind="silo", live=silo_row("episode-tvdb-446718-3-3", "episode"), resume=[]
    )

    assert body["live"][0]["poster_url"] == poster(SERIES)


@pytest.mark.parametrize("content", [MISSING, None, "junk", "9" * 5000])
def test_silo_row_without_a_usable_id_still_lists_with_no_poster(client, content):
    body, _ = watching(client, kind="silo", live=silo_row(content, "episode"), resume=[])

    assert [item["poster_url"] for item in body["live"]] == [None]


@pytest.mark.parametrize(
    ("content", "want"),
    [
        ("episode-tvdb-446718-3-3", SERIES),
        ("series-tvdb-446718", SERIES),
        ("movie-tmdb-687163", MOVIE),
        ("movie-imdb-tt0113277", "02c00207fdf406000000000000000000"),
        (LOCAL_CONTENT, LOCAL_EPISODE),
        ("episode-tvdb-446718", None),
        ("episode-other-446718-3-3", None),
        ("123456789", None),
        ("", None),
        (None, None),
        (5, None),
        ("episode-tvdb-" + "9" * 5000 + "-1-1", None),
        ("movie-tmdb-" + "9" * 5000, None),
    ],
)
def test_poster_item_id(content, want):
    assert poster_item_id(content) == want
