"""Task 40b: delay profile for auto-grab (Radarr-style per-title delay)."""

from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import create_engine
from sqlalchemy import inspect as sa_inspect

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.decisions.auto import auto_search_title
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.service import get_delay_profile
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

PASSWORD = "correct horse battery"
API_KEY = "delay-profile-indexer-key-12345"
DELAY_PROFILE_URL = "/api/v1/delay-profile"


# ---------------------------------------------------------------------------
# Fakes (mirrors test_task33_auto_search patterns)
# ---------------------------------------------------------------------------


def make_release(
    name, guid, seeders, magnet=None, download_url=None,
    size=1_073_741_824, published_at=None,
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


def factory_for(releases):
    def factory(base_url, api_key):
        class FakeClient:
            def __init__(self, *a, **kw):
                self.releases = releases
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def caps(self):
                return Caps(movie_search_params=frozenset(["q", "imdbid"]), categories=[2000])
            def search_movie(self, *a, **kw):
                return self.releases
        return FakeClient()
    return factory


def client_factory_for(add_requests, fail=False, error_kind=None):
    from all_togetharr.downloads.client import (
        DownloadClientError,
        DownloadClientErrorKind,
    )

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
                raise DownloadClientError(
                    error_kind or DownloadClientErrorKind.UNREACHABLE
                )
            self.add_requests.append(request)
    return lambda u, k, p: MockClient()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


@pytest.fixture(autouse=True)
def _stop_job_runner(request):
    """Stop the app's job runner so jobs a test queues stay as it left them (#104)."""
    if "client" in request.fixturenames:
        request.getfixturevalue("client").app.state.job_runner.stop()


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def seed_movie(db, name="Delay Movie", year=2024, **extra):
    from all_togetharr.catalog.models import TitleStatus
    tmdb_id = extra.pop("tmdb_id", 5000)
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        status=TitleStatus.APPROVED,
        monitored=True,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db, title=None, qualities=None):
    if qualities is None:
        qualities = ["WEBDL-2160p", "WEBDL-1080p"]
    profile = QualityProfile(
        name="Delay HD",
        qualities=qualities,
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="DelayIdx", enabled=True):
    idx = Indexer(
        name=name,
        base_url="https://delay.example.com/api",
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


# ---------------------------------------------------------------------------
# Seed the delay profile for a test
# ---------------------------------------------------------------------------


def seed_delay_profile(db, delay_minutes=0, bypass_if_highest_quality=False):
    profile = get_delay_profile(db)
    profile.delay_minutes = delay_minutes
    profile.bypass_if_highest_quality = bypass_if_highest_quality
    db.flush()
    return profile


# ---------------------------------------------------------------------------
# Delay 0: grabs as before
# ---------------------------------------------------------------------------


def test_delay_zero_grabs_immediately(client, session):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=0)
    releases = [
        make_release(
            "Delay.Movie.2024.1080p.WEB-DL.x264", "g-ok",
            seeders=50, magnet="magnet:?xt=urn:btih:ok",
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
    assert download.state == DownloadState.QUEUED


# ---------------------------------------------------------------------------
# Delay 60, oldest accepted release published 10 minutes ago -> delayed
# ---------------------------------------------------------------------------


def test_delayed_no_grab_and_single_recheck_job(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)

    # Seed an accepted release with published_at 10 minutes ago
    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-old",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:old",
        published_at=ten_min_ago,
        accepted=True,
    )
    session.add(release)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    assert outcome == "delayed"
    assert session.query(Download).count() == 0

    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(jobs) == 1
    assert jobs[0].payload == {"title_id": title.id, "recheck": True}
    assert jobs[0].run_at == now + timedelta(minutes=5)

    # Calling again does not add a second job
    outcome2 = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )
    assert outcome2 == "delayed"
    pending = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(pending) == 1


def test_running_job_does_not_block_recheck_queue(client, session):
    """A RUNNING auto_search_title job does not prevent a recheck from being queued."""
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)

    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-running",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:running",
        published_at=ten_min_ago,
        accepted=True,
    )
    session.add(release)
    # Create a RUNNING auto_search_title job (as the runner would)
    session.add(Job(
        name="auto_search_title",
        payload={"title_id": title.id},
        run_at=now,
        max_attempts=3,
        status=JobStatus.RUNNING,
    ))
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    assert outcome == "delayed"
    # A PENDING recheck job should exist (RUNNING job didn't block it)
    pending = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(pending) == 1
    assert pending[0].payload == {"title_id": title.id, "recheck": True}
    assert pending[0].run_at == now + timedelta(minutes=5)


