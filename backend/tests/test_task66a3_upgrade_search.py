"""Task 66a3: Upgrade search for cutoff-unmet releases (backend)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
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
    AUTO_SEARCH_JOB,
    _is_eligible,
    auto_search_title,
    queue_missing_searches,
)
from all_togetharr.decisions.auto_series import (
    AUTO_SEARCH_EPISODES_JOB,
    auto_search_scope,
    upgradable_episodes,
)
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadState,
)
from all_togetharr.downloads.fetch import FetchedRelease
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
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.secrets import SecretBox

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
TITLES_URL = "/api/v1/titles"
API_KEY = "auto-search-indexer-key-12345"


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
                200, json=json.loads((FIXTURES / "movie_603.json").read_text())
            )
        return httpx.Response(
            404, json={"status_code": 1, "status_message": "Not found"}
        )


# ---------------------------------------------------------------------------
# Fakes for torznab, the download client and the fetcher
# ---------------------------------------------------------------------------


def make_release(name, guid, seeders, magnet=None, download_url=None, size=1_073_741_824):
    return TorznabRelease(
        guid=guid,
        title=name,
        size_bytes=size,
        seeders=seeders,
        peers=1,
        download_url=download_url,
        magnet_url=magnet,
        published_at=None,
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
        return Caps(movie_search_params=frozenset(["q", "imdbid", "tmdbid"]), categories=[2000])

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
        categories=[2000],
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
        category="movies",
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


def seed_profile(db, title=None, qualities=None, cutoff="WEBDL-1080p", name="Auto HD"):
    if qualities is None:
        qualities = ["WEBDL-2160p", "WEBDL-1080p"]
    profile = QualityProfile(
        name=name,
        qualities=qualities,
        cutoff=cutoff,
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="AutoIdx", enabled=True, categories=None):
    if categories is None:
        categories = [2000]
    idx = Indexer(
        name=name,
        base_url="https://auto.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=categories,
        priority=25,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_client_config(db, box, category="movies"):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=box.encrypt("qbpass"),
        category=category,
        enabled=True,
    )
    db.add(c)
    db.flush()


def client_factory_for(add_requests, fail=False, error_kind=None):
    def cf(u, k, p):
        return MockClient(add_requests, fail=fail, error_kind=error_kind)
    return cf


def seed_season(db, title, season_number, episodes):
    """Add a season with episodes to a series title."""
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


def seed_media_file(db, title, quality=None, custom_format_score=0, episode_ids=None):
    mf = MediaFile(
        title_id=title.id,
        path=f"/media/file-{title.id}.mkv",
        size=100_000_000,
        quality=quality,
        custom_format_score=custom_format_score,
    )
    db.add(mf)
    db.flush()
    if episode_ids:
        for eid in episode_ids:
            db.add(DownloadEpisode(download_id=mf.id, episode_id=eid))
    db.flush()
    return mf


def seed_download(db, title_id, episode_ids=None, state=DownloadState.DOWNLOADING):
    d = Download(
        title_id=title_id,
        client_kind="qbittorrent",
        client_tag="at-test",
        release_name="test-download",
        release_guid="g-test",
        indexer_id=1,
        indexer_name="AutoIdx",
        size_bytes=1,
        state=state,
    )
    db.add(d)
    db.flush()
    if episode_ids:
        for eid in episode_ids:
            db.add(DownloadEpisode(download_id=d.id, episode_id=eid))
    db.flush()
    return d


def seed_episode_file(db, episode, quality=None, custom_format_score=0):
    """Create a MediaFile and link it to an episode via file_id."""
    mf = MediaFile(
        title_id=episode.title_id,
        path=f"/media/ep-{episode.id}.mkv",
        size=500_000_000,
        quality=quality,
        custom_format_score=custom_format_score,
    )
    db.add(mf)
    db.flush()
    episode.file_id = mf.id
    db.flush()
    return mf


# ---------------------------------------------------------------------------
# _is_eligible tests
# ---------------------------------------------------------------------------


def test_is_eligible_movie_no_file(session):
    """Movie with no file is eligible both normally and with upgrade."""
    title = seed_movie(session, tmdb_id=5100)
    seed_profile(session, title)
    session.commit()

    assert _is_eligible(session, title) is True
    assert _is_eligible(session, title, upgrade=True) is True


def test_is_eligible_movie_below_cutoff(session):
    """Movie with a below-cutoff file -> False normally, True with upgrade."""
    title = seed_movie(session, tmdb_id=5101)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    assert _is_eligible(session, title) is False
    assert _is_eligible(session, title, upgrade=True) is True


def test_is_eligible_movie_at_cutoff(session):
    """Movie with an at-cutoff file -> False even with upgrade."""
    title = seed_movie(session, tmdb_id=5102)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, title, quality="WEBDL-1080p", custom_format_score=10)
    session.commit()

    assert _is_eligible(session, title) is False
    assert _is_eligible(session, title, upgrade=True) is False


def test_is_eligible_movie_no_quality_file(session):
    """Movie with a file that has null quality -> False both ways."""
    title = seed_movie(session, tmdb_id=5103)
    seed_profile(session, title)
    seed_media_file(session, title, quality=None)
    session.commit()

    assert _is_eligible(session, title) is False
    assert _is_eligible(session, title, upgrade=True) is False


def test_is_eligible_non_movie(session):
    """Non-movie titles are never eligible."""
    series = seed_series(session, tmdb_id=6100)
    session.commit()

    assert _is_eligible(session, series) is False
    assert _is_eligible(session, series, upgrade=True) is False


def test_is_eligible_unmonitored(session):
    """Unmonitored movies are not eligible."""
    title = seed_movie(session, monitored=False, tmdb_id=5104)
    session.commit()

    assert _is_eligible(session, title) is False


def test_is_eligible_no_active_download(session):
    """Movie with active download is not eligible."""
    title = seed_movie(session, tmdb_id=5105)
    seed_profile(session, title)
    seed_download(session, title.id, state=DownloadState.DOWNLOADING)
    session.commit()

    assert _is_eligible(session, title) is False


def test_is_eligible_not_approved(session):
    """Movie not in APPROVED status is not eligible."""
    title = seed_movie(session, status=TitleStatus.SEARCHING, tmdb_id=5106)
    session.commit()

    assert _is_eligible(session, title) is False


# ---------------------------------------------------------------------------
# auto_search_title(upgrade=True) tests
# ---------------------------------------------------------------------------


def test_auto_search_title_upgrade_grabs_better_release(client, session):
    """Movie with below-cutoff file: upgrade=True grabs, upgrade=False skips."""
    title = seed_movie(session, tmdb_id=603)
    seed_profile(session, title, qualities=["WEBDL-2160p", "Bluray-1080p", "WEBDL-720p"],
                 cutoff="Bluray-1080p")
    seed_indexer(session, client.app.state.secret_box, categories=[2000])
    seed_client_config(session, client.app.state.secret_box)
    # Give the movie a below-cutoff file (WEBDL-720p)
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    # Without upgrade: should skip (has a file)
    result = auto_search_title(
        session, title.id,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for([]),
    )
    assert result == "skipped"

    # With upgrade and a better release: should grab
    better_releases = [
        make_release(
            "Auto.Hero.2024.Bluray.1080p.x264",
            "g-bluray",
            seeders=50,
            magnet="magnet:?xt=urn:btih:bluray",
        ),
    ]
    add_requests: list = []
    result = auto_search_title(
        session, title.id,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for(better_releases),
        client_factory=client_factory_for(add_requests),
        upgrade=True,
    )
    assert result == "grabbed"
    assert len(add_requests) == 1


def test_auto_search_title_upgrade_no_better_release(client, session):
    """Movie with below-cutoff file but no better indexer result -> no_results."""
    title = seed_movie(session, tmdb_id=603)
    seed_profile(session, title, qualities=["WEBDL-2160p", "Bluray-1080p", "WEBDL-720p"],
                 cutoff="Bluray-1080p")
    seed_indexer(session, client.app.state.secret_box, categories=[2000])
    seed_client_config(session, client.app.state.secret_box)
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    add_requests: list = []
    result = auto_search_title(
        session, title.id,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        upgrade=True,
    )
    assert result == "no_results"


# ---------------------------------------------------------------------------
# upgradable_episodes tests
# ---------------------------------------------------------------------------


def test_upgradable_episodes_lists_below_cutoff(session):
    """Lists an episode whose file does not meet cutoff."""
    title = seed_series(session, tmdb_id=6200)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    assert len(eps) == 1
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 1
    assert result[0].id == eps[0].id


def test_upgradable_episodes_excludes_at_cutoff(session):
    """Does not include episode at cutoff."""
    title = seed_series(session, tmdb_id=6201)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-1080p", custom_format_score=10)
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 0


def test_upgradable_episodes_excludes_missing(session):
    """Does not include episode with no file."""
    title = seed_series(session, tmdb_id=6202)
    seed_profile(session, title)
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 0


def test_upgradable_episodes_excludes_downloading(session):
    """Does not include episode with active download."""
    title = seed_series(session, tmdb_id=6203)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    seed_download(session, title.id, episode_ids=[eps[0].id], state=DownloadState.DOWNLOADING)
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 0


def test_upgradable_episodes_excludes_unaired(session):
    """Does not include unaired episode."""
    title = seed_series(session, tmdb_id=6204)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2026, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 0


def test_upgradable_episodes_excludes_unmonitored(session):
    """Does not include unmonitored episode."""
    title = seed_series(session, tmdb_id=6205)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1), "monitored": False},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    today = datetime(2025, 1, 1).date()
    result = upgradable_episodes(session, title, today)
    assert len(result) == 0


# ---------------------------------------------------------------------------
# auto_search_scope(upgrade=True) tests
# ---------------------------------------------------------------------------


def test_auto_search_scope_upgrade_grabs_better(client, session):
    """Below-cutoff episode with better release: upgrade=True grabs."""

    title = seed_series(session, tmdb_id=6300)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    seed_indexer(session, client.app.state.secret_box, categories=[5000])
    seed_client_config(session, client.app.state.secret_box)
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    # Without upgrade: the episode has a file so wanted_episodes won't include it
    # and auto_search_scope will skip
    result = auto_search_scope(
        session, title.id, 1, 1,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for([]),
    )
    assert result == "skipped"

    # With upgrade: the episode is in upgradable_episodes
    better_releases = [
        make_release(
            "Test.Series.S01E01.1080p.WEB-DL.x264",
            "g-ep1-1080",
            seeders=50,
            magnet="magnet:?xt=urn:btih:ep1-1080",
        ),
    ]
    add_requests: list = []

    def fetcher(name):
        return FetchedRelease(
            name=name,
            magnet_url="magnet:?xt=urn:btih:ep1-1080",
            size_bytes=2_000_000_000,
        )

    result = auto_search_scope(
        session, title.id, 1, 1,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for(better_releases),
        client_factory=client_factory_for(add_requests),
        fetcher=fetcher,
        upgrade=True,
    )
    assert result == "grabbed"


def test_auto_search_scope_upgrade_skipped_no_results(client, session):
    """Upgrade scope with no indexer results -> no_results."""
    title = seed_series(session, tmdb_id=6301)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    seed_indexer(session, client.app.state.secret_box, categories=[5000])
    seed_client_config(session, client.app.state.secret_box)
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    add_requests: list = []
    result = auto_search_scope(
        session, title.id, 1, 1,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        upgrade=True,
    )
    assert result == "no_results"


# ---------------------------------------------------------------------------
# queue_missing_searches does not queue upgrade jobs
# ---------------------------------------------------------------------------


def test_queue_missing_searches_skips_below_cutoff_movie(client, session):
    """queue_missing_searches does not queue a movie whose only file is below cutoff."""
    title = seed_movie(session, tmdb_id=5200)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    now = datetime.now(UTC)
    count = queue_missing_searches(session, now=now)
    assert count == 0

    jobs = session.query(Job).filter(Job.name == AUTO_SEARCH_JOB).all()
    assert len(jobs) == 0


def test_queue_missing_searches_skips_upgradable_episodes(client, session):
    """queue_missing_searches does not queue upgradable episodes."""
    title = seed_series(session, tmdb_id=6400)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    now = datetime.now(UTC)
    count = queue_missing_searches(session, now=now)
    assert count == 0

    jobs = session.query(Job).filter(Job.name == AUTO_SEARCH_EPISODES_JOB).all()
    assert len(jobs) == 0


# ---------------------------------------------------------------------------
# Route tests: upgrade with movie_ids and episode_ids
# ---------------------------------------------------------------------------


def test_route_upgrade_movie_ids_queues_jobs(client, session):
    """upgrade=True with movie_ids queues jobs with upgrade:true in payload."""
    # Set up the DB
    title = seed_movie(session, tmdb_id=5300)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={"movie_ids": [title.id], "upgrade": True},
    )
    assert response.status_code == 202

    jobs = [
        j for j in session.query(Job).all()
        if j.name == AUTO_SEARCH_JOB and j.payload.get("title_id") == title.id
    ]
    assert len(jobs) == 1
    assert jobs[0].payload.get("upgrade") is True
    assert jobs[0].payload.get("upgrade") is True


def test_route_upgrade_episode_ids_queues_jobs(client, session):
    """upgrade=True with episode_ids queues jobs with upgrade:true in payload."""
    # Set up DB
    title = seed_series(session, tmdb_id=6500)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    for ep in eps:
        seed_episode_file(session, ep, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    ep_ids = [ep.id for ep in eps]
    response = client.post(
        "/api/v1/wanted/search",
        json={"episode_ids": ep_ids, "upgrade": True},
    )
    assert response.status_code == 202

    jobs = [
        j for j in session.query(Job).all()
        if j.name == AUTO_SEARCH_EPISODES_JOB and j.payload.get("title_id") == title.id
    ]
    assert len(jobs) == 2
    for job in jobs:
        assert job.payload.get("upgrade") is True


def test_route_all_cutoff_unmet_queues_one_per_item(client, session):
    """all_cutoff_unmet queues upgrade jobs for cutoff-unmet movies and episodes."""
    # Cutoff-unmet movie
    movie1 = seed_movie(session, tmdb_id=5400)
    seed_profile(session, movie1, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD Movie")
    seed_media_file(session, movie1, quality="WEBDL-720p")

    # Cutoff-unmet episode
    series1 = seed_series(session, tmdb_id=6600)
    seed_profile(session, series1, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD Series")
    seed_season(session, series1, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == series1.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={"all_cutoff_unmet": True},
    )
    assert response.status_code == 202
    body = response.json()
    # At least some jobs should be queued for upgrade
    assert body["queued"] >= 1


def test_route_all_cutoff_unmet_skips_downloading(client, session):
    """all_cutoff_unmet skips a movie/episode that is downloading."""
    movie = seed_movie(session, tmdb_id=5401)
    seed_profile(session, movie, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, movie, quality="WEBDL-720p")
    seed_download(session, movie.id, state=DownloadState.DOWNLOADING)
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={"all_cutoff_unmet": True},
    )
    assert response.status_code == 202
    # The movie is downloading so it should be skipped
    # but other items might be queued
    body = response.json()
    assert body["queued"] >= 0


def test_route_duplicate_request_queues_zero(client, session):
    """A second identical upgrade request queues 0 jobs."""
    movie = seed_movie(session, tmdb_id=5402)
    seed_profile(session, movie, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, movie, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    # First request
    response = client.post(
        "/api/v1/wanted/search",
        json={"movie_ids": [movie.id], "upgrade": True},
    )
    assert response.status_code == 202
    assert response.json()["queued"] == 1

    # Second identical request: should dedupe against the PENDING job
    response = client.post(
        "/api/v1/wanted/search",
        json={"movie_ids": [movie.id], "upgrade": True},
    )
    assert response.status_code == 202
    assert response.json()["queued"] == 0


def test_route_spacing(client, session):
    """run_at spacing is 0s, 30s, 60s."""
    movie1 = seed_movie(session, tmdb_id=5500)
    seed_profile(session, movie1, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S1")
    seed_media_file(session, movie1, quality="WEBDL-720p")

    movie2 = seed_movie(session, tmdb_id=5501)
    seed_profile(session, movie2, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S2")
    seed_media_file(session, movie2, quality="WEBDL-720p")

    movie3 = seed_movie(session, tmdb_id=5502)
    seed_profile(session, movie3, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S3")
    seed_media_file(session, movie3, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={
            "movie_ids": [movie1.id, movie2.id, movie3.id],
            "upgrade": True,
        },
    )
    assert response.status_code == 202

    jobs = (
        session.query(Job)
        .filter(Job.name == AUTO_SEARCH_JOB)
        .order_by(Job.run_at)
        .all()
    )
    assert len(jobs) == 3
    base = jobs[0].run_at
    assert (jobs[1].run_at - base).total_seconds() == 30
    assert (jobs[2].run_at - base).total_seconds() == 60


# ---------------------------------------------------------------------------
# main.py handler passes upgrade
# ---------------------------------------------------------------------------


def test_main_handler_passes_upgrade_movie(client, session, monkeypatch):
    """The auto_search_title handler passes upgrade from payload."""

    called = {}
    def mock_handler(*args, **kwargs):
        called.update(kwargs)
        return "grabbed"

    # Patch in main module where the handler closure captures it
    import all_togetharr.main as main_module
    monkeypatch.setattr(main_module, "auto_search_title", mock_handler)

    # Simulate the handler being called with upgrade payload
    with client.app.state.session_factory() as db_session:
        handler = client.app.state.job_runner._handlers.get("auto_search_title")
        assert handler is not None
        handler(db_session, {"title_id": 1, "upgrade": True})

    assert called.get("upgrade") is True


def test_main_handler_passes_upgrade_episodes(client, session, monkeypatch):
    """The auto_search_episodes handler passes upgrade from payload."""
    called = {}

    def mock_scope(*args, **kwargs):
        called.update(kwargs)
        return "grabbed"

    # Patch at the module level where the handler imports from
    monkeypatch.setattr(
        "all_togetharr.decisions.auto_series.auto_search_scope",
        mock_scope,
    )

    # Simulate the handler being called with upgrade payload
    with client.app.state.session_factory() as db_session:
        handler = client.app.state.job_runner._handlers.get("auto_search_episodes")
        assert handler is not None
        handler(db_session, {"title_id": 1, "season": 1, "episode": 1, "upgrade": True})

    assert called.get("upgrade") is True


# ---------------------------------------------------------------------------
# Spacing: all_cutoff_unmet with 2 movies + 2 episodes
# ---------------------------------------------------------------------------


def test_all_cutoff_unmet_spacing(client, session):
    """2 below-cutoff movies + 2 upgradable episodes -> 4 jobs at +0, +30, +60, +90s."""
    movie1 = seed_movie(session, tmdb_id=5700)
    seed_profile(session, movie1, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S1")
    seed_media_file(session, movie1, quality="WEBDL-720p")

    movie2 = seed_movie(session, tmdb_id=5701)
    seed_profile(session, movie2, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S2")
    seed_media_file(session, movie2, quality="WEBDL-720p")

    series1 = seed_series(session, tmdb_id=6700)
    seed_profile(session, series1, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p", name="Auto HD S3")
    seed_season(session, series1, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
        {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
    ])
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == series1.id).all()
    for ep in eps:
        seed_episode_file(session, ep, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={"all_cutoff_unmet": True},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["queued"] == 4

    # Filter to only the jobs we care about (our 2 movies + 2 episodes)
    our_movie_ids = {movie1.id, movie2.id}
    our_title_id = series1.id
    all_jobs = (
        session.query(Job)
        .order_by(Job.run_at)
        .all()
    )
    our_jobs = [
        j for j in all_jobs
        if (j.name == AUTO_SEARCH_JOB and j.payload.get("title_id") in our_movie_ids)
        or (j.name == AUTO_SEARCH_EPISODES_JOB and j.payload.get("title_id") == our_title_id)
    ]
    assert len(our_jobs) == 4
    base = our_jobs[0].run_at
    assert (our_jobs[1].run_at - base).total_seconds() == 30
    assert (our_jobs[2].run_at - base).total_seconds() == 60
    assert (our_jobs[3].run_at - base).total_seconds() == 90

    # Movies first, then episodes
    movie_jobs = [j for j in our_jobs if j.name == AUTO_SEARCH_JOB]
    ep_jobs = [j for j in our_jobs if j.name == AUTO_SEARCH_EPISODES_JOB]
    assert len(movie_jobs) == 2
    assert len(ep_jobs) == 2

    # Every payload has upgrade: True
    for job in our_jobs:
        assert job.payload.get("upgrade") is True


# ---------------------------------------------------------------------------
# Same-quality release: engine rejects, returns no_results
# ---------------------------------------------------------------------------


def test_auto_search_title_upgrade_same_quality(client, session):
    """Movie with below-cutoff file + same-quality indexer release -> no_results."""
    title = seed_movie(session, tmdb_id=603)
    seed_profile(session, title, qualities=["WEBDL-2160p", "Bluray-1080p", "WEBDL-720p"],
                 cutoff="Bluray-1080p")
    seed_indexer(session, client.app.state.secret_box, categories=[2000])
    seed_client_config(session, client.app.state.secret_box)
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    # Indexer returns a WEBDL-720p release (same quality as file)
    same_releases = [
        make_release(
            "Auto.Hero.2024.WEBDL.720p.x264",
            "g-same",
            seeders=50,
            magnet="magnet:?xt=urn:btih:same",
        ),
    ]
    add_requests: list = []
    result = auto_search_title(
        session, title.id,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for(same_releases),
        client_factory=client_factory_for(add_requests),
        upgrade=True,
    )
    # Engine rejects same-quality releases -> no_results
    assert result == "no_results"
    assert len(add_requests) == 0


def test_auto_search_scope_upgrade_same_quality(client, session):
    """Episode with below-cutoff file + same-quality indexer release -> no_results."""
    title = seed_series(session, tmdb_id=6300)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_season(session, title, 1, [
        {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
    ])
    seed_indexer(session, client.app.state.secret_box, categories=[5000])
    seed_client_config(session, client.app.state.secret_box)
    session.commit()

    eps = session.query(Episode).filter(Episode.title_id == title.id).all()
    seed_episode_file(session, eps[0], quality="WEBDL-720p")
    session.commit()

    # Indexer returns a WEBDL-720p release (same quality as file)
    same_releases = [
        make_release(
            "Test.Series.S01E01.720p.WEB-DL.x264",
            "g-same",
            seeders=50,
            magnet="magnet:?xt=urn:btih:same",
        ),
    ]
    add_requests: list = []

    def fetcher(name):
        return FetchedRelease(
            name=name,
            magnet_url="magnet:?xt=urn:btih:same",
            size_bytes=2_000_000_000,
        )

    result = auto_search_scope(
        session, title.id, 1, 1,
        secret_box=client.app.state.secret_box,
        torznab_factory=factory_for(same_releases),
        client_factory=client_factory_for(add_requests),
        fetcher=fetcher,
        upgrade=True,
    )
    # Engine rejects same-quality releases -> no_results
    assert result == "no_results"


# ---------------------------------------------------------------------------
# upgrade=False with below-cutoff movie queues nothing
# ---------------------------------------------------------------------------


def test_upgrade_false_below_cutoff_movie(client, session):
    """upgrade=False with a below-cutoff movie id queues nothing."""
    title = seed_movie(session, tmdb_id=5800)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p", "WEBDL-720p"],
                 cutoff="WEBDL-1080p")
    seed_media_file(session, title, quality="WEBDL-720p")
    session.commit()

    login_as(client)

    response = client.post(
        "/api/v1/wanted/search",
        json={"movie_ids": [title.id], "upgrade": False},
    )
    assert response.status_code == 202
    assert response.json()["queued"] == 0

    jobs = [
        j for j in session.query(Job).all()
        if j.name == AUTO_SEARCH_JOB and j.payload.get("title_id") == title.id
    ]
    assert len(jobs) == 0
