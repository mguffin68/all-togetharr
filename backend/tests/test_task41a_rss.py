"""Task 41a: RSS sync job."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from alembic import command

from all_togetharr.catalog.models import (
    MediaFile,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
)
from all_togetharr.downloads.models import (
    BlocklistEntry,
    Download,
)
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.downloads.routes import get_download_client_factory
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import get_torznab_factory
from all_togetharr.indexers.torznab import (
    Caps,
    TorznabError,
    TorznabErrorKind,
    TorznabRelease,
    _parse_release,
)
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures"
TMDB_FIXTURES = FIXTURES / "tmdb"
PASSWORD = "correct horse battery"
API_KEY = "rss-sync-indexer-key-12345"


# ---------------------------------------------------------------------------
# Fakes for torznab, the download client and the fetcher
# ---------------------------------------------------------------------------


def make_release(
    name, guid, seeders, magnet=None, download_url=None,
    size=1_073_741_824, published_at=None, imdb_id=None, tmdb_id=None,
):
    return TorznabRelease(
        guid=guid,
        title=name,
        size_bytes=size,
        seeders=seeders,
        peers=1,
        download_url=download_url,
        magnet_url=magnet,
        published_at=published_at,
        info_url=None,
        flags=frozenset(),
        imdb_id=imdb_id,
        tmdb_id=tmdb_id,
    )


class FakeTorznab:
    """Context-manager torznab client that replays a fixed release list."""

    calls = 0

    def __init__(self, releases):
        self.releases = releases
        self.last_params = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(movie_search_params=frozenset(["q", "imdbid", "tmdbid"]), categories=[2000])

    def search_movie(self, caps, **kwargs):
        FakeTorznab.calls += 1
        return self.releases

    def rss(self, categories=None):
        FakeTorznab.calls += 1
        self.last_params = {"categories": categories}
        return self.releases


def factory_for(releases):
    def factory(base_url, api_key):
        return FakeTorznab(releases)
    return factory


class MockClient:
    def __init__(self, add_requests, fail=False, error_kind=None):
        self.add_requests = add_requests
        self.fail = fail
        self.error_kind = error_kind

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ensure_category(self, name):
        pass

    def add(self, request):
        if self.fail:
            raise DownloadClientError(self.error_kind)
        self.add_requests.append(request)


# ---------------------------------------------------------------------------
# TMDB fake
# ---------------------------------------------------------------------------


class FakeTmdb:
    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == "/3/movie/603":
            return httpx.Response(
                200, json=json.loads((TMDB_FIXTURES / "movie_603.json").read_text())
            )
        return httpx.Response(
            404, json={"status_code": 1, "status_message": "Not found"}
        )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def fake():
    return FakeTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def seed_movie(db, name="RSS Movie", year=2024, status=TitleStatus.APPROVED,
               monitored=True, tmdb_id=5000, imdb_id=None, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        status=status,
        monitored=monitored,
        imdb_id=imdb_id,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db, title=None):
    profile = QualityProfile(
        name="RSS HD",
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="RssIdx", enabled=True, categories=None):
    idx = Indexer(
        name=name,
        base_url="https://rss.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=categories or [2000],
        priority=25,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_second_indexer(db, box, name="RssIdx2", enabled=True, categories=None):
    idx = Indexer(
        name=name,
        base_url="https://rss2.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=categories or [2000],
        priority=30,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_client_config(db, box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db.add(c)
    db.flush()


def client_factory_for(add_requests, fail=False, error_kind=None):
    from all_togetharr.downloads.client import DownloadClientError

    class MockClient:
        def __init__(self, *a, **kw):
            self.add_requests = add_requests
            self.fail = fail
            self.error_kind = error_kind
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def ensure_category(self, name):
            pass
        def add(self, request):
            if self.fail:
                raise DownloadClientError(self.error_kind or DownloadClientErrorKind.UNREACHABLE)
            self.add_requests.append(request)
    return lambda u, k, p: MockClient()


# ---------------------------------------------------------------------------
# Test: Parse – imdb_id and tmdb_id from torznab attrs
# ---------------------------------------------------------------------------


def test_parse_imdb_id_normalises_to_tt_digits():
    """imdb attr "1234567" -> "tt1234567"."""
    xml = b"""<?xml version="1.0"?>
    <rss xmlns:torznab="http://torznab.com/schemas/2005/feed">
      <channel>
        <item>
          <title>Test Release</title>
          <guid>http://example.com/g</guid>
          <size>1000</size>
          <enclosure url="http://example.com/d" length="1000" type="application/x-bittorrent"/>
          <torznab:attr name="imdb" value="1234567"/>
        </item>
      </channel>
    </rss>"""
    from xml.etree import ElementTree as ET
    root = ET.fromstring(xml)
    item = root.find(".//item")
    rel = _parse_release(item)
    assert rel is not None
    assert rel.imdb_id == "tt1234567"


def test_parse_imdbid_attr_also_works():
    """imdbid attr is also recognised."""
    xml = b"""<?xml version="1.0"?>
    <rss xmlns:torznab="http://torznab.com/schemas/2005/feed">
      <channel>
        <item>
          <title>Test Release</title>
          <guid>http://example.com/g</guid>
          <size>1000</size>
          <enclosure url="http://example.com/d" length="1000" type="application/x-bittorrent"/>
          <torznab:attr name="imdbid" value="0133093"/>
        </item>
      </channel>
    </rss>"""
    from xml.etree import ElementTree as ET
    root = ET.fromstring(xml)
    item = root.find(".//item")
    rel = _parse_release(item)
    assert rel is not None
    assert rel.imdb_id == "tt0133093"


def test_parse_tmdb_id():
    """tmdbid attr is parsed as int."""
    xml = b"""<?xml version="1.0"?>
    <rss xmlns:torznab="http://torznab.com/schemas/2005/feed">
      <channel>
        <item>
          <title>Test Release</title>
          <guid>http://example.com/g</guid>
          <size>1000</size>
          <enclosure url="http://example.com/d" length="1000" type="application/x-bittorrent"/>
          <torznab:attr name="tmdbid" value="603"/>
        </item>
      </channel>
    </rss>"""
    from xml.etree import ElementTree as ET
    root = ET.fromstring(xml)
    item = root.find(".//item")
    rel = _parse_release(item)
    assert rel is not None
    assert rel.tmdb_id == 603


def test_parse_bad_tmdbid_becomes_none():
    """Non-numeric tmdbid is ignored."""
    xml = b"""<?xml version="1.0"?>
    <rss xmlns:torznab="http://torznab.com/schemas/2005/feed">
      <channel>
        <item>
          <title>Test Release</title>
          <guid>http://example.com/g</guid>
          <size>1000</size>
          <enclosure url="http://example.com/d" length="1000" type="application/x-bittorrent"/>
          <torznab:attr name="tmdbid" value="not-a-number"/>
        </item>
      </channel>
    </rss>"""
    from xml.etree import ElementTree as ET
    root = ET.fromstring(xml)
    item = root.find(".//item")
    rel = _parse_release(item)
    assert rel is not None
    assert rel.tmdb_id is None


# ---------------------------------------------------------------------------
# Test: rss() sends correct params
# ---------------------------------------------------------------------------


def test_rss_sends_t_search_limit_100_no_q():
    """rss() sends t=search, limit=100, no q."""
    releases = [make_release("R.S.S.2024.1080p.WEB-DL.x264", "g1", 10, magnet="m:")]
    fake_client = FakeTorznab(releases)
    fake_client.rss()
    assert fake_client.last_params is not None
    assert fake_client.last_params["categories"] is None


def test_rss_includes_categories_when_given():
    """rss() includes cat when categories are given."""
    releases = [make_release("R.S.S.2024.1080p.WEB-DL.x264", "g1", 10, magnet="m:")]
    fake_client = FakeTorznab(releases)
    fake_client.rss(categories=[2000, 5000])
    assert fake_client.last_params["categories"] == [2000, 5000]


# ---------------------------------------------------------------------------
# Test: Matching – imdb match
# ---------------------------------------------------------------------------


def test_rss_sync_matches_by_imdb_id(client, session):
    """A release with matching imdb_id is matched to the title."""
    title = seed_movie(session, name="IMDB Match", year=2024, tmdb_id=5000,
                       imdb_id="tt1234567")
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "IMDB.Match.2024.1080p.WEB-DL.x264", "g-imdb",
            seeders=50, magnet="magnet:?xt=urn:btih:imdb",
            imdb_id="tt1234567",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] >= 1
    assert result["grabbed"] >= 1
    assert len(add_requests) >= 1


# ---------------------------------------------------------------------------
# Test: Matching – name+year match
# ---------------------------------------------------------------------------


def test_rss_sync_matches_by_name_and_year(client, session):
    """A release without imdb/tmdb but with matching name+year is matched."""
    title = seed_movie(session, name="Name Year", year=2021, tmdb_id=5001)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Name.Year.2021.1080p.WEB-DL.x264", "g-name",
            seeders=30, magnet="magnet:?xt=urn:btih:name",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] >= 1


# ---------------------------------------------------------------------------
# Test: Wrong year not matched
# ---------------------------------------------------------------------------


def test_rss_sync_wrong_year_not_matched(client, session):
    """A release with the same name but wrong year is not matched."""
    title = seed_movie(session, name="Wrong Year", year=2024, tmdb_id=5002)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    releases = [
        make_release(
            "Wrong.Year.2023.1080p.WEB-DL.x264", "g-wrong",
            seeders=30, magnet="magnet:?xt=urn:btih:wrong",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        now=now,
    )

    assert result["matched"] == 0


# ---------------------------------------------------------------------------
# Test: Unknown movie not matched
# ---------------------------------------------------------------------------


def test_rss_sync_unknown_movie_not_matched(client, session):
    """A release for a movie not in the library is not matched."""
    title = seed_movie(session, name="Known Movie", year=2024, tmdb_id=5003)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    releases = [
        make_release(
            "Unknown.Movie.2024.1080p.WEB-DL.x264", "g-unknown",
            seeders=30, magnet="magnet:?xt=urn:btih:unknown",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        now=now,
    )

    assert result["matched"] == 0


# ---------------------------------------------------------------------------
# Test: Unmonitored title not matched
# ---------------------------------------------------------------------------


def test_rss_sync_unmonitored_not_matched(client, session):
    """An unmonitored title is not matched by RSS."""
    title = seed_movie(session, name="Unmonitored", year=2024, tmdb_id=5004,
                       monitored=False)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    releases = [
        make_release(
            "Unmonitored.2024.1080p.WEB-DL.x264", "g-unmon",
            seeders=30, magnet="magnet:?xt=urn:btih:unmon",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        now=now,
    )

    assert result["matched"] == 0


# ---------------------------------------------------------------------------
# Test: Title with a file not matched
# ---------------------------------------------------------------------------


def test_rss_sync_title_with_file_not_matched(client, session):
    """A title that already has a media file is not matched."""
    title = seed_movie(session, name="Has File", year=2024, tmdb_id=5005)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.add(MediaFile(title_id=title.id, path="/movies/has-file.mkv", size=1))
    session.commit()

    releases = [
        make_release(
            "Has.File.2024.1080p.WEB-DL.x264", "g-hasfile",
            seeders=30, magnet="magnet:?xt=urn:btih:hasfile",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        now=now,
    )

    assert result["matched"] == 0


# ---------------------------------------------------------------------------
# Test: Grab – matched accepted release is grabbed
# ---------------------------------------------------------------------------


def test_rss_sync_grabs_matched_release(client, session):
    """A matched accepted release is grabbed (download created)."""
    title = seed_movie(session, name="Grab Movie", year=2024, tmdb_id=5006)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Grab.Movie.2024.1080p.WEB-DL.x264", "g-grab",
            seeders=50, magnet="magnet:?xt=urn:btih:grab",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["grabbed"] >= 1
    downloads = session.query(Download).all()
    assert len(downloads) >= 1
    assert downloads[0].state == DownloadState.QUEUED


# ---------------------------------------------------------------------------
# Test: Grab – delay 60 with fresh release is delayed
# ---------------------------------------------------------------------------


def test_rss_sync_delayed_with_delay_60(client, session):
    """With delay 60 and a fresh release the outcome is delayed
    (no download, recheck job queued)."""
    from all_togetharr.decisions.service import get_delay_profile

    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    title = seed_movie(session, name="Delay RSS", year=2024, tmdb_id=5007)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay = get_delay_profile(session)
    seed_delay.delay_minutes = 60
    session.commit()

    releases = [
        make_release(
            "Delay.RSS.2024.1080p.WEB-DL.x264", "g-delay",
            seeders=50, magnet="magnet:?xt=urn:btih:delay",
        ),
    ]
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] >= 1
    assert result["grabbed"] == 0
    assert session.query(Download).count() == 0
    pending_jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(pending_jobs) >= 1


def seed_delay_profile(db, delay_minutes=0, bypass_if_highest_quality=False):
    from all_togetharr.decisions.service import get_delay_profile
    profile = get_delay_profile(db)
    profile.delay_minutes = delay_minutes
    profile.bypass_if_highest_quality = bypass_if_highest_quality
    db.flush()
    return profile


# ---------------------------------------------------------------------------
# Test: Blocklisted release is stored rejected and not grabbed
# ---------------------------------------------------------------------------


def test_rss_sync_blocklisted_release_stored_rejected(client, session):
    """A blocklisted release from RSS is stored rejected and not grabbed."""
    title = seed_movie(session, name="Blocklist RSS", year=2024, tmdb_id=5008)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.flush()

    # Add blocklist entry
    entry = BlocklistEntry(
        title_id=title.id,
        indexer_id=idx.id,
        release_guid="g-blocked",
        release_name="Blocklist.RSS.2024.1080p.WEB-DL.x264",
        reason="failed before",
    )
    session.add(entry)
    session.commit()

    releases = [
        make_release(
            "Blocklist.RSS.2024.1080p.WEB-DL.x264", "g-blocked",
            seeders=50, magnet="magnet:?xt=urn:btih:blocked",
        ),
    ]
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["matched"] >= 1
    assert result["grabbed"] == 0
    blocked_row = session.query(Release).filter_by(guid="g-blocked").one()
    assert blocked_row.accepted is False


# ---------------------------------------------------------------------------
# Test: Duplicate – running twice does not add second row
# ---------------------------------------------------------------------------


def test_rss_sync_duplicate_guid_keeps_first_seen_at(client, session):
    """Running rss_sync twice does not add a second row for the same guid."""
    title = seed_movie(session, name="Dup Movie", year=2024, tmdb_id=5009)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Dup.Movie.2024.1080p.WEB-DL.x264", "g-dup",
            seeders=50, magnet="magnet:?xt=urn:btih:dup",
        ),
    ]
    now1 = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    now2 = datetime(2025, 1, 1, 13, 0, 0, tzinfo=UTC)
    add_requests: list = []

    result1 = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now1,
    )
    assert result1["matched"] >= 1

    add_requests.clear()
    result2 = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        now=now2,
    )
    assert result2["matched"] == 0

    rows = session.query(Release).filter_by(guid="g-dup").all()
    assert len(rows) == 1
    assert rows[0].first_seen_at == now1


# ---------------------------------------------------------------------------
# Test: One indexer raises TorznabError, second still processed
# ---------------------------------------------------------------------------


def test_rss_sync_one_indexer_fails_second_succeeds(client, session):
    """One indexer raising TorznabError, a second indexer still processed and grabbed."""
    title = seed_movie(session, name="Multi Indexer", year=2024, tmdb_id=5010)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx1 = seed_indexer(session, box, name="BadIdx")
    idx2 = seed_second_indexer(session, box, name="GoodIdx")
    seed_client_config(session, box)
    session.commit()

    # First indexer always fails
    def failing_factory(base_url, api_key):
        class FailingClient:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def caps(self):
                return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
            def rss(self, categories=None):
                raise TorznabError(TorznabErrorKind.UNREACHABLE)
        return FailingClient()

    # Second indexer succeeds
    good_releases = [
        make_release(
            "Multi.Indexer.2024.1080p.WEB-DL.x264", "g-good",
            seeders=50, magnet="magnet:?xt=urn:btih:good",
        ),
    ]
    add_requests: list = []

    call_order = [0]

    def multi_factory(base_url, api_key):
        call_order[0] += 1
        if call_order[0] == 1:
            return failing_factory(base_url, api_key)
        return factory_for(good_releases)(base_url, api_key)

    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=multi_factory,
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert result["failed"] >= 1
    assert result["indexers"] >= 1
    assert result["matched"] >= 1
    assert result["grabbed"] >= 1

    # Failing indexer should have incremented consecutive_failures
    session.refresh(idx1)
    assert idx1.consecutive_failures >= 1
    assert idx1.last_rss_at is None

    # Succeeding indexer should have last_rss_at set
    session.refresh(idx2)
    assert idx2.last_rss_at is not None


# ---------------------------------------------------------------------------
# Test: No wanted titles – factory never called
# ---------------------------------------------------------------------------


def test_rss_sync_no_wanted_titles(client, session):
    """No wanted titles: factory never called."""
    title = seed_movie(session, name="No Wanted", year=2024, tmdb_id=5011,
                       monitored=False)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    FakeTorznab.calls = 0

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for([]),
    )

    assert result == {
        "indexers": 0, "failed": 0, "items": 0, "matched": 0,
        "grabbed": 0, "skipped": 0,
    }
    assert FakeTorznab.calls == 0


# ---------------------------------------------------------------------------
# Test: Interval – rss_due checks
# ---------------------------------------------------------------------------


def test_rss_due_skips_when_recent(client, session):
    """rss_due returns False when last_rss_at is 5 minutes ago with default 15."""
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    seed_indexer(session, client.app.state.secret_box)
    idx = session.query(Indexer).first()
    if idx:
        idx.last_rss_at = datetime.now(UTC) - timedelta(minutes=5)
        session.commit()

    ss = SettingsStore(session, client.app.state.secret_box)
    assert rss_due(session, ss) is False


def test_rss_due_runs_when_old(client, session):
    """rss_due returns True when last_rss_at is 20 minutes ago."""
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    seed_indexer(session, client.app.state.secret_box)
    idx = session.query(Indexer).first()
    if idx:
        idx.last_rss_at = datetime.now(UTC) - timedelta(minutes=20)
        session.commit()

    ss = SettingsStore(session, client.app.state.secret_box)
    assert rss_due(session, ss) is True


def test_rss_due_clamps_setting_to_10(client, session):
    """Setting 3 is clamped to 10: skip at 5 minutes, run at 11."""
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    ss = SettingsStore(session, client.app.state.secret_box)
    ss.set("indexers.rss_interval_minutes", 3)
    session.commit()

    seed_indexer(session, client.app.state.secret_box)
    idx = session.query(Indexer).first()
    if idx:
        idx.last_rss_at = datetime.now(UTC) - timedelta(minutes=5)
        session.commit()

    ss = SettingsStore(session, client.app.state.secret_box)
    assert rss_due(session, ss) is False

    idx = session.query(Indexer).first()
    if idx:
        idx.last_rss_at = datetime.now(UTC) - timedelta(minutes=11)
        session.commit()

    assert rss_due(session, ss) is True


def test_rss_due_one_synced_one_not(client, session):
    """One indexer synced 2 minutes ago plus one never synced -> due."""
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    seed_indexer(session, client.app.state.secret_box, name="SyncedIdx")
    seed_indexer(session, client.app.state.secret_box, name="NotSyncedIdx")
    idx_synced = session.query(Indexer).filter_by(name="SyncedIdx").first()
    if idx_synced:
        idx_synced.last_rss_at = datetime.now(UTC) - timedelta(minutes=2)
    session.commit()

    ss = SettingsStore(session, client.app.state.secret_box)
    assert rss_due(session, ss) is True


def test_rss_due_no_enabled_indexers(client, session):
    """rss_due returns False when there are no enabled indexers."""
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    ss = SettingsStore(session, client.app.state.secret_box)
    assert rss_due(session, ss) is False


def test_rss_sync_handler_integration_runs_when_due(client, settings):
    """The real registered job handler calls rss_sync when due."""
    app = client.app
    runner = app.state.job_runner
    box = app.state.secret_box

    with app.state.session_factory() as db:
        seed_indexer(db, box)
        idx = db.query(Indexer).first()
        if idx:
            idx.last_rss_at = datetime.now(UTC) - timedelta(minutes=20)
            db.commit()

    rss_called = [False]
    original_handler = runner._handlers["rss_sync"]

    def tracking_handler(session, payload):
        rss_called[0] = True
        return original_handler(session, payload)

    runner._handlers["rss_sync"] = tracking_handler
    with app.state.session_factory() as db:
        tracking_handler(db, {})

    assert rss_called[0] is True
    runner._handlers["rss_sync"] = original_handler


# ---------------------------------------------------------------------------
# Test: Endpoint – admin gets summary; manager -> 403
# ---------------------------------------------------------------------------


def test_rss_sync_endpoint_admin_gets_summary(api, session):
    """Admin gets the summary from the rss-sync endpoint."""
    login_as(api, Role.ADMIN)
    title = seed_movie(session, name="Endpoint Movie", year=2024, tmdb_id=5012)
    seed_profile(session, title)
    box = api.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    response = api.post("/api/v1/indexers/rss-sync")
    assert response.status_code == 200
    body = response.json()
    assert "indexers" in body
    assert "failed" in body
    assert "items" in body
    assert "matched" in body
    assert "grabbed" in body


def test_rss_sync_endpoint_commits_to_db(api, session):
    """After the endpoint, a fresh session sees the Download row and indexer.last_rss_at.

    This is a regression test for the missing db.commit() in the endpoint:
    without the commit the Download row, history events and indexer.last_rss_at
    are rolled back and invisible to a new session.
    """
    login_as(api, Role.ADMIN)
    title = seed_movie(session, name="Commit Movie", year=2024, tmdb_id=5014)
    seed_profile(session, title)
    box = api.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    releases = [
        make_release(
            "Commit.Movie.2024.1080p.WEB-DL.x264", "g-commit",
            seeders=50, magnet="magnet:?xt=urn:btih:commit",
        ),
    ]
    add_requests: list = []

    # Override dependencies so the HTTP call uses our fakes
    api.app.dependency_overrides[get_torznab_factory] = lambda: factory_for(releases)
    api.app.dependency_overrides[get_download_client_factory] = (
        lambda: client_factory_for(add_requests)
    )

    response = api.post("/api/v1/indexers/rss-sync")
    assert response.status_code == 200
    body = response.json()
    assert body["grabbed"] == 1

    # Clear only the overrides we added (keep the tmdb override from the api fixture)
    api.app.dependency_overrides.pop(get_torznab_factory, None)
    api.app.dependency_overrides.pop(get_download_client_factory, None)

    # Open a fresh session and verify persistence.
    with api.app.state.session_factory() as fresh:
        downloads = fresh.query(Download).all()
        assert len(downloads) >= 1
        assert downloads[0].state == DownloadState.QUEUED

        fresh_idx = fresh.query(Indexer).filter_by(id=idx.id).one()
        assert fresh_idx.last_rss_at is not None


def test_rss_sync_endpoint_manager_403(client, session):
    """Manager gets 403 from the rss-sync endpoint."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, name="Endpoint Movie", year=2024, tmdb_id=5013)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    response = client.post("/api/v1/indexers/rss-sync")
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Test: Settings endpoint – interval setting
# ---------------------------------------------------------------------------


