"""Task 23: Indexer model and Torznab client. Every request goes to a fake transport."""

import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import (
    Caps,
    TorznabClient,
    TorznabError,
    TorznabErrorKind,
)
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

FIXTURES = Path(__file__).parent / "fixtures" / "torznab"
API_KEY = "test-api-key-do-not-leak"
BASE_URL = "https://example.com/api"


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


def failing_client(response, **kwargs):
    return client_for(lambda request: response, **kwargs)


def raising_client(exception, **kwargs):
    def handler(request):
        raise exception
    return client_for(handler, **kwargs)


# ---------------------------------------------------------------------------
# Caps parsing
# ---------------------------------------------------------------------------

def test_caps_parsing_returns_movie_search_params_and_categories():
    fake = FakeTorznab(fixture("caps.xml"))
    with client_for(fake) as client:
        caps = client.caps()

    assert caps.movie_search_params == frozenset(["q", "imdbid", "tmdbid"])
    assert caps.categories == [2000, 2010, 2020, 5000]


def test_caps_text_only_returns_empty_movie_search_params():
    fake = FakeTorznab(fixture("caps_text_only.xml"))
    with client_for(fake) as client:
        caps = client.caps()

    assert caps.movie_search_params == frozenset()
    assert caps.categories == [2000]


# ---------------------------------------------------------------------------
# Search: query routing
# ---------------------------------------------------------------------------

def test_search_movie_by_imdbid_strips_tt_and_sends_t_movie():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["imdbid", "tmdbid", "q"]), [2000])

    with client_for(fake) as client:
        client.search_movie(caps, imdb_id="tt1234567", query="Matrix")

    params = fake.requests[0].url.params
    assert params["t"] == "movie"
    assert params["imdbid"] == "1234567"


def test_search_movie_sends_apikey():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["imdbid", "tmdbid", "q"]), [2000])

    with client_for(fake) as client:
        client.search_movie(caps, imdb_id="tt1234567", query="Matrix")

    params = fake.requests[0].url.params
    assert params["apikey"] == API_KEY


def test_search_movie_falls_back_to_tmdbid():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["tmdbid", "q"]), [2000])

    with client_for(fake) as client:
        client.search_movie(caps, tmdb_id=603, query="Matrix")

    params = fake.requests[0].url.params
    assert params["t"] == "movie"
    assert params["tmdbid"] == "603"


def test_search_movie_falls_back_to_t_search_when_no_id_supported():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        client.search_movie(caps, query="The Matrix")

    params = fake.requests[0].url.params
    assert params["t"] == "search"
    assert params["q"] == "The Matrix"


def test_categories_sent_as_comma_list():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["imdbid", "tmdbid", "q"]), [2000, 2010])

    with client_for(fake) as client:
        client.search_movie(caps, imdb_id="tt1234567", query="Matrix", categories=[2000, 2010])

    params = fake.requests[0].url.params
    assert params["cat"] == "2000,2010"


# ---------------------------------------------------------------------------
# Release parsing
# ---------------------------------------------------------------------------

def test_search_returns_parsed_releases():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="Matrix")

    assert len(releases) == 3

    first = releases[0]
    assert first.title == "The Matrix Resurrections"
    assert first.size_bytes == 3500000000
    assert first.seeders == 150
    assert first.peers == 300
    assert first.magnet_url == "magnet:?xt=urn:btih:abc123def456"
    assert first.download_url == "https://example.com/download/1"
    assert first.published_at == datetime(2024, 12, 15, 12, 0, 0, tzinfo=UTC)
    assert first.info_url == "https://example.com/info/1"
    assert first.flags == frozenset(["freeleech"])

    second = releases[1]
    assert second.title == "John Wick Chapter 4"
    assert second.size_bytes == 2800000000
    assert second.flags == frozenset(["halfleech", "doubleupload"])

    third = releases[2]
    assert third.title == "Normal Release"
    assert third.flags == frozenset()


def test_size_priority_torznab_attr_over_size_over_enclosure():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Attr Size</title>
      <guid>http://example.com/1</guid>
      <size>100</size>
      <enclosure url="http://example.com/dl" length="999"/>
      <torznab:attr name="size" value="500"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].size_bytes == 500


def test_size_falls_back_to_size_element():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Size Element</title>
      <guid>http://example.com/2</guid>
      <size>2048</size>
      <enclosure url="http://example.com/dl" length="999"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].size_bytes == 2048


