"""Task 59: Torznab TV search (client level). Every request goes to a fake transport."""

from datetime import date
from pathlib import Path

import httpx

from all_togetharr.indexers.torznab import (
    Caps,
    TorznabClient,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

FIXTURES = Path(__file__).parent / "fixtures" / "torznab"
API_KEY = "test-api-key-do-not-leak"
BASE_URL = "https://example.com/api"
PASSWORD = "correct horse battery"
URL = "/api/v1/indexers"


def fixture(name):
    return (FIXTURES / name).read_bytes()


class FakeTorznab:
    """Records each request and returns a fixture."""

    def __init__(self, response_content):
        self.requests = []
        self._content = response_content

    def __call__(self, request):
        self.requests.append(request)
        return httpx.Response(200, content=self._content)


def client_for(handler, **kwargs):
    return TorznabClient(BASE_URL, API_KEY, transport=httpx.MockTransport(handler), **kwargs)


# ---------------------------------------------------------------------------
# Caps parsing
# ---------------------------------------------------------------------------

def test_caps_prowlarr_parses_tv_search_params_and_subcat_categories():
    fake = FakeTorznab(fixture("prowlarr_caps.xml"))
    with client_for(fake) as client:
        caps = client.caps()

    assert caps.tv_search_params == frozenset(["q", "season", "ep", "imdbid"])
    assert caps.movie_search_params == frozenset(["q", "imdbid"])
    assert 5000 in caps.categories
    assert 5040 in caps.categories
    assert 100201 in caps.categories
    assert len(caps.categories) == len(set(caps.categories))


def test_caps_old_format_still_parses_with_empty_tv_search_params():
    fake = FakeTorznab(fixture("caps.xml"))
    with client_for(fake) as client:
        caps = client.caps()

    assert caps.tv_search_params == frozenset()
    assert caps.movie_search_params == frozenset(["q", "imdbid", "tmdbid"])
    assert caps.categories == [2000, 2010, 2020, 5000]


# ---------------------------------------------------------------------------
# search_tv request params
# ---------------------------------------------------------------------------

def test_search_tv_imdb_season_ep_sends_tvsearch_with_imdbid():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(caps, query="Example Harbor", imdb_id="tt1234567", season=1, episode=1)

    params = fake.requests[0].url.params
    assert params["t"] == "tvsearch"
    assert params["imdbid"] == "1234567"
    assert params["season"] == "1"
    assert params["ep"] == "1"


def test_search_tv_imdb_season_only_sends_no_ep():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(caps, query="Example Harbor", imdb_id="tt1234567", season=1)

    params = fake.requests[0].url.params
    assert params["t"] == "tvsearch"
    assert params["imdbid"] == "1234567"
    assert params["season"] == "1"
    assert "ep" not in params


def test_search_tv_prefers_tvdbid_when_supported():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid", "tvdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(
            caps, query="Example Harbor", imdb_id="tt1234567", tvdb_id=123456, season=1, episode=1
        )

    params = fake.requests[0].url.params
    assert params["t"] == "tvsearch"
    assert params["tvdbid"] == "123456"
    assert "imdbid" not in params


def test_search_tv_no_ids_sends_q_name():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_q_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(caps, query="Example Harbor", season=1, episode=1)

    params = fake.requests[0].url.params
    assert params["t"] == "tvsearch"
    assert params["q"] == "Example Harbor"
    assert params["season"] == "1"
    assert params["ep"] == "1"


def test_search_tv_daily_air_date_uses_season_year_and_ep_month_day():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(
            caps, query="Example Harbor", imdb_id="tt1234567", air_date=date(2024, 1, 5)
        )

    params = fake.requests[0].url.params
    assert params["t"] == "tvsearch"
    assert params["season"] == "2024"
    assert params["ep"] == "01/05"


def test_search_tv_without_tv_search_falls_back_to_text_search():
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(),
    )

    for season, episode, air_date, expected in (
        (1, 2, None, "Name S01E02"),
        (1, None, None, "Name S01"),
        (None, None, date(2024, 1, 5), "Name 2024 01 05"),
    ):
        fake = FakeTorznab(fixture("prowlarr_tvsearch_q_s01e01.xml"))
        with client_for(fake) as client:
            client.search_tv(
                caps, query="Name", season=season, episode=episode, air_date=air_date
            )

        params = fake.requests[0].url.params
        assert params["t"] == "search"
        assert params["q"] == expected


def test_search_tv_without_ep_param_falls_back_to_text_search():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_q_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(caps, query="Name", imdb_id="tt1234567", season=1, episode=2)

    params = fake.requests[0].url.params
    assert params["t"] == "search"
    assert params["q"] == "Name S01E02"


def test_search_tv_categories_sent_as_comma_list():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        client.search_tv(
            caps, query="Example Harbor", imdb_id="tt1234567", season=1, episode=1,
            categories=[5000, 5040],
        )

    params = fake.requests[0].url.params
    assert params["cat"] == "5000,5040"


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def test_search_tv_parses_imdb_s01e01_releases():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_imdb_s01e01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        releases = client.search_tv(
            caps, query="Example Harbor", imdb_id="tt1234567", season=1, episode=1
        )

    assert len(releases) == 6
    first = releases[0]
    assert first.title == "Example Harbor S01E01 1080p WEB-DL-GRP1"
    assert first.size_bytes == 2000000000
    assert first.seeders == 10
    assert first.download_url is not None
    assert "download" in first.download_url


def test_search_tv_parses_empty_response_as_no_releases():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_empty.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid", "tvdbid"]),
    )

    with client_for(fake) as client:
        releases = client.search_tv(caps, query="Example Harbor", tvdb_id=123456, season=1)

    assert releases == []


def test_search_tv_parses_q_s01_releases():
    fake = FakeTorznab(fixture("prowlarr_tvsearch_q_s01.xml"))
    caps = Caps(
        movie_search_params=frozenset(["q", "imdbid"]),
        categories=[5000],
        tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
    )

    with client_for(fake) as client:
        releases = client.search_tv(caps, query="Example Harbor", season=1)

    assert len(releases) == 6


# ---------------------------------------------------------------------------
# Indexer test route
# ---------------------------------------------------------------------------

def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def create_indexer(api, name="TestIndexer", **extra):
    body = {
        "name": name,
        "base_url": "https://example.com/api",
        "api_key": API_KEY,
        "categories": [5000],
        "priority": extra.pop("priority", 25),
        "enabled": extra.pop("enabled", True),
    }
    body.update(extra)
    return api.post(URL, json=body)


def test_route_response_includes_tv_search_params(client):
    login_as(client, Role.ADMIN)
    resp = create_indexer(client, name="TvCapsTester")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            return Caps(
                movie_search_params=frozenset(["q", "imdbid"]),
                categories=[5000, 5040],
                tv_search_params=frozenset(["q", "season", "ep", "imdbid"]),
            )

    routes_mod.TorznabClient = MockClient  # type: ignore

    response = client.post(f"{URL}/{idx_id}/test")

    routes_mod.TorznabClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["movie_search_params"] == ["imdbid", "q"]
    assert body["tv_search_params"] == ["ep", "imdbid", "q", "season"]
    assert body["categories"] == [5000, 5040]