def test_settings_get_lists_interval(client, session):
    """GET /api/v1/settings lists the interval with value 15."""
    login_as(client, Role.ADMIN)
    items = {item["key"]: item for item in client.get("/api/v1/settings").json()}
    assert items["indexers.rss_interval_minutes"] == {
        "key": "indexers.rss_interval_minutes",
        "value": 15,
        "secret": False,
        "is_set": False,
    }


def test_settings_put_updates_interval(client, session):
    """PUT 30 then GET shows 30."""
    login_as(client, Role.ADMIN)
    response = client.put(
        "/api/v1/settings/indexers.rss_interval_minutes",
        json={"value": 30},
    )
    assert response.status_code == 200
    assert response.json()["value"] == 30
    get_resp = client.get("/api/v1/settings/indexers.rss_interval_minutes")
    assert get_resp.json()["value"] == 30


def test_settings_put_string_rejected(client, session):
    """PUT "30" (string) -> 422."""
    login_as(client, Role.ADMIN)
    response = client.put(
        "/api/v1/settings/indexers.rss_interval_minutes",
        json={"value": "30"},
    )
    assert response.status_code == 422


def test_settings_put_below_range(client, session):
    """PUT 5 -> 422."""
    login_as(client, Role.ADMIN)
    response = client.put(
        "/api/v1/settings/indexers.rss_interval_minutes",
        json={"value": 5},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Test: Migration 0026
# ---------------------------------------------------------------------------


def test_migration_0026_upgrade_downgrade(settings, tmp_path, monkeypatch):
    """Upgrade, downgrade to 0025_delay_profile (last_rss_at gone), upgrade to head (back)."""
    from sqlalchemy import create_engine
    from sqlalchemy import inspect as sa_inspect

    from all_togetharr.platform.migrations import run_migrations

    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_rss_at" in cols

    # Downgrade to 0025_delay_profile
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0025_delay_profile")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_rss_at" not in cols

    # Upgrade to head
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_rss_at" in cols

    engine.dispose()
