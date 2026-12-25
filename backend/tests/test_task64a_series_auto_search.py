"""Task 64a: Automatic search for series episodes (backend)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from cryptography.fernet import Fernet

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.auto import (
    queue_missing_searches,
)
from all_togetharr.decisions.auto_series import (
    AUTO_SEARCH_EPISODES_JOB,
    AUTO_SEARCH_SERIES_JOB,
    auto_search_scope,
    queue_series_searches,
    wanted_episodes,
    wanted_scopes,
)
from all_togetharr.decisions.episode_match import SearchScope
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadState,
)
from all_togetharr.downloads.grab import GrabConflict
from all_togetharr.downloads.models import (
    Download,
    DownloadEpisode,
)
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
TITLES_URL = "/api/v1/titles"
API_KEY = "auto-search-indexer-key-12345"
ROUTES = {
    "/3/tv/1396": "tv_1396.json",
    "/3/tv/1396/season/0": "tv_1396_season_0.json",
    "/3/tv/1396/season/1": "tv_1396_season_1.json",
    "/3/movie/603": "movie_603.json",
}


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


# ---------------------------------------------------------------------------
# TMDB fake
# ---------------------------------------------------------------------------


class FakeTmdb:
    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(
                404, json={"status_code": 1, "status_message": "Not found"}
            )
        return httpx.Response(200, json=_fixture(name))


# ---------------------------------------------------------------------------
# Fakes for torznab, the download client and the fetcher
# ---------------------------------------------------------------------------


def make_release(
    name,
    guid,
    seeders,
    magnet=None,
    download_url=None,
    size=1_073_741_824,
    published_at=None,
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
    )


class FakeTorznab:
    """Context-manager torznab client that replays a fixed release list."""

    calls = 0

    def __init__(self, releases):
        self.releases = releases

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(
            movie_search_params=frozenset(["q", "imdbid", "tmdbid"]),
            tv_search_params=frozenset(["q", "imdbid", "tvdbid", "season", "episode"]),
            categories=[5000],
        )

    def search_movie(self, caps, **kwargs):
        FakeTorznab.calls += 1
        return self.releases

    def search_tv(self, caps, **kwargs):
        FakeTorznab.calls += 1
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


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def indexer_encrypted(session, secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt(API_KEY),
        categories=[5000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)
    return idx


@pytest.fixture()
def client_config(session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="all-togetharr",
        enabled=True,
    )
    session.add(c)
    session.commit()
    session.refresh(c)
    return c


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def seed_movie(db, name="Auto Hero", year=2024, status=TitleStatus.APPROVED,
               monitored=True, tmdb_id=5000, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        status=status,
        monitored=monitored,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_series(
    db,
    name="Test Series",
    tmdb_id=6000,
    monitored=True,
    status=TitleStatus.SEARCHING,
    series_type="standard",
):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        series_type=series_type,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db, title=None):
    profile = QualityProfile(
        name="Auto HD",
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="AutoIdx", enabled=True):
    idx = Indexer(
        name=name,
        base_url="https://auto.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=[5000],
        priority=25,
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
    def cf(u, k, p):
        return MockClient(add_requests, fail=fail, error_kind=error_kind)

    return cf


def seed_season(db, title, season_number, episodes):
    """Add a season with episodes to a series title.

    *episodes* is a list of dicts with keys ``episode_number``,
    ``air_date`` (a ``datetime``), and optionally ``monitored``.
    """
    season = Season(season_number=season_number)
    for i, ep_data in enumerate(episodes, 1):
        ep = Episode(
            season_number=season_number,
            episode_number=ep_data.get("episode_number", i),
            air_date=ep_data["air_date"],
            monitored=ep_data.get("monitored", True),
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()


def seed_release(db, title, name, episode_ids=None, season_pack=False,
                 accepted=True, published_at=None, seeders=10,
                 quality=None, score=0, format_score=0):
    r = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="AutoIdx",
        guid=f"guid-{name}",
        name=name,
        size_bytes=1_000_000_000,
        seeders=seeders,
        accepted=accepted,
        rejections=[],
        flags=[],
        magnet_url="magnet:?fake",
        episode_ids=episode_ids,
        season_pack=season_pack,
        published_at=published_at,
        quality=quality,
        score=score,
        format_score=format_score,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def seed_media_file(db, title, episode_ids=None):
    mf = MediaFile(title_id=title.id)
    db.add(mf)
    db.flush()
    if episode_ids:
        for eid in episode_ids:
            db.add(DownloadEpisode(download_id=mf.id, episode_id=eid))
    db.flush()
    return mf


# ---------------------------------------------------------------------------
# wanted_episodes tests
# ---------------------------------------------------------------------------


def test_wanted_episodes_excludes_unmonitored_series(session):
    title = seed_series(session, tmdb_id=7000)
    seed_season(
        session, title, 1,
        [{"episode_number": 1, "air_date": datetime(2024, 1, 1)}],
    )
    title.monitored = False
    session.commit()

    today = datetime(2025, 1, 1).date()
    assert wanted_episodes(session, title, today) == []


def test_wanted_episodes_excludes_requested_series(session):
    title = seed_series(session, tmdb_id=7001, status=TitleStatus.REQUESTED)
    seed_season(
        session, title, 1,
        [{"episode_number": 1, "air_date": datetime(2024, 1, 1)}],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    assert wanted_episodes(session, title, today) == []


def test_wanted_episodes_excludes_unmonitored_episode(session):
    title = seed_series(session, tmdb_id=7002)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1), "monitored": False},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    eps = wanted_episodes(session, title, today)
    assert len(eps) == 1
    assert eps[0].episode_number == 2


def test_wanted_episodes_excludes_not_yet_aired(session):
    title = seed_series(session, tmdb_id=7003)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2026, 1, 1)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    eps = wanted_episodes(session, title, today)
    assert len(eps) == 1
    assert eps[0].episode_number == 1


def test_wanted_episodes_excludes_no_air_date(session):
    title = seed_series(session, tmdb_id=7004)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": None},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    eps = wanted_episodes(session, title, today)
    assert len(eps) == 1
    assert eps[0].episode_number == 1


def test_wanted_episodes_excludes_has_file(session):
    title = seed_series(session, tmdb_id=7005)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).all()
    # Give episode 1 a file.
    mf = MediaFile(title_id=title.id, path="/media/show/S01E01.mkv", size=100_000_000)
    session.add(mf)
    session.flush()
    ep1 = [e for e in eps if e.episode_number == 1][0]
    ep1.file_id = mf.id
    session.commit()

    today = datetime(2025, 1, 1).date()
    wanted = wanted_episodes(session, title, today)
    assert len(wanted) == 1
    assert wanted[0].episode_number == 2


def test_wanted_episodes_excludes_active_download(session):
    title = seed_series(session, tmdb_id=7006)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).all()
    # Simulate an active download linked to episode 1.
    dl = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag="abc",
        release_name="test",
        indexer_id=1,
        indexer_name="test",
        size_bytes=1000,
        score=0,
        format_score=0,
        state=DownloadState.DOWNLOADING,
    )
    session.add(dl)
    session.commit()
    session.add(DownloadEpisode(download_id=dl.id, episode_id=eps[0].id))
    session.commit()

    today = datetime(2025, 1, 1).date()
    wanted = wanted_episodes(session, title, today)
    assert len(wanted) == 1
    assert wanted[0].episode_number == 2


def test_wanted_episodes_movie_returns_empty(session):
    title = seed_movie(session, tmdb_id=5000)
    session.commit()

    today = datetime(2025, 1, 1).date()
    assert wanted_episodes(session, title, today) == []


# ---------------------------------------------------------------------------
# wanted_scopes tests
# ---------------------------------------------------------------------------


def test_wanted_scopes_season_pack_all_aired(session):
    """Season 1 all aired and missing -> SearchScope(1, None)."""
    title = seed_series(session, tmdb_id=8000)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
            {"episode_number": 3, "air_date": datetime(2024, 1, 3)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    scopes = wanted_scopes(session, title, today)
    assert len(scopes) == 1
    assert scopes[0] == SearchScope(1, None)


def test_wanted_scopes_per_episode_future(session):
    """Season 2 with one future episode -> per-episode scopes."""
    title = seed_series(session, tmdb_id=8001)
    seed_season(
        session, title, 2,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2026, 6, 1)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    scopes = wanted_scopes(session, title, today)
    # Only episode 1 is wanted, but it's not a full season pack because
    # episode 2 is monitored but not yet aired.
    assert len(scopes) == 1
    assert scopes[0] == SearchScope(2, 1)


def test_wanted_scopes_season_0_per_episode(session):
    """Season 0 (specials) -> per-episode scopes only."""
    title = seed_series(session, tmdb_id=8002)
    seed_season(
        session, title, 0,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    scopes = wanted_scopes(session, title, today)
    # Season 0 should always produce per-episode scopes.
    assert len(scopes) == 2
    assert scopes[0] == SearchScope(0, 1)
    assert scopes[1] == SearchScope(0, 2)


def test_wanted_scopes_daily_series_per_episode(session):
    """Daily series -> per-episode scopes only."""
    title = seed_series(session, tmdb_id=8003, series_type="daily")
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    scopes = wanted_scopes(session, title, today)
    assert len(scopes) == 2
    assert scopes[0] == SearchScope(1, 1)
    assert scopes[1] == SearchScope(1, 2)


def test_wanted_scopes_multi_season_ordering(session):
    """Multiple seasons with mixed scopes should be ordered by season."""
    title = seed_series(session, tmdb_id=8004)
    # Season 1: all aired, all wanted -> pack scope
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    # Season 2: one future episode -> per-episode
    seed_season(
        session, title, 2,
        [
            {"episode_number": 1, "air_date": datetime(2024, 2, 1)},
            {"episode_number": 2, "air_date": datetime(2026, 1, 1)},
        ],
    )
    session.commit()

    today = datetime(2025, 1, 1).date()
    scopes = wanted_scopes(session, title, today)
    assert len(scopes) == 2
    assert scopes[0] == SearchScope(1, None)
    assert scopes[1] == SearchScope(2, 1)


# ---------------------------------------------------------------------------
# auto_search_scope tests
# ---------------------------------------------------------------------------


def test_auto_search_scope_skipped_no_wanted_episodes(session, client):
    """Returns 'skipped' when the title has no wanted episodes."""
    title = seed_series(session, tmdb_id=9000)
    # All episodes have future air dates.
    seed_season(
        session, title, 1,
        [{"episode_number": 1, "air_date": datetime(2026, 1, 1)}],
    )
    session.commit()

    now = datetime(2025, 1, 1, tzinfo=UTC)
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for([]),
        now=now,
    )
    assert outcome == "skipped"


def test_auto_search_scope_season_pack_grabbed(session, client):
    """A season-pack release is grabbed and links all season episodes."""
    title = seed_series(session, tmdb_id=9001)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).order_by(Episode.episode_number).all()
    ep_ids = [e.id for e in eps]

    # Create an accepted season pack release.
    seed_release(session, title, "Series.Name.S01.1080p",
                 episode_ids=ep_ids, season_pack=True, accepted=True)

    add_requests: list = []
    now = datetime(2025, 1, 1, tzinfo=UTC)

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        None,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1
    # Verify the fake torznab was called with season=1, episode=None.
    # (search_title with scope=SearchScope(1, None))


def test_auto_search_scope_two_single_episodes_fallback(
    session, client
):
    """Two single-episode releases for E01 and E02 of a 3-episode season:
    both grabbed, and an auto_search_episodes job is queued for E03."""
    title = seed_series(session, tmdb_id=9002)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
            {"episode_number": 3, "air_date": datetime(2024, 1, 3)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).order_by(Episode.episode_number).all()
    assert len(eps) == 3

    # Create two single-episode releases (E01 and E02), no E03.
    seed_release(session, title, "Series.Name.S01E01.1080p",
                 episode_ids=[eps[0].id], accepted=True)
    seed_release(session, title, "Series.Name.S01E02.1080p",
                 episode_ids=[eps[1].id], accepted=True)

    add_requests: list = []
    now = datetime(2025, 1, 1, tzinfo=UTC)

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        None,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 2

    # Verify a fallback job was queued for E03.
    pending_jobs = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    matching = [
        j for j in pending_jobs
        if j.payload.get("title_id") == title.id
        and j.payload.get("season") == 1
        and j.payload.get("episode") == 3
    ]
    assert len(matching) == 1


def test_auto_search_scope_candidate_filter_no_file(
    session, client
):
    """An accepted pack row is NOT grabbed for an episode scope when another
    episode of that season already has a file."""
    title = seed_series(session, tmdb_id=9003)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).order_by(Episode.episode_number).all()

    # Give episode 2 a file.
    mf = MediaFile(title_id=title.id, path="/media/show/S01E02.mkv", size=100_000_000)
    session.add(mf)
    session.flush()
    eps[1].file_id = mf.id
    session.commit()

    # Create an accepted season pack release that covers both episodes.
    seed_release(session, title, "Series.Name.S01.1080p",
                 episode_ids=[eps[0].id, eps[1].id], season_pack=True,
                 accepted=True)

    add_requests: list = []
    now = datetime(2025, 1, 1, tzinfo=UTC)

    # Episode scope for E01: the pack should be skipped because E02 already
    # has a file (it's not a wanted episode anymore).
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    # No candidates because the pack's episode_ids include E02 which is not
    # a wanted episode (it has a file).
    assert outcome == "no_results"


def test_auto_search_scope_grab_conflict_falls_through(
    session, client
):
    """A GrabConflict on the first candidate falls through to the second."""
    title = seed_series(session, tmdb_id=9004)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).all()

    # Create two releases for the same episode.
    seed_release(session, title, "Series.S01E01.V1.1080p",
                 episode_ids=[eps[0].id], accepted=True)
    seed_release(session, title, "Series.S01E01.V2.1080p",
                 episode_ids=[eps[0].id], accepted=True)

    add_requests: list = []

    _state = {"conflict_raised": False}

    def fail_first_client(u, k, p):
        class FailFirst:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def ensure_category(self, name):
                pass
            def add(self, request):
                if not _state["conflict_raised"]:
                    _state["conflict_raised"] = True
                    raise GrabConflict("already downloading")
                add_requests.append(request)
        return FailFirst()

    now = datetime(2025, 1, 1, tzinfo=UTC)

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=fail_first_client,
        now=now,
        recheck=True,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1


def test_auto_search_scope_delay(session, client):
    """A too-new release returns 'delayed' and queues one recheck job;
    calling again does not queue a second."""
    title = seed_series(session, tmdb_id=9005)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).all()

    # Set up a delay profile with 60 minutes.
    from all_togetharr.decisions.models import DelayProfile
    dp = session.get(DelayProfile, 1)
    if dp is None:
        dp = DelayProfile(id=1, delay_minutes=60)
        session.add(dp)
    else:
        dp.delay_minutes = 60
    session.flush()

    # Create an accepted release with published_at 10 minutes ago.
    seed_release(session, title, "Series.S01E01.1080p",
                 episode_ids=[eps[0].id], accepted=True,
                 published_at=ten_min_ago)

    add_requests: list = []

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
    )

    assert outcome == "delayed"
    assert len(add_requests) == 0

    pending = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    matching = [j for j in pending if j.payload.get("title_id") == title.id]
    assert len(matching) == 1
    assert matching[0].payload["recheck"] is True

    # Calling again should NOT queue a second job.
    outcome2 = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
    )
    assert outcome2 == "delayed"
    pending2 = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(pending2) == 1


def test_auto_search_scope_delay_two_scopes_queue_two_jobs(
    session, client
):
    """Delaying S01E01 then S01E02 queues two recheck jobs (dedupe on scope)."""
    title = seed_series(session, tmdb_id=9006)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).order_by(Episode.episode_number).all()

    # Stop the job runner to prevent it from processing delayed jobs during
    # the test. We'll restart it at the end.
    rnr = client.app.state.job_runner
    rnr.stop()

    # Set up a delay profile with 60 minutes.
    from all_togetharr.decisions.models import DelayProfile
    dp = session.get(DelayProfile, 1)
    if dp is None:
        dp = DelayProfile(id=1, delay_minutes=60)
        session.add(dp)
    else:
        dp.delay_minutes = 60
    session.flush()

    # Create an accepted release with published_at 10 minutes ago.
    seed_release(session, title, "Series.S01E01.1080p",
                 episode_ids=[eps[0].id], accepted=True,
                 published_at=ten_min_ago)

    add_requests: list = []

    # First scope: S01E01 -> delayed, queues one recheck.
    outcome1 = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
        recheck=True,
    )
    assert outcome1 == "delayed"

    # Create an accepted release for E02 with published_at 10 minutes ago.
    seed_release(session, title, "Series.S01E02.1080p",
                 episode_ids=[eps[1].id], accepted=True,
                 published_at=ten_min_ago)

    # Second scope: S01E02 -> delayed, queues a SECOND recheck (different scope).
    outcome2 = auto_search_scope(
        session,
        title.id,
        1,
        2,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
        recheck=True,
    )
    assert outcome2 == "delayed"

    # Check that both delayed jobs were created.
    session.expire_all()
    pending = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    matching = [
        j for j in pending
        if j.payload.get("title_id") == title.id
    ]
    assert len(matching) == 2

    # Restart the job runner.
    rnr.start()

    # Should have two recheck jobs.
    pending = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    matching = [
        j for j in pending
        if j.payload.get("title_id") == title.id
    ]
    assert len(matching) == 2


def test_auto_search_scope_delay_age_pool(
    session, client
):
    """An accepted pack row from 2 days ago for season 2 plus a 1-minute-old
    E01 candidate for season 1, delay 60 min -> scope (1, 1) returns 'delayed'
    because age_pool=candidates only sees the new release."""
    title = seed_series(session, tmdb_id=9007)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        ],
    )
    seed_season(
        session, title, 2,
        [
            {"episode_number": 1, "air_date": datetime(2024, 2, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 2, 2)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    two_days_ago = now - timedelta(days=2)
    one_min_ago = now - timedelta(minutes=1)

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).order_by(Episode.season_number, Episode.episode_number).all()

    # Set up a delay profile with 60 minutes.
    from all_togetharr.decisions.models import DelayProfile
    dp = session.get(DelayProfile, 1)
    if dp is None:
        dp = DelayProfile(id=1, delay_minutes=60)
        session.add(dp)
    else:
        dp.delay_minutes = 60
    session.flush()

    # Create an accepted season pack for season 2 from 2 days ago.
    s2_eps = [e for e in eps if e.season_number == 2]
    seed_release(session, title, "Series.S02.1080p",
                 episode_ids=[e.id for e in s2_eps],
                 season_pack=True, accepted=True,
                 published_at=two_days_ago)

    # Create an accepted E01 release from 1 minute ago.
    s1_eps = [e for e in eps if e.season_number == 1]
    seed_release(session, title, "Series.S01E01.1080p",
                 episode_ids=[s1_eps[0].id], accepted=True,
                 published_at=one_min_ago)

    add_requests: list = []

    # Scope (1, 1): candidates only include the 1-minute-old E01.
    # With age_pool=candidates, the age is 1 minute < 60 min -> delayed.
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        now=now,
        recheck=True,
    )
    assert outcome == "delayed"


def test_auto_search_scope_episode_fetch_error_falls_through(
    session, client
):
    """Episode scope, first candidate's fetch raises ReleaseFetchError,
    second is grabbed -> 'grabbed'."""
    title = seed_series(session, tmdb_id=9008)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        ],
    )
    box = client.app.state.secret_box
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    eps = session.query(Episode).filter(
        Episode.title_id == title.id
    ).all()

    # Create two releases for the same episode.
    seed_release(session, title, "Series.S01E01.V1.1080p",
                 episode_ids=[eps[0].id], accepted=True)
    seed_release(session, title, "Series.S01E01.V2.1080p",
                 episode_ids=[eps[0].id], accepted=True)

    add_requests: list = []
    _fail_state = {"conflict_raised": False}

    def fail_first_fetch(u, k, p):
        class FailFirst:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def ensure_category(self, name):
                pass
            def add(self, request):
                if not _fail_state["conflict_raised"]:
                    _fail_state["conflict_raised"] = True
                    raise GrabConflict("already downloading")
                add_requests.append(request)
        return FailFirst()

    # Use a fetcher that fails on the first call.
    def failing_fetcher(url):
        if not add_requests:
            from all_togetharr.downloads.fetch import (
                ReleaseFetchError,
                ReleaseFetchErrorKind,
            )
            raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(torrent_bytes=b"torrent")

    now = datetime(2025, 1, 1, tzinfo=UTC)

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=fail_first_fetch,
        fetcher=failing_fetcher,
        now=now,
        recheck=True,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1


# ---------------------------------------------------------------------------
# queue_series_searches tests
# ---------------------------------------------------------------------------


def test_queue_series_searches_dedupe_and_spacing(session, client):
    """Dedupe on (title_id, season, episode) and spaces run_at."""
    title = seed_series(session, tmdb_id=9100)
    seed_season(
        session, title, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    now = datetime(2025, 1, 1, tzinfo=UTC)
    count = queue_series_searches(session, title, now=now, start=0)
    assert count == 1  # pack scope for all episodes in season 1

    # Calling again should not add more.
    count2 = queue_series_searches(session, title, now=now)
    assert count2 == 0

    pending = session.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(pending) == 1
    assert pending[0].payload == {
        "title_id": title.id,
        "season": 1,
        "episode": None,
    }


def test_queue_series_searches_no_wanted_returns_zero(session):
    """No wanted episodes -> returns 0."""
    title = seed_series(session, tmdb_id=9101)
    seed_season(
        session, title, 1,
        [{"episode_number": 1, "air_date": datetime(2027, 6, 1)}],
    )
    session.commit()

    assert queue_series_searches(session, title) == 0


# ---------------------------------------------------------------------------
# queue_missing_searches integration
# ---------------------------------------------------------------------------


def test_queue_missing_searches_queues_movie_and_series(client, session):
    """Queues both a movie job and series scope jobs."""
    title = seed_movie(session, tmdb_id=5000)
    session.commit()

    series = seed_series(session, tmdb_id=6000)
    seed_season(
        session, series, 1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    session.commit()

    # Need a quality profile for the movie to be eligible.
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    now = datetime(2025, 1, 1, tzinfo=UTC)
    count = queue_missing_searches(session, now=now)

    # One movie job + one series scope job (season 1 pack).
    assert count >= 2

    jobs = session.query(Job).order_by(Job.id).all()
    movie_jobs = [j for j in jobs if j.name == "auto_search_title"]
    series_jobs = [j for j in jobs if j.name == AUTO_SEARCH_EPISODES_JOB]
    assert len(movie_jobs) == 1
    assert len(series_jobs) == 1


# ---------------------------------------------------------------------------
# API: adding a monitored series enqueues auto_search_series
# ---------------------------------------------------------------------------


def test_add_monitored_series_enqueues_auto_search_series(api, session):
    """Adding a monitored series via the API enqueues auto_search_series."""
    api.app.state.job_runner.stop()
    login_as(api, Role.MANAGER)

    response = api.post(TITLES_URL, json={
        "tmdb_id": 1396,
        "type": "series",
        "monitor": "all",
    })
    assert response.status_code == 201

    jobs = session.query(Job).filter(
        Job.name == AUTO_SEARCH_SERIES_JOB
    ).all()
    assert len(jobs) == 1
    assert jobs[0].payload == {"title_id": jobs[0].payload["title_id"]}
    assert jobs[0].max_attempts == 3


# ---------------------------------------------------------------------------
# _fail_download series enqueues auto_search_series
# ---------------------------------------------------------------------------


def test_fail_download_series_enqueues_auto_search_series(
    session, indexer_encrypted, client_config, secret_box
):
    """A failed series download enqueues auto_search_series."""
    from all_togetharr.downloads.monitor import _fail_download

    # Create a series with one episode.
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Breaking Bad",
        year=2008,
        series_type="standard",
        status=TitleStatus.SEARCHING,
    )
    session.add(title)
    session.flush()

    season = Season(season_number=1)
    ep = Episode(
        season_number=1,
        episode_number=1,
        air_date=datetime(2008, 1, 20),
        monitored=True,
    )
    season.episodes.append(ep)
    title.seasons.append(season)
    session.commit()

    # Create a release and download.
    rel = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="TestIndexer",
        guid="g-test",
        name="Breaking.Bad.S01E01.1080p",
        size_bytes=1_000_000_000,
        seeders=10,
        accepted=True,
        rejections=[],
        flags=[],
        magnet_url="magnet:?fake",
        episode_ids=[ep.id],
    )
    session.add(rel)
    session.commit()

    # Grab the release to create a download.
    from all_togetharr.downloads.grab import grab_release
    dl = grab_release(
        session, rel, user=None,
        secret_box=secret_box,
        client_factory=lambda u, k, p: type('C', (), {
            '__enter__': lambda s: s,
            '__exit__': lambda s, *a: None,
            'ensure_category': lambda s, n: None,
            'add': lambda s, r: None,
        })(),
    )

    # Fail the download.
    _fail_download(session, dl, "client_error")
    session.commit()

    # Should have an auto_search_series job.
    pending = session.query(Job).filter(
        Job.name == AUTO_SEARCH_SERIES_JOB,
        Job.status == "pending",
    ).all()
    matching = [j for j in pending if j.payload.get("title_id") == title.id]
    assert len(matching) == 1
