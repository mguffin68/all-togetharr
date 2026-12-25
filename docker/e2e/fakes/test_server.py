"""Tests for the fake TMDB + Torznab server.

Run with:
  cd docker/e2e/fakes && python -m pytest -q
(use ../../../backend/.venv/bin/python if pytest is not installed globally)
"""

import hashlib
import json
import sys
import threading
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest

FAKES_DIR = Path(__file__).resolve().parent
REPO_ROOT = FAKES_DIR.parents[2]
sys.path.insert(0, str(FAKES_DIR))

import server as fakes  # noqa: E402

BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

try:
    from all_togetharr.catalog.models import TitleType
    from all_togetharr.indexers import torznab as app_torznab
    from all_togetharr.metadata import tmdb as app_tmdb

    APP_AVAILABLE = True
except ImportError:
    APP_AVAILABLE = False

TORZNAB_NS = "http://torznab.com/schemas/2005/feed"


def http_get(url: str) -> tuple[int, bytes, dict]:
    try:
        with urllib.request.urlopen(url) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def bdecode(data: bytes):
    """Tiny bdecode: ints, byte strings, lists, dicts."""

    def decode_at(pos: int) -> tuple[object, int]:
        tag = data[pos : pos + 1]
        if tag == b"i":
            end = data.index(b"e", pos)
            return int(data[pos + 1 : end]), end + 1
        if tag == b"d":
            pos += 1
            result: dict = {}
            while data[pos : pos + 1] != b"e":
                key, pos = decode_at(pos)
                value, pos = decode_at(pos)
                result[key] = value
            return result, pos + 1
        if tag == b"l":
            pos += 1
            result_list: list = []
            while data[pos : pos + 1] != b"e":
                value, pos = decode_at(pos)
                result_list.append(value)
            return result_list, pos + 1
        colon = data.index(b":", pos)
        length = int(data[pos:colon])
        start = colon + 1
        return data[start : start + length], start + length

    value, pos = decode_at(0)
    assert pos == len(data), "trailing bytes after bencoded value"
    return value


class FakeHandle:
    def __init__(self, base_url: str, seed_dir: Path, server) -> None:
        self.base_url = base_url
        self.seed_dir = seed_dir
        self.server = server


