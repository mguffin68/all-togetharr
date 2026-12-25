"""Task 33: Automatic search."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import (
    MediaFile,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.auto import (
    SEARCH_SPACING,
    auto_search_title,
    queue_missing_searches,
)
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
)
from all_togetharr.downloads.fetch import (
    FetchedRelease,
    ReleaseFetchError,
    ReleaseFetchErrorKind,
)
from all_togetharr.downloads.models import (
    BlocklistEntry,
    Download,
)
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.main import create_app
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
TITLES_URL = "/api/v1/titles"
MOVIE = {"tmdb_id": 603, "type": "movie"}
API_KEY = "auto-search-indexer-key-12345"


# ---------------------------------------------------------------------------
# TMDB fake (same fixtures as task 13)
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


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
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
        categories=[2000],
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


# ---------------------------------------------------------------------------
# Adding a movie approves it and enqueues the search
# ---------------------------------------------------------------------------


def test_manager_add_is_approved_and_enqueues_exactly_one_search(api, session):
    api.app.state.job_runner.stop()
    login_as(api, Role.MANAGER)

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "approved"
    title_id = body["id"]

    jobs = session.query(Job).filter(Job.name == "auto_search_title").all()
    assert len(jobs) == 1
    assert jobs[0].payload == {"title_id": title_id}
    assert jobs[0].max_attempts == 3
    assert jobs[0].status == JobStatus.PENDING


# ---------------------------------------------------------------------------
# auto_search_title: grabbing the top accepted release
# ---------------------------------------------------------------------------


def test_auto_search_grabs_top_accepted_release_with_seeder_tiebreak(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    releases = [
        make_release(
            "Auto.Hero.2024.1080p.WEB-DL.x264", "g-low-score",
            seeders=999, magnet="magnet:?xt=urn:btih:low",
        ),
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-tie-few-seeders",
            seeders=5, magnet="magnet:?xt=urn:btih:tie-few",
        ),
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-tie-many-seeders",
            seeders=50, magnet="magnet:?xt=urn:btih:tie-many",
        ),
    ]
    add_requests: list = []
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1

    download = session.query(Download).one()
    assert download.title_id == title.id
    assert download.release_guid == "g-tie-many-seeders"
    assert download.state == DownloadState.QUEUED
    assert download.grabbed_by_user_id is None

    stored_title = session.get(Title, title.id)
    assert stored_title.status is TitleStatus.DOWNLOADING

    event = session.query(HistoryEvent).one()
    assert event.type == "grabbed"
    assert event.payload["user_id"] is None
    assert event.payload["automatic"] is True
    assert event.payload["download_id"] == download.id


def test_auto_search_rejected_only_gives_no_results(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    releases = [
        make_release(
            "Auto.Hero.2024.CAM.x264", "g-cam",
            seeders=10, magnet="magnet:?xt=urn:btih:cam",
        ),
    ]
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for([]),
    )

    assert outcome == "no_results"
    assert session.query(Download).count() == 0


def test_auto_search_empty_result_gives_no_results(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
    )

    assert outcome == "no_results"
    assert session.query(Download).count() == 0


def test_auto_search_without_enabled_indexers_gives_no_results(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box, enabled=False)
    seed_client_config(session, box)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
    )

    assert outcome == "no_results"
    assert session.query(Download).count() == 0


# ---------------------------------------------------------------------------
# auto_search_title: blocklist, fallback, client errors
# ---------------------------------------------------------------------------


def test_blocklisted_top_release_is_skipped_and_next_is_grabbed(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.flush()

    blocked = make_release(
        "Auto.Hero.2024.2160p.WEB-DL.x264-BADGRP", "g-blocked",
        seeders=50, magnet="magnet:?xt=urn:btih:blocked",
    )
    second = make_release(
        "Auto.Hero.2024.2160p.WEB-DL.x264-GOODGRP", "g-second",
        seeders=10, magnet="magnet:?xt=urn:btih:second",
    )
    entry = BlocklistEntry(
        title_id=title.id,
        indexer_id=idx.id,
        release_guid=blocked.guid,
        release_name=blocked.title,
        reason="failed before",
    )
    session.add(entry)
    add_requests: list = []
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([blocked, second]),
        client_factory=client_factory_for(add_requests),
    )

    assert outcome == "grabbed"
    download = session.query(Download).one()
    assert download.release_guid == "g-second"
    blocked_row = session.query(Release).filter_by(guid="g-blocked").one()
    assert blocked_row.accepted is False
    assert [r["code"] for r in blocked_row.rejections] == ["blocklisted"]


def test_fetch_error_on_first_candidate_falls_back_to_second(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    releases = [
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-first",
            seeders=50, download_url="https://auto.example.com/dl/first",
        ),
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-second",
            seeders=10, download_url="https://auto.example.com/dl/second",
        ),
    ]
    add_requests: list = []
    session.commit()

    def fetcher(url):
        if url.endswith("/first"):
            raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
        return FetchedRelease(torrent_bytes=b"torrent-bytes")

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for(add_requests),
        fetcher=fetcher,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1
    download = session.query(Download).one()
    assert download.release_guid == "g-second"
    assert download.grabbed_by_user_id is None


def test_client_error_propagates(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    releases = [
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-first",
            seeders=10, magnet="magnet:?xt=urn:btih:first",
        ),
    ]
    session.commit()

    with pytest.raises(DownloadClientError):
        auto_search_title(
            session,
            title.id,
            secret_box=box,
            torznab_factory=factory_for(releases),
            client_factory=client_factory_for(
                [], fail=True, error_kind=DownloadClientErrorKind.UNREACHABLE
            ),
        )


# ---------------------------------------------------------------------------
# auto_search_title: skip conditions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("how", "title"),
    [
        ("unmonitored", lambda db: seed_movie(db, monitored=False, tmdb_id=5001)),
        ("requested", lambda db: seed_movie(db, status=TitleStatus.REQUESTED, tmdb_id=5002)),
    ],
)
def test_skip_conditions_without_file_or_download(client, session, how, title):
    t = title(session)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()
    FakeTorznab.calls = 0
    releases = [
        make_release(
            "Auto.Hero.2024.2160p.WEB-DL.x264", "g-x",
            seeders=10, magnet="magnet:?xt=urn:btih:x",
        ),
    ]

    outcome = auto_search_title(
        session,
        t.id,
        secret_box=box,
        torznab_factory=factory_for(releases),
        client_factory=client_factory_for([]),
    )

    assert outcome == "skipped"
    assert FakeTorznab.calls == 0
    assert session.query(Download).count() == 0


def test_skip_condition_when_title_has_a_file(client, session):
    t = seed_movie(session, tmdb_id=5003)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.add(MediaFile(title_id=t.id, path="/movies/hero.mkv", size=1))
    session.commit()
    FakeTorznab.calls = 0

    outcome = auto_search_title(
        session,
        t.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
    )

    assert outcome == "skipped"
    assert FakeTorznab.calls == 0


def test_skip_condition_when_title_has_active_download(client, session):
    t = seed_movie(session, tmdb_id=5004)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.add(
        Download(title_id=t.id, client_kind="qbittorrent", client_tag="at-1",
                 release_name="old", release_guid="g-old", indexer_id=1,
                 indexer_name="AutoIdx", size_bytes=1,
                 state=DownloadState.QUEUED)
    )
    session.commit()
    FakeTorznab.calls = 0

    outcome = auto_search_title(
        session,
        t.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
    )

    assert outcome == "skipped"
    assert FakeTorznab.calls == 0


# ---------------------------------------------------------------------------
# queue_missing_searches
# ---------------------------------------------------------------------------


def test_queue_missing_searches_spaces_jobs_out_and_skips_ineligible(client, session):
    t1 = seed_movie(session, name="One", tmdb_id=6001)
    t2 = seed_movie(session, name="Two", tmdb_id=6002)
    seed_movie(session, name="Unmonitored", monitored=False, tmdb_id=6003)
    seed_movie(session, name="Requested", status=TitleStatus.REQUESTED, tmdb_id=6004)
    t5 = seed_movie(session, name="HasFile", tmdb_id=6005)
    session.add(MediaFile(title_id=t5.id, path="/movies/has-file.mkv", size=1))
    now = datetime.now(UTC) + timedelta(hours=1)
    session.commit()

    queued = queue_missing_searches(session, now=now)

    assert queued == 2
    jobs = (
        session.query(Job)
        .filter(Job.name == "auto_search_title")
        .order_by(Job.run_at, Job.id)
        .all()
    )
    assert [j.payload["title_id"] for j in jobs] == [t1.id, t2.id]
    assert jobs[0].run_at == now
    assert jobs[1].run_at == now + SEARCH_SPACING
    assert SEARCH_SPACING == timedelta(seconds=30)


def test_queue_missing_searches_skips_titles_with_a_pending_job(client, session):
    t1 = seed_movie(session, name="One", tmdb_id=6011)
    t2 = seed_movie(session, name="Two", tmdb_id=6012)
    now = datetime.now(UTC) + timedelta(hours=1)
    session.add(Job(
        name="auto_search_title",
        payload={"title_id": t1.id},
        run_at=now,
        max_attempts=3,
        status=JobStatus.PENDING,
    ))
    session.commit()

    queued = queue_missing_searches(session, now=now)

    assert queued == 1
    jobs = session.query(Job).filter(Job.name == "auto_search_title").all()
    assert sorted(j.payload["title_id"] for j in jobs) == [t1.id, t2.id]
    assert sum(1 for j in jobs if j.status == JobStatus.PENDING) == 2


def test_queue_missing_searches_ignores_other_auto_search_payloads(client, session):
    seed_movie(session, name="One", tmdb_id=6021)
    now = datetime.now(UTC) + timedelta(hours=1)
    session.add(Job(
        name="auto_search_title",
        payload={"download_id": 99},
        run_at=now,
        max_attempts=3,
        status=JobStatus.PENDING,
    ))
    session.commit()

    queued = queue_missing_searches(session, now=now)

    assert queued == 1


# ---------------------------------------------------------------------------
# create_app registration
# ---------------------------------------------------------------------------


def test_create_app_registers_both_handlers_and_the_six_hour_schedule(settings):
    app = create_app(settings)
    runner = app.state.job_runner

    assert "auto_search_title" in runner._handlers
    assert "auto_search_missing" in runner._handlers
    schedule = runner._schedules["auto_search_missing"]
    assert schedule.interval == timedelta(hours=6)
    assert schedule.max_attempts == 1


# ---------------------------------------------------------------------------
# Manual grabs are unchanged
# ---------------------------------------------------------------------------


def test_manual_grab_records_the_user_with_automatic_false(client, session):
    login_as(client, Role.MANAGER)
    user = session.query(User).one()

    box = client.app.state.secret_box
    with client.app.state.session_factory() as db:
        title = Title(
            type=TitleType.MOVIE, tmdb_id=7000, name="Manual Movie",
            year=2024, status=TitleStatus.SEARCHING,
        )
        db.add(title)
        db.flush()
        seed_profile(db, title)
        seed_indexer(db, box)
        seed_client_config(db, box)
        release = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="AutoIdx",
            guid="g-manual",
            name="Manual.Movie.2024.2160p.WEB-DL.x264",
            size_bytes=1_000_000,
            seeders=10,
            magnet_url="magnet:?xt=urn:btih:manual",
            quality="WEBDL-2160p",
            accepted=True,
            rejections=[],
        )
        db.add(release)
        db.commit()
        title_id = title.id
        release_id = release.id

    from all_togetharr.downloads.routes import (
        get_download_client_factory,
        get_release_fetcher,
    )
    add_requests: list = []
    client.app.dependency_overrides[get_download_client_factory] = (
        lambda: client_factory_for(add_requests)
    )
    client.app.dependency_overrides[get_release_fetcher] = (
        lambda: (lambda url: FetchedRelease(magnet=url))
    )

    response = client.post(f"/api/v1/releases/{release_id}/grab")

    client.app.dependency_overrides.clear()

    assert response.status_code == 201
    download = session.query(Download).one()
    assert download.title_id == title_id
    assert download.grabbed_by_user_id == user.id

    event = session.query(HistoryEvent).one()
    assert event.type == "grabbed"
    assert event.payload["user_id"] == user.id
    assert event.payload["automatic"] is False