def test_size_falls_back_to_enclosure_length():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Enclosure Size</title>
      <guid>http://example.com/3</guid>
      <enclosure url="http://example.com/dl" length="4096"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].size_bytes == 4096


def test_seeders_peers_are_ints_or_none():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>With Seeders</title>
      <guid>http://example.com/4</guid>
      <enclosure url="http://example.com/dl" length="100"/>
      <torznab:attr name="seeders" value="42"/>
      <torznab:attr name="peers" value="100"/>
    </item>
    <item>
      <title>No Seeders</title>
      <guid>http://example.com/5</guid>
      <enclosure url="http://example.com/dl2" length="200"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].seeders == 42
    assert releases[0].peers == 100
    assert releases[1].seeders is None
    assert releases[1].peers is None


def test_magnet_vs_download_url():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Magnet Only</title>
      <guid>http://example.com/6</guid>
      <size>100</size>
      <torznab:attr name="magneturl" value="magnet:?xt=abc"/>
    </item>
    <item>
      <title>Download Only</title>
      <guid>http://example.com/7</guid>
      <enclosure url="http://example.com/download.torrent" length="500"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].magnet_url == "magnet:?xt=abc"
    assert releases[0].download_url is None
    assert releases[1].download_url == "http://example.com/download.torrent"
    assert releases[1].magnet_url is None


def test_published_at_is_aware_datetime():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Dated Release</title>
      <guid>http://example.com/8</guid>
      <enclosure url="http://example.com/dl" length="100"/>
      <pubDate>Mon, 01 Jan 2024 12:00:00 +0000</pubDate>
    </item>
    <item>
      <title>No Date</title>
      <guid>http://example.com/9</guid>
      <enclosure url="http://example.com/dl2" length="200"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].published_at is not None
    assert releases[0].published_at.tzinfo is not None
    assert releases[1].published_at is None


def test_freeleech_halfleech_doubleupload_flags():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Freeleech</title>
      <guid>http://example.com/10</guid>
      <enclosure url="http://example.com/dl" length="100"/>
      <torznab:attr name="downloadvolumefactor" value="0"/>
    </item>
    <item>
      <title>Halfleech</title>
      <guid>http://example.com/11</guid>
      <enclosure url="http://example.com/dl2" length="200"/>
      <torznab:attr name="downloadvolumefactor" value="0.5"/>
    </item>
    <item>
      <title>Doubleupload</title>
      <guid>http://example.com/12</guid>
      <enclosure url="http://example.com/dl3" length="300"/>
      <torznab:attr name="uploadvolumefactor" value="2"/>
    </item>
    <item>
      <title>All Flags</title>
      <guid>http://example.com/13</guid>
      <enclosure url="http://example.com/dl4" length="400"/>
      <torznab:attr name="downloadvolumefactor" value="0"/>
      <torznab:attr name="uploadvolumefactor" value="2"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].flags == frozenset(["freeleech"])
    assert releases[1].flags == frozenset(["halfleech"])
    assert releases[2].flags == frozenset(["doubleupload"])
    assert releases[3].flags == frozenset(["freeleech", "doubleupload"])


def test_guid_falls_back_to_download_url():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>No Guid</title>
      <enclosure url="http://example.com/dl" length="100"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].guid == "http://example.com/dl"


def test_guid_falls_back_to_magnet_url():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>No Guid Magnet</title>
      <size>100</size>
      <torznab:attr name="magneturl" value="magnet:?xt=abc"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert releases[0].guid == "magnet:?xt=abc"


# ---------------------------------------------------------------------------
# Bad items skipped
# ---------------------------------------------------------------------------

def test_item_without_title_is_skipped():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert len(releases) == 3


def test_item_without_size_is_skipped():
    fake = FakeTorznab(fixture("search.xml"))
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert len(releases) == 3


def test_item_without_download_url_or_magnet_is_skipped():
    xml = b"""<?xml version="1.0"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <item>
      <title>Missing Download</title>
      <guid>http://example.com/bad</guid>
      <size>100</size>
    </item>
    <item>
      <title>Good Item</title>
      <guid>http://example.com/good</guid>
      <size>200</size>
      <enclosure url="http://example.com/dl" length="200"/>
    </item>
  </channel>
</rss>"""

    fake = FakeTorznab(xml)
    caps = Caps(frozenset(["q"]), [2000])

    with client_for(fake) as client:
        releases = client.search_movie(caps, query="x")

    assert len(releases) == 1
    assert releases[0].title == "Good Item"