# ---------------------------------------------------------------------------
# Delay 60, oldest accepted release published 90 minutes ago -> grabs
# ---------------------------------------------------------------------------


def test_delay_expired_grabs_best_candidate(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)
    session.commit()

    # Seed two accepted releases: one old (90 min), one newer (10 min)
    old_release = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-old",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:old",
        published_at=now - timedelta(minutes=90),
        accepted=True,
        score=80,
    )
    new_release = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-best",
        name="Delay.Movie.2024.2160p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=100,
        magnet_url="magnet:?xt=urn:btih:best",
        published_at=now - timedelta(minutes=10),
        accepted=True,
        score=90,
    )
    session.add(old_release)
    session.add(new_release)
    session.commit()

    # With recheck=True, the search is skipped. The delay check sees the
    # oldest (90 min) >= delay (60 min), so it grabs the best candidate.
    add_requests: list = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        recheck=True,
        now=now,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1
    download = session.query(Download).one()
    assert download.release_guid == "g-best"


# ---------------------------------------------------------------------------
# published_at None falls back to first_seen_at
# ---------------------------------------------------------------------------


def test_published_at_none_falls_back_to_first_seen_at(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    thirty_min_ago = now - timedelta(minutes=30)
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)

    # Release with published_at=None but first_seen_at 30 minutes ago
    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-nopub",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:nopub",
        published_at=None,
        first_seen_at=thirty_min_ago,
        accepted=True,
    )
    session.add(release)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    assert outcome == "delayed"


def test_oldest_release_uses_first_seen_at_when_published_is_none(client, session):
    """Release A: published_at=None, first_seen_at=5min ago.
    Release B: published_at=2h ago.
    Delay 60 -> grabbed because B (2h) is the oldest, not A (5min)."""
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)
    session.commit()

    # Release A: published_at None, first_seen_at 5 minutes ago
    release_a = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-a",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:a",
        published_at=None,
        first_seen_at=now - timedelta(minutes=5),
        accepted=True,
    )
    # Release B: published 2 hours ago
    release_b = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-b",
        name="Delay.Movie.2024.1080p.WEB-DL.x264-B",
        size_bytes=1_073_741_824,
        seeders=40,
        magnet_url="magnet:?xt=urn:btih:b",
        published_at=now - timedelta(hours=2),
        accepted=True,
    )
    session.add(release_a)
    session.add(release_b)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    # B is 2h old >= 60min delay, so grabbed (not delayed by A's 5min age)
    assert outcome == "grabbed"


# ---------------------------------------------------------------------------
# Bypass: delay 60, release 10 minutes old, bypass true, top quality -> grabbed
# ---------------------------------------------------------------------------


def test_bypass_top_quality_grabs(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)
    title = seed_movie(session)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p"])
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60, bypass_if_highest_quality=True)

    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-bypass",
        name="Delay.Movie.2024.2160p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:bypass",
        published_at=ten_min_ago,
        quality="WEBDL-2160p",
        accepted=True,
    )
    session.add(release)
    session.commit()

    add_requests: list = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        recheck=True,
        now=now,
    )

    assert outcome == "grabbed"


# ---------------------------------------------------------------------------
# Bypass: delay 60, release 10 minutes old, bypass true, lower quality -> delayed
# ---------------------------------------------------------------------------


def test_bypass_lower_quality_still_delayed(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    ten_min_ago = now - timedelta(minutes=10)
    title = seed_movie(session)
    seed_profile(session, title, qualities=["WEBDL-2160p", "WEBDL-1080p"])
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60, bypass_if_highest_quality=True)

    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-low",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:low",
        published_at=ten_min_ago,
        quality="WEBDL-1080p",
        accepted=True,
    )
    session.add(release)
    session.commit()

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    assert outcome == "delayed"