@pytest.fixture()
def fakes_server(tmp_path) -> FakeHandle:
    server = fakes.make_server(0, str(tmp_path / "seed"), "http://127.0.0.1:0")
    port = server.server_address[1]
    server.public_url = f"http://127.0.0.1:{port}"
    server.torrent_bytes = fakes.build_torrent(
        server.seed_path, f"{server.public_url}/announce"
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    handle = FakeHandle(
        base_url=f"http://127.0.0.1:{port}",
        seed_dir=tmp_path / "seed",
        server=server,
    )
    yield handle
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def test_seed_file(fakes_server: FakeHandle) -> None:
    seed_path = fakes_server.seed_dir / fakes.SEED_NAME
    assert seed_path.exists()
    assert seed_path.stat().st_size == 1048576


def test_tmdb_search(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/3/search/movie?query=anything&api_key=k&language=en-US"
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["total_results"] == 1
    result = data["results"][0]
    assert result["id"] == 900001
    assert result["title"] == "E2E Movie"
    assert result["release_date"] == "2020-05-01"
    assert result["poster_path"] is None


def test_tmdb_details(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/3/movie/900001"
        "?api_key=k&language=en-US&append_to_response=external_ids"
    )
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 900001
    assert data["title"] == "E2E Movie"
    assert data["runtime"] == 100
    assert data["external_ids"]["imdb_id"] == "tt9000001"


def test_tmdb_unknown_id_is_404(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/3/movie/424242?api_key=k"
    status, body, _ = http_get(url)
    assert status == 404
    data = json.loads(body)
    assert data["success"] is False
    assert data["status_code"] == 34


def test_caps_declares_movie_search(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=caps&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    movie_search = root.find(".//movie-search")
    assert movie_search is not None
    assert movie_search.get("available") == "yes"
    assert "imdbid" in movie_search.get("supportedParams", "")


@pytest.mark.parametrize("t", ["movie", "search"])
def test_search_rss(fakes_server: FakeHandle, t: str) -> None:
    params = "q=E2E" if t == "search" else "imdbid=9000001"
    url = f"{fakes_server.base_url}/api?t={t}&{params}&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    item = items[0]
    assert item.findtext("title") == fakes.RELEASE_NAME
    assert item.findtext("size") == str(fakes.ADVERTISED_SIZE)
    attrs = {
        el.get("name"): el.get("value")
        for el in item.findall(f"{{{TORZNAB_NS}}}attr")
    }
    assert attrs["seeders"] == "50"
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.get("url", "").endswith("/torrents/e2e.torrent")
    assert enclosure.get("type") == "application/x-bittorrent"


def test_torrent_bytes(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/torrents/e2e.torrent"
    status, body, headers = http_get(url)
    assert status == 200
    assert headers.get("Content-Type") == "application/x-bittorrent"
    torrent = bdecode(body)
    assert torrent[b"announce"] == f"{fakes_server.base_url}/announce".encode()
    info = torrent[b"info"]
    assert info[b"name"] == fakes.SEED_NAME.encode()
    assert info[b"length"] == 1048576
    assert info[b"piece length"] == 262144
    assert info[b"private"] == 1
    seed_bytes = (fakes_server.seed_dir / fakes.SEED_NAME).read_bytes()
    expected = b""
    for offset in range(0, len(seed_bytes), 262144):
        expected += hashlib.sha1(
            seed_bytes[offset : offset + 262144]
        ).digest()
    assert info[b"pieces"] == expected


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_responses_pass_through_real_app_parsers(fakes_server: FakeHandle) -> None:
    tmdb = app_tmdb.TmdbClient("fake-key", base_url=f"{fakes_server.base_url}/3")
    results = tmdb.search("anything", TitleType.MOVIE)
    assert len(results) == 1
    assert results[0].tmdb_id == 900001
    assert results[0].name == "E2E Movie"
    assert results[0].year == 2020
    details = tmdb.details(900001, TitleType.MOVIE)
    assert details.runtime_minutes == 100
    assert details.imdb_id == "tt9000001"
    with pytest.raises(app_tmdb.TmdbError) as exc:
        tmdb.details(424242, TitleType.MOVIE)
    assert exc.value.kind is app_tmdb.TmdbErrorKind.NOT_FOUND
    tmdb.close()

    torznab = app_torznab.TorznabClient(f"{fakes_server.base_url}/api", "fake-key")
    caps = torznab.caps()
    assert "imdbid" in caps.movie_search_params
    releases = torznab.search_movie(caps, query="E2E")
    assert len(releases) == 1
    release = releases[0]
    assert release.title == fakes.RELEASE_NAME
    assert release.size_bytes == fakes.ADVERTISED_SIZE
    assert release.seeders == 50
    assert release.peers == 50
    assert release.download_url is not None
    assert release.download_url.endswith("/torrents/e2e.torrent")
    assert release.published_at is not None
    torznab.close()


def test_rss_returns_item_with_search_disabled(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/control/search?enabled=0"
        f"&apikey=k"
    )
    # Disable search via the control endpoint
    status, body, _ = http_get(url)
    assert status == 200

    # RSS (t=search with no q/imdbid/tmdbid) still returns the release
    url = f"{fakes_server.base_url}/api?t=search&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    assert items[0].findtext("title") == fakes.RELEASE_NAME


def test_search_returns_nothing_when_disabled(fakes_server: FakeHandle) -> None:
    # Disable search
    url = f"{fakes_server.base_url}/control/search?enabled=0"
    status, body, _ = http_get(url)
    assert status == 200

    # t=movie returns no items
    url = f"{fakes_server.base_url}/api?t=movie&imdbid=9000001&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 0

    # t=search?q= returns no items
    url = f"{fakes_server.base_url}/api?t=search&q=E2E&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 0


def test_search_restored_after_re_enabling(fakes_server: FakeHandle) -> None:
    # Disable search
    url = f"{fakes_server.base_url}/control/search?enabled=0"
    http_get(url)

    # Re-enable search
    url = f"{fakes_server.base_url}/control/search?enabled=1"
    status, body, _ = http_get(url)
    assert status == 200

    # t=movie now returns one item
    url = f"{fakes_server.base_url}/api?t=movie&imdbid=9000001&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    assert items[0].findtext("title") == fakes.RELEASE_NAME

    # t=search?q= also returns one item
    url = f"{fakes_server.base_url}/api?t=search&q=E2E&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1


def test_control_search_returns_200(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/control/search?enabled=0"
    status, body, _ = http_get(url)
    assert status == 200
    assert body == b"ok"

    url = f"{fakes_server.base_url}/control/search?enabled=1"
    status, body, _ = http_get(url)
    assert status == 200
    assert body == b"ok"


def test_tmdb_release_dates(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/3/movie/900001/release_dates"
        "?api_key=k&language=en-US"
    )
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 900001
    results = data["results"]
    assert len(results) == 1
    assert results[0]["iso_3166_1"] == "US"
    dates = results[0]["release_dates"]
    assert len(dates) == 2
    assert dates[0]["type"] == 3
    assert dates[0]["release_date"] == "2020-05-01T00:00:00.000Z"
    assert dates[1]["type"] == 4
    assert dates[1]["release_date"] == "2020-06-01T00:00:00.000Z"


def test_tmdb_details_includes_release_dates(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/3/movie/900001"
        "?api_key=k&language=en-US&append_to_response=external_ids,release_dates"
    )
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 900001
    rd = data.get("release_dates")
    assert rd is not None
    assert "results" in rd


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_release_dates_pass_through_real_app_parser(fakes_server: FakeHandle) -> None:
    tmdb = app_tmdb.TmdbClient("fake-key", base_url=f"{fakes_server.base_url}/3")
    rd = tmdb.release_dates(900001)
    assert rd.in_cinemas == date(2020, 5, 1)
    assert rd.digital == date(2020, 6, 1)
    assert rd.physical is None

    details = tmdb.details(900001, TitleType.MOVIE)
    assert details.release_dates is not None
    assert details.release_dates.in_cinemas == date(2020, 5, 1)
    assert details.release_dates.digital == date(2020, 6, 1)
    assert details.release_dates.physical is None
    tmdb.close()


def test_tmdb_release_dates_unknown_id_is_404(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/3/movie/424242/release_dates?api_key=k"
    status, body, _ = http_get(url)
    assert status == 404
    data = json.loads(body)
    assert data["success"] is False


def test_caps_declares_tv_search(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=caps&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    tv_search = root.find(".//tv-search")
    assert tv_search is not None
    assert tv_search.get("available") == "yes"
    supported = tv_search.get("supportedParams", "")
    assert "q" in supported
    assert "season" in supported
    assert "ep" in supported
    assert "tvdbid" in supported


def test_tmdb_search_tv(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/3/search/tv?query=anything&api_key=k&language=en-US"
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["total_results"] == 1
    result = data["results"][0]
    assert result["id"] == 900002
    assert result["name"] == "E2E Show"
    assert result["first_air_date"] == "2020-03-01"
    assert result["poster_path"] is None


def test_tmdb_tv_details(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/3/tv/900002"
        "?api_key=k&language=en-US&append_to_response=external_ids"
    )
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 900002
    assert data["name"] == "E2E Show"
    assert data["first_air_date"] == "2020-03-01"
    assert data["status"] == "Ended"
    assert data["runtime"] == [45]
    assert data["number_of_seasons"] == 1
    assert data["number_of_episodes"] == 2
    seasons = data["seasons"]
    assert len(seasons) == 1
    assert seasons[0]["season_number"] == 1
    assert seasons[0]["episode_count"] == 2
    assert seasons[0]["id"] == 9000021
    ext = data["external_ids"]
    assert ext["imdb_id"] == "tt9000002"
    assert ext["tvdb_id"] == 900002
    assert "imdb_id" not in data


def test_tmdb_tv_season_1(fakes_server: FakeHandle) -> None:
    url = (
        f"{fakes_server.base_url}/3/tv/900002/season/1"
        "?api_key=k&language=en-US"
    )
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["season_number"] == 1
    assert data["name"] == "Season 1"
    assert data["id"] == 9000021
    eps = data["episodes"]
    assert len(eps) == 2
    assert eps[0]["episode_number"] == 1
    assert eps[0]["name"] == "Pilot"
    assert eps[0]["air_date"] == "2020-03-01"
    assert eps[0]["runtime"] == 45
    assert eps[0]["id"] == 9000211
    assert eps[1]["episode_number"] == 2
    assert eps[1]["name"] == "Second"
    assert eps[1]["air_date"] == "2020-03-08"
    assert eps[1]["runtime"] == 45
    assert eps[1]["id"] == 9000212


def test_tmdb_tv_unknown_id_is_404(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/3/tv/1?api_key=k"
    status, body, _ = http_get(url)
    assert status == 404
    data = json.loads(body)
    assert data["success"] is False


def test_tvsearch_returns_episode_item(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=tvsearch&q=E2E.Show&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    item = items[0]
    assert item.findtext("title") == fakes.EPISODE_RELEASE_NAME
    assert item.findtext("size") == str(fakes.EPISODE_ADVERTISED_SIZE)
    attrs = {
        el.get("name"): el.get("value")
        for el in item.findall(f"{{{TORZNAB_NS}}}attr")
    }
    assert attrs["seeders"] == "50"
    assert attrs["peers"] == "50"
    assert attrs["tvdbid"] == "900002"
    assert attrs["imdbid"] == "9000002"
    assert "tmdbid" not in attrs
    assert attrs["category"] == "5040"
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.get("url", "").endswith("/torrents/e2e-show.torrent")
    assert enclosure.get("type") == "application/x-bittorrent"


def test_tvsearch_ep2_returns_nothing(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=tvsearch&q=E2E.Show&season=1&ep=2&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 0


def test_tvsearch_disabled_returns_nothing(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/control/search?enabled=0"
    http_get(url)
    url = f"{fakes_server.base_url}/api?t=tvsearch&q=E2E.Show&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 0


def test_rss_still_returns_only_movie(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=search&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    assert items[0].findtext("title") == fakes.RELEASE_NAME


def test_movie_item_category_attr(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=search&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    attrs = root.findall(
        './/channel//item//{http://torznab.com/schemas/2005/feed}attr[@name="category"]',
    )
    assert len(attrs) == 1
    assert attrs[0].get("value") == "2010"


def test_episode_item_category_attr(fakes_server: FakeHandle) -> None:
    url = f"{fakes_server.base_url}/api?t=tvsearch&q=E2E.Show&apikey=k"
    status, body, _ = http_get(url)
    assert status == 200
    root = ET.fromstring(body)
    items = root.findall(".//channel//item")
    assert len(items) == 1
    attrs = root.findall(
        './/channel//item//{http://torznab.com/schemas/2005/feed}attr[@name="category"]',
    )
    assert len(attrs) == 1
    assert attrs[0].get("value") == "5040"


def test_episode_torrent_different_info_hash(fakes_server: FakeHandle) -> None:
    movie_url = f"{fakes_server.base_url}/torrents/e2e.torrent"
    episode_url = f"{fakes_server.base_url}/torrents/e2e-show.torrent"
    _, movie_body, _ = http_get(movie_url)
    _, episode_body, _ = http_get(episode_url)
    movie_torrent = bdecode(movie_body)
    episode_torrent = bdecode(episode_body)
    movie_info_hash = hashlib.sha1(fakes.bencode(movie_torrent[b"info"])).hexdigest()
    episode_info_hash = hashlib.sha1(fakes.bencode(episode_torrent[b"info"])).hexdigest()
    assert movie_info_hash != episode_info_hash
    movie_info = movie_torrent[b"info"]
    episode_info = episode_torrent[b"info"]
    assert movie_info[b"name"] == fakes.SEED_NAME.encode()
    assert episode_info[b"name"] == fakes.EPISODE_SEED_NAME.encode()
    assert movie_info[b"length"] == 1048576
    assert episode_info[b"length"] == 1048576


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_tmdb_series_pass_through_real_app_parser(fakes_server: FakeHandle) -> None:
    tmdb = app_tmdb.TmdbClient("fake-key", base_url=f"{fakes_server.base_url}/3")
    details = tmdb.details(900002, TitleType.SERIES)
    assert details.name == "E2E Show"
    assert details.year == 2020
    assert details.imdb_id == "tt9000002"
    assert details.tvdb_id == 900002
    seasons = details.seasons
    assert len(seasons) == 1
    assert seasons[0].season_number == 1
    eps = seasons[0].episodes
    assert len(eps) == 2
    assert eps[0].episode_number == 1
    assert eps[0].name == "Pilot"
    assert eps[1].episode_number == 2
    assert eps[1].name == "Second"
    tmdb.close()


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_tvsearch_pass_through_real_app_parser(fakes_server: FakeHandle) -> None:
    torznab = app_torznab.TorznabClient(f"{fakes_server.base_url}/api", "fake-key")
    caps = torznab.caps()
    assert "tvdbid" in caps.tv_search_params
    releases = torznab.search_tv(caps, query="E2E.Show")
    assert len(releases) == 1
    release = releases[0]
    assert release.title == fakes.EPISODE_RELEASE_NAME
    assert release.size_bytes == fakes.EPISODE_ADVERTISED_SIZE
    assert release.seeders == 50
    assert release.peers == 50
    assert release.download_url is not None
    assert release.download_url.endswith("/torrents/e2e-show.torrent")
    assert release.published_at is not None
    torznab.close()


# ── Discover / trending endpoints ──────────────────────────────────

@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_discover_endpoints(fakes_server: FakeHandle) -> None:
    # Raw endpoint tests
    paths = [
        "/3/trending/all/week",
        "/3/movie/popular",
        "/3/movie/upcoming",
        "/3/discover/movie",
        "/3/tv/popular",
        "/3/tv/on_the_air",
        "/3/discover/tv",
    ]
    for p in paths:
        url = f"{fakes_server.base_url}{p}?api_key=k"
        status, body, _ = http_get(url)
        assert status == 200, f"{p} returned {status}"
        data = json.loads(body)
        assert data["page"] == 1
        assert data["total_pages"] == 1
        assert len(data["results"]) >= 1

    # trending has both movie and tv
    url = f"{fakes_server.base_url}/3/trending/all/week?api_key=k"
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["total_results"] == 2
    types = {r["media_type"] for r in data["results"]}
    assert types == {"movie", "tv"}
    by_type = {r["media_type"]: r["id"] for r in data["results"]}
    assert by_type["movie"] == 900001
    assert by_type["tv"] == 900002

    # /3/movie/upcoming has dates
    url = f"{fakes_server.base_url}/3/movie/upcoming?api_key=k"
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["dates"]["minimum"] == "2020-05-01"
    assert data["dates"]["maximum"] == "2020-06-01"

    # genre lists
    for p, expected in [
        ("/3/genre/movie/list", {"id": 35, "name": "Comedy"}),
        ("/3/genre/tv/list", {"id": 18, "name": "Drama"}),
    ]:
        url = f"{fakes_server.base_url}{p}?api_key=k"
        status, body, _ = http_get(url)
        assert status == 200
        data = json.loads(body)
        assert data["genres"][0] == expected

    # App parser tests
    tmdb = app_tmdb.TmdbClient("fake-key", base_url=f"{fakes_server.base_url}/3")

    trending = tmdb.trending()
    assert len(trending.items) == 2
    ids = {(i.type, i.tmdb_id) for i in trending.items}
    assert (TitleType.MOVIE, 900001) in ids
    assert (TitleType.SERIES, 900002) in ids

    popular_movie = tmdb.popular(TitleType.MOVIE)
    assert len(popular_movie.items) == 1
    assert popular_movie.items[0].tmdb_id == 900001

    upcoming = tmdb.upcoming_movies()
    assert len(upcoming.items) == 1
    assert upcoming.items[0].tmdb_id == 900001

    discover_movie = tmdb.discover_by_genre(TitleType.MOVIE, 35)
    assert len(discover_movie.items) == 1
    assert discover_movie.items[0].tmdb_id == 900001

    popular_tv = tmdb.popular(TitleType.SERIES)
    assert len(popular_tv.items) == 1
    assert popular_tv.items[0].tmdb_id == 900002

    on_the_air = tmdb.on_the_air()
    assert len(on_the_air.items) == 1
    assert on_the_air.items[0].tmdb_id == 900002

    discover_tv = tmdb.discover_by_genre(TitleType.SERIES, 18)
    assert len(discover_tv.items) == 1
    assert discover_tv.items[0].tmdb_id == 900002

    movie_genres = tmdb.genres(TitleType.MOVIE)
    assert movie_genres == [app_tmdb.Genre(35, "Comedy")]

    tv_genres = tmdb.genres(TitleType.SERIES)
    assert tv_genres == [app_tmdb.Genre(18, "Drama")]

    tmdb.close()

    # /3/movie/424242 still 404
    url = f"{fakes_server.base_url}/3/movie/424242?api_key=k"
    status, body, _ = http_get(url)
    assert status == 404

    # /3/movie/900001 still returns details
    url = f"{fakes_server.base_url}/3/movie/900001?api_key=k"
    status, body, _ = http_get(url)
    assert status == 200
    data = json.loads(body)
    assert data["id"] == 900001
    assert data["title"] == "E2E Movie"


# --- catcher (/catch/*) -----------------------------------------------------


def http_post(url: str, data: bytes, headers: dict | None = None) -> tuple[int, bytes, dict]:
    request = urllib.request.Request(url, data=data, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(request) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def test_catch_webhook_json(fakes_server: FakeHandle) -> None:
    payload = json.dumps({"event": "grabbed", "title": "E2E Movie", "message": "hi"})
    status, body, headers = http_post(
        f"{fakes_server.base_url}/catch/webhook",
        payload.encode("utf-8"),
        {"Content-Type": "application/json"},
    )
    assert status == 200
    assert json.loads(body) == {"ok": True}
    assert headers["Content-Type"] == "application/json"

    status, body, _ = http_get(f"{fakes_server.base_url}/caught?prefix=/catch/webhook")
    assert status == 200
    items = json.loads(body)["items"]
    assert len(items) == 1
    entry = items[0]
    assert entry["path"] == "/catch/webhook"
    assert entry["content_type"] == "application/json"
    assert json.loads(entry["body"]) == {
        "event": "grabbed",
        "title": "E2E Movie",
        "message": "hi",
    }


def test_catch_ntfy_title_header(fakes_server: FakeHandle) -> None:
    title = "Ready to watch: E2E Movie (2020)"
    status, _, _ = http_post(
        f"{fakes_server.base_url}/catch/ntfy/kid-topic",
        b"Ready to watch: E2E Movie (2020)",
        {"Content-Type": "text/plain", "Title": title},
    )
    assert status == 200

    _, body, _ = http_get(f"{fakes_server.base_url}/caught")
    items = json.loads(body)["items"]
    assert len(items) == 1
    assert items[0]["path"] == "/catch/ntfy/kid-topic"
    assert items[0]["title"] == title
    assert items[0]["body"] == "Ready to watch: E2E Movie (2020)"


def test_caught_prefix_filter(fakes_server: FakeHandle) -> None:
    http_post(f"{fakes_server.base_url}/catch/webhook", b'{"n": 1}',
              {"Content-Type": "application/json"})
    http_post(f"{fakes_server.base_url}/catch/ntfy/kid-topic", b"one",
              {"Content-Type": "text/plain"})
    http_post(f"{fakes_server.base_url}/catch/webhook", b'{"n": 2}',
              {"Content-Type": "application/json"})

    _, body, _ = http_get(f"{fakes_server.base_url}/caught?prefix=/catch/webhook")
    webhook = json.loads(body)["items"]
    assert [entry["body"] for entry in webhook] == ['{"n": 1}', '{"n": 2}']

    _, body, _ = http_get(f"{fakes_server.base_url}/caught?prefix=/catch/ntfy/")
    ntfy = json.loads(body)["items"]
    assert len(ntfy) == 1
    assert ntfy[0]["path"] == "/catch/ntfy/kid-topic"

    _, body, _ = http_get(f"{fakes_server.base_url}/caught")
    everything = json.loads(body)["items"]
    assert [entry["path"] for entry in everything] == [
        "/catch/webhook",
        "/catch/ntfy/kid-topic",
        "/catch/webhook",
    ]


def test_reset_caught(fakes_server: FakeHandle) -> None:
    http_post(f"{fakes_server.base_url}/catch/webhook", b"payload")
    _, body, _ = http_get(f"{fakes_server.base_url}/caught")
    assert len(json.loads(body)["items"]) == 1

    status, body, _ = http_get(f"{fakes_server.base_url}/control/reset-caught")
    assert status == 200
    assert body == b"ok"

    _, body, _ = http_get(f"{fakes_server.base_url}/caught")
    assert json.loads(body)["items"] == []


def test_post_unknown_path_is_404(fakes_server: FakeHandle) -> None:
    status, body, _ = http_post(f"{fakes_server.base_url}/nope", b"x")
    assert status == 404
    assert json.loads(body) == {"error": "not found"}


def test_catch_without_body(fakes_server: FakeHandle) -> None:
    status, _, _ = http_post(f"{fakes_server.base_url}/catch/webhook", b"")
    assert status == 200

    _, body, _ = http_get(f"{fakes_server.base_url}/caught")
    items = json.loads(body)["items"]
    assert len(items) == 1
    assert items[0]["body"] == ""


# --- fake Cardigann tracker ------------------------------------------------


def _get_with_cookie(url: str, cookie: str) -> tuple[int, bytes, dict]:
    request = urllib.request.Request(url, headers={"Cookie": cookie})
    try:
        with urllib.request.urlopen(request) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers)


def _tracker_definition(name: str):
    from all_togetharr.indexers.cardigann import load_definition_text

    text = (FAKES_DIR / "definitions" / name).read_text()
    return load_definition_text(text, source=name)


def _tracker_indexer(base_url: str, definition_name: str, values: dict | None = None):
    from all_togetharr.indexers.cardigann.client import CardigannClient
    from all_togetharr.indexers.cardigann.indexer import CardigannIndexer

    definition = _tracker_definition(definition_name)
    site = "tracker-login" if definition_name == "e2etracker-login.yml" else "tracker"
    client = CardigannClient(f"{base_url}/{site}/")
    return CardigannIndexer(definition, values or {}, client)


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_cardigann_definition_route(fakes_server: FakeHandle) -> None:
    from all_togetharr.indexers.cardigann import load_definition_text

    for name, expected_id in (
        ("e2etracker.yml", "e2etracker"),
        ("e2etracker-login.yml", "e2etracker-login"),
    ):
        status, body, headers = http_get(f"{fakes_server.base_url}/cardigann/{name}")
        assert status == 200
        assert headers.get("Content-Type") == "text/yaml; charset=utf-8"
        definition = load_definition_text(body.decode("utf-8"), source=name)
        assert definition.id == expected_id

    assert http_get(f"{fakes_server.base_url}/cardigann/nope.yml")[0] == 404
    assert http_get(f"{fakes_server.base_url}/cardigann/..%2Fserver.py")[0] == 404
    assert (
        http_get(f"{fakes_server.base_url}/cardigann/../definitions/e2etracker.yml")[0]
        == 404
    )


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_cardigann_public_search_and_download(fakes_server: FakeHandle) -> None:
    indexer = _tracker_indexer(fakes_server.base_url, "e2etracker.yml")
    try:
        items = indexer.search_movie(None, query="E2E Movie 2020")
        assert len(items) == 1
        item = items[0]
        assert item.title == fakes.RELEASE_NAME
        assert item.seeders == 50
        assert abs(item.size_bytes - 2 * 1024**3) <= 0.01 * 2 * 1024**3
        assert item.download_url.endswith("/tracker/download/1.torrent")
        fetched = indexer.download(item.download_url)
        assert fetched.torrent_bytes == fakes_server.server.torrent_bytes
        state = fakes_server.server.tracker_state()
        assert state["searches"] == 1
        assert state["downloads"] == 1
    finally:
        indexer.close()


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_cardigann_public_rss_and_no_match(fakes_server: FakeHandle) -> None:
    indexer = _tracker_indexer(fakes_server.base_url, "e2etracker.yml")
    try:
        rss = indexer.rss()
        assert sorted(item.title for item in rss) == sorted(
            [fakes.RELEASE_NAME, fakes.EPISODE_RELEASE_NAME]
        )
        assert indexer.search_movie(None, query="nomatch") == []
    finally:
        indexer.close()


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_cardigann_login_search_and_download(fakes_server: FakeHandle) -> None:
    indexer = _tracker_indexer(
        fakes_server.base_url,
        "e2etracker-login.yml",
        {"username": "e2e-user", "password": "e2e-tracker-pass"},
    )
    try:
        items = indexer.search_movie(None, query="E2E Movie 2020")
        assert len(items) == 1
        assert items[0].title == fakes.RELEASE_NAME
        state = fakes_server.server.tracker_state()
        assert state["logins"] == 1
        fetched = indexer.download(items[0].download_url)
        assert fetched.torrent_bytes == fakes_server.server.torrent_bytes
    finally:
        indexer.close()


@pytest.mark.skipif(not APP_AVAILABLE, reason="backend dependencies not installed")
def test_cardigann_login_wrong_password(fakes_server: FakeHandle) -> None:
    from all_togetharr.indexers.torznab import TorznabError

    indexer = _tracker_indexer(
        fakes_server.base_url,
        "e2etracker-login.yml",
        {"username": "e2e-user", "password": "wrong-password"},
    )
    try:
        with pytest.raises(TorznabError):
            indexer.search_movie(None, query="E2E Movie 2020")
        state = fakes_server.server.tracker_state()
        assert state["failed_logins"] == 1
        assert state["logins"] == 0
    finally:
        indexer.close()


def test_tracker_login_page_and_download_without_cookie(
    fakes_server: FakeHandle,
) -> None:
    status, body, _ = http_get(f"{fakes_server.base_url}/tracker-login/browse")
    assert status == 200
    assert b"<form" in body
    assert b'href="logout"' not in body

    status, _, _ = http_get(f"{fakes_server.base_url}/tracker-login/download/1.torrent")
    assert status == 403


def test_tracker_login_expiry(fakes_server: FakeHandle) -> None:
    status, _, headers = http_post(
        f"{fakes_server.base_url}/tracker-login/login",
        b"username=e2e-user&password=e2e-tracker-pass",
        {"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert status == 200
    assert "Path=/" in headers["Set-Cookie"]
    cookie = headers["Set-Cookie"].split(";", 1)[0]

    status, body, _ = _get_with_cookie(
        f"{fakes_server.base_url}/tracker-login/browse", cookie
    )
    assert status == 200
    assert b'href="logout"' in body

    status, body, _ = http_get(f"{fakes_server.base_url}/control/tracker/expire")
    assert status == 200
    assert body == b"ok"

    status, body, _ = _get_with_cookie(
        f"{fakes_server.base_url}/tracker-login/browse", cookie
    )
    assert status == 200
    assert b"<form" in body
    assert b'href="logout"' not in body
    assert fakes_server.server.tracker_state()["sessions"] == 0