# ---------------------------------------------------------------------------
# Error mapping
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("status", [401, 403])
def test_401_and_403_map_to_unauthorized(status):
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(status, text="forbidden")).caps()
    assert caught.value.kind is TorznabErrorKind.UNAUTHORIZED


def test_429_maps_to_rate_limited():
    response = httpx.Response(429, headers={"Retry-After": "30"})
    with pytest.raises(TorznabError) as caught:
        failing_client(response).caps()
    assert caught.value.kind is TorznabErrorKind.RATE_LIMITED
    assert caught.value.retry_after == 30


def test_429_without_retry_after_has_none_retry_after():
    response = httpx.Response(429)
    with pytest.raises(TorznabError) as caught:
        failing_client(response).caps()
    assert caught.value.kind is TorznabErrorKind.RATE_LIMITED
    assert caught.value.retry_after is None


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_maps_to_unreachable(status):
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(status, text="error")).caps()
    assert caught.value.kind is TorznabErrorKind.UNREACHABLE


def test_network_exception_maps_to_unreachable():
    with pytest.raises(TorznabError) as caught:
        raising_client(httpx.ConnectError("refused")).caps()
    assert caught.value.kind is TorznabErrorKind.UNREACHABLE


def test_other_non_200_maps_to_bad_response():
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(302, headers={"Location": "https://x.com"})).caps()
    assert caught.value.kind is TorznabErrorKind.BAD_RESPONSE


def test_invalid_xml_maps_to_bad_response():
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, text="<not xml")).caps()
    assert caught.value.kind is TorznabErrorKind.BAD_RESPONSE


def test_torznab_error_code_100_maps_to_unauthorized():
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=fixture("error_auth.xml"))).caps()
    assert caught.value.kind is TorznabErrorKind.UNAUTHORIZED


def test_torznab_error_code_101_maps_to_unauthorized():
    xml = b'<?xml version="1.0"?><error code="101" description="test"/>'
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=xml)).caps()
    assert caught.value.kind is TorznabErrorKind.UNAUTHORIZED


def test_torznab_error_code_102_maps_to_unauthorized():
    xml = b'<?xml version="1.0"?><error code="102" description="test"/>'
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=xml)).caps()
    assert caught.value.kind is TorznabErrorKind.UNAUTHORIZED


def test_torznab_error_code_500_maps_to_rate_limited():
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=fixture("error_limit.xml"))).caps()
    assert caught.value.kind is TorznabErrorKind.RATE_LIMITED


def test_torznab_error_code_501_maps_to_rate_limited():
    xml = b'<?xml version="1.0"?><error code="501" description="test"/>'
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=xml)).caps()
    assert caught.value.kind is TorznabErrorKind.RATE_LIMITED