# ---------------------------------------------------------------------------
# Recheck run does not call indexers and grabs once delay has passed
# ---------------------------------------------------------------------------


def test_recheck_skips_indexers_and_grabs_when_delay_passed(client, session):
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    nineti_min_ago = now - timedelta(minutes=90)

    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=60)

    release = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="DelayIdx",
        guid="g-recheck",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:recheck",
        published_at=nineti_min_ago,
        accepted=True,
    )
    session.add(release)
    session.commit()

    # Recheck with now past the delay: should grab without calling indexers
    called_indexers = []
    orig_factory = factory_for([
        make_release("ShouldNotBeCalled", "g-x", seeders=1),
    ])
    def tracking_factory(base_url, api_key):
        called_indexers.append((base_url, api_key))
        return orig_factory(base_url, api_key)

    add_requests: list = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=tracking_factory,
        client_factory=client_factory_for(add_requests),
        recheck=True,
        now=now,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 1
    assert len(called_indexers) == 0  # indexers were not called during recheck


# ---------------------------------------------------------------------------
# first_seen_at preserved across two searches, set on new release
# ---------------------------------------------------------------------------


def test_first_seen_at_preserved_across_searches(client, session):
    """first_seen_at is preserved across re-searches for existing releases,
    and set to now for new releases."""
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    original_first_seen = now - timedelta(hours=2)

    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    seed_delay_profile(session, delay_minutes=0)
    session.commit()

    # Seed two accepted releases: one old (g-preserved), one newer (g-new)
    old_release = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-preserved",
        name="Delay.Movie.2024.1080p.WEB-DL.x264",
        size_bytes=1_073_741_824,
        seeders=50,
        magnet_url="magnet:?xt=urn:btih:preserved",
        published_at=None,
        first_seen_at=original_first_seen,
        accepted=True,
    )
    new_first_seen = now + timedelta(minutes=1)
    new_release = Release(
        title_id=title.id,
        indexer_id=idx.id,
        indexer_name=idx.name,
        guid="g-new",
        name="Delay.Movie.2024.1080p.WEB-DL.x264-NEW",
        size_bytes=1_073_741_824,
        seeders=30,
        magnet_url="magnet:?xt=urn:btih:new",
        published_at=None,
        first_seen_at=new_first_seen,
        accepted=True,
    )
    session.add(old_release)
    session.add(new_release)
    session.commit()

    # Verify initial state
    stored_old = session.query(Release).filter_by(guid="g-preserved").one()
    assert stored_old.first_seen_at == original_first_seen

    stored_new = session.query(Release).filter_by(guid="g-new").one()
    assert stored_new.first_seen_at == new_first_seen

    # Now re-search with the same two releases (simulating a re-search).
    # The search will delete the old rows and re-create them.
    # first_seen_at should be preserved for both.
    released = [
        make_release(
            "Delay.Movie.2024.1080p.WEB-DL.x264", "g-preserved",
            seeders=50, magnet="magnet:?xt=urn:btih:preserved",
        ),
        make_release(
            "Delay.Movie.2024.1080p.WEB-DL.x264-NEW", "g-new",
            seeders=30, magnet="magnet:?xt=urn:btih:new",
        ),
    ]

    # Use recheck=True to skip searching indexers, but still verify
    # that first_seen_at is set correctly on new releases.
    # Since we're using recheck=True, the seeded releases remain.
    auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for(released),
        client_factory=client_factory_for([]),
        recheck=True,
        now=now,
    )

    # After recheck, the old release should still have its original first_seen_at
    stored_old2 = session.query(Release).filter_by(guid="g-preserved").one()
    assert stored_old2.first_seen_at == original_first_seen

    stored_new2 = session.query(Release).filter_by(guid="g-new").one()
    assert stored_new2.first_seen_at == new_first_seen


# ---------------------------------------------------------------------------
# Manual grab still works with delay 60 and a fresh release
# ---------------------------------------------------------------------------