def test_torznab_error_code_201_maps_to_bad_response():
    xml = b'<?xml version="1.0"?><error code="201" description="test"/>'
    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(200, content=xml)).caps()
    assert caught.value.kind is TorznabErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# API key never leaks in errors or logs
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "client_factory",
    [
        raising_client(httpx.ConnectError(f"failed: /api?apikey={API_KEY}")),
        failing_client(httpx.Response(500, text=f"echo {API_KEY}")),
        failing_client(httpx.Response(401, text=f"bad key {API_KEY}")),
        failing_client(httpx.Response(429, text=f"ratelimit {API_KEY}")),
        failing_client(httpx.Response(302, headers={"Location": "https://x.com"})),
        failing_client(httpx.Response(200, text="<not xml " + API_KEY)),
    ],
)
def test_errors_never_carry_the_api_key(client_factory, caplog):
    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with pytest.raises(TorznabError) as caught:
        client_factory.caps()

    assert API_KEY not in str(caught.value)
    assert API_KEY not in repr(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ or caught.value.__context__ is None
    assert API_KEY not in caplog.text


def test_error_detail_redacts_bare_and_query_tracker_keys(caplog):
    caplog.set_level(logging.DEBUG, logger="all_togetharr")
    secrets = [
        "bpk1", "bak2", "brs3", "bat4", "btp5", "btk6", "bck7",
        "qpk8", "qak9", "qrs0", "qat1", "qtp2", "qtk3", "qck4",
    ]
    body = (
        "proxy: passkey=bpk1 apikey=bak2 rsskey=brs3 authkey=bat4 "
        "torrent_pass=btp5 token=btk6 cookie=bck7 url?passkey=qpk8"
        "&apikey=qak9&rsskey=qrs0&authkey=qat1&torrent_pass=qtp2"
        "&token=qtk3&cookie=qck4"
    )

    with pytest.raises(TorznabError) as caught:
        failing_client(httpx.Response(500, text=body)).caps()

    detail = caught.value.detail or ""
    logged = " ".join(str(getattr(record, "detail", "")) for record in caplog.records)
    for secret in secrets:
        assert secret not in detail
        assert secret not in logged
    assert "passkey=REDACTED" in detail
    assert "cookie=REDACTED" in detail


def test_api_key_not_in_captured_logs_on_success_and_failure(caplog):
    caplog.set_level(logging.DEBUG)

    def handler_ok(request):
        return httpx.Response(200, content=fixture("caps.xml"))

    def handler_fail(request):
        return httpx.Response(401, text="forbidden")

    # Successful call
    with client_for(handler_ok) as client:
        client.caps()

    # Failing call
    with pytest.raises(TorznabError):
        with client_for(handler_fail) as client:
            client.caps()

    assert API_KEY not in caplog.text


# ---------------------------------------------------------------------------
# Indexer model round-trip with SecretBox
# ---------------------------------------------------------------------------

@pytest.fixture
def indexer_db(settings, tmp_path):
    engine = create_db_engine(settings)
    run_migrations(engine)
    box = SecretBox(load_or_create_key(tmp_path / "keys"))
    with sessionmaker(bind=engine)() as session:
        yield session, box
    engine.dispose()


def test_indexer_model_round_trips_with_encrypted_key(indexer_db):
    session, box = indexer_db

    key = "my-secret-indexer-key"
    encrypted = box.encrypt(key)
    indexer = Indexer(
        name="TestIndexer",
        base_url="https://example.com/api",
        api_key_encrypted=encrypted,
        categories=[2000, 2010],
        priority=50,
        enabled=True,
    )
    session.add(indexer)
    session.commit()

    stored = session.query(Indexer).filter_by(name="TestIndexer").one()
    assert stored.base_url == "https://example.com/api"
    assert stored.categories == [2000, 2010]
    assert stored.priority == 50
    assert stored.enabled is True
    assert stored.name == "TestIndexer"
    assert stored.api_key_encrypted == encrypted
    assert stored.created_at is not None
    assert stored.created_at.tzinfo is not None

    decrypted = box.decrypt(stored.api_key_encrypted)
    assert decrypted == key


def test_indexer_default_values(indexer_db):
    session, box = indexer_db

    key = "default-key"
    indexer = Indexer(
        name="Defaults",
        base_url="https://example.com/api",
        api_key_encrypted=box.encrypt(key),
    )
    session.add(indexer)
    session.commit()

    stored = session.query(Indexer).filter_by(name="Defaults").one()
    assert stored.categories == [2000]
    assert stored.priority == 25
    assert stored.enabled is True


def test_indexer_duplicate_name_raises_integrity_error(indexer_db):
    session, box = indexer_db

    key = "key-one"
    indexer = Indexer(
        name="SameName",
        base_url="https://example.com/api",
        api_key_encrypted=box.encrypt(key),
    )
    session.add(indexer)
    session.commit()

    key2 = "key-two"
    dup = Indexer(
        name="SameName",
        base_url="https://example.com/api2",
        api_key_encrypted=box.encrypt(key2),
    )
    session.add(dup)

    with pytest.raises(IntegrityError):
        session.commit()


# ---------------------------------------------------------------------------
# Migration upgrade and downgrade
# ---------------------------------------------------------------------------

def test_migration_upgrade_and_downgrade(settings, tmp_path):
    engine = create_db_engine(settings)
    run_migrations(engine)

    # Table should exist after upgrade
    insp = sa_inspect(engine)
    assert "indexers" in insp.get_table_names()

    # Run downgrade
    from alembic import command

    from all_togetharr.platform.migrations import alembic_config

    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0011_title_runtime")

    insp = sa_inspect(engine)
    assert "indexers" not in insp.get_table_names()

    # Re-upgrade
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "indexers" in insp.get_table_names()

    engine.dispose()


def test_httpx_is_a_runtime_dependency():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    runtime = pyproject.split("[dependency-groups]")[0]
    assert '"httpx' in runtime


def test_defusedxml_is_a_runtime_dependency():
    pyproject = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    runtime = pyproject.split("[dependency-groups]")[0]
    assert '"defusedxml' in runtime