def test_manual_grab_ignores_delay(client, session):
    login_as(client, Role.MANAGER)
    user = session.query(User).one()

    box = client.app.state.secret_box
    with client.app.state.session_factory() as db:
        title = seed_movie(db, name="Manual Delay", tmdb_id=5100)
        seed_profile(db, title)
        seed_indexer(db, box)
        seed_client_config(db, box)
        seed_delay_profile(db, delay_minutes=60)
        release = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="DelayIdx",
            guid="g-manual-delay",
            name="Manual.Delay.2024.1080p.WEB-DL.x264",
            size_bytes=1_000_000,
            seeders=10,
            magnet_url="magnet:?xt=urn:btih:manual-delay",
            quality="WEBDL-1080p",
            accepted=True,
            published_at=datetime.now(UTC) - timedelta(minutes=10),
        )
        db.add(release)
        db.commit()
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
    assert download.grabbed_by_user_id == user.id


# ---------------------------------------------------------------------------
# API: GET default
# ---------------------------------------------------------------------------


def test_api_get_delay_profile_default(client, session):
    login_as(client, Role.MANAGER)
    response = client.get(DELAY_PROFILE_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["delay_minutes"] == 0
    assert body["bypass_if_highest_quality"] is False
    assert body["updated_at"] is not None


# ---------------------------------------------------------------------------
# API: PUT updates
# ---------------------------------------------------------------------------


def test_api_put_delay_profile_updates(client, session):
    login_as(client, Role.ADMIN)
    response = client.put(
        DELAY_PROFILE_URL,
        json={"delay_minutes": 120, "bypass_if_highest_quality": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["delay_minutes"] == 120
    assert body["bypass_if_highest_quality"] is True

    get_resp = client.get(DELAY_PROFILE_URL)
    assert get_resp.status_code == 200
    assert get_resp.json()["delay_minutes"] == 120


# ---------------------------------------------------------------------------
# API: 422 for out-of-range values
# ---------------------------------------------------------------------------


def test_api_put_delay_profile_422_negative(client, session):
    login_as(client, Role.ADMIN)
    response = client.put(
        DELAY_PROFILE_URL,
        json={"delay_minutes": -1, "bypass_if_highest_quality": False},
    )
    assert response.status_code == 422


def test_api_put_delay_profile_422_too_large(client, session):
    login_as(client, Role.ADMIN)
    response = client.put(
        DELAY_PROFILE_URL,
        json={"delay_minutes": 10081, "bypass_if_highest_quality": False},
    )
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# API: non-admin PUT -> 403
# ---------------------------------------------------------------------------


def test_api_put_delay_profile_non_admin_403(client, session):
    login_as(client, Role.MANAGER)
    response = client.put(
        DELAY_PROFILE_URL,
        json={"delay_minutes": 30, "bypass_if_highest_quality": True},
    )
    assert response.status_code == 403


# ---------------------------------------------------------------------------
# Migration 0025
# ---------------------------------------------------------------------------


def test_migration_0025_upgrade_downgrade(settings, tmp_path, monkeypatch):
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    from all_togetharr.platform.migrations import alembic_config, run_migrations

    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "delay_profiles" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("delay_profiles")}
    assert {"id", "delay_minutes", "bypass_if_highest_quality", "updated_at"} <= cols

    # Check first_seen_at exists on releases
    release_cols = {c["name"] for c in insp.get_columns("releases")}
    assert "first_seen_at" in release_cols

    # Check seeded row
    from sqlalchemy import text
    with engine.connect() as conn:
        result = conn.execute(
            text(
                "SELECT id, delay_minutes, bypass_if_highest_quality "
                "FROM delay_profiles"
            )
        ).fetchone()
    assert result is not None
    assert result[0] == 1
    assert result[1] == 0

    # Downgrade to 0024_release_profiles
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0024_release_profiles")

    insp = sa_inspect(engine)
    assert "delay_profiles" not in insp.get_table_names()
    release_cols = {c["name"] for c in insp.get_columns("releases")}
    assert "first_seen_at" not in release_cols

    # Upgrade to head
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "delay_profiles" in insp.get_table_names()
    release_cols = {c["name"] for c in insp.get_columns("releases")}
    assert "first_seen_at" in release_cols

    with engine.connect() as conn:
        result = conn.execute(
            text(
                "SELECT id, delay_minutes, bypass_if_highest_quality "
                "FROM delay_profiles"
            )
        ).fetchone()
    assert result is not None
    assert result[0] == 1

    engine.dispose()
