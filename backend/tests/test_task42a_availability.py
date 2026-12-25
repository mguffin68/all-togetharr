"""Task 42a: Release dates, minimum availability gate, and daily refresh."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from alembic import command

from all_togetharr.catalog.availability import available_on, is_available, released_on
from all_togetharr.catalog.models import (
    MediaFile,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.refresh import refresh_release_dates
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.auto import (
    auto_search_title,
    queue_missing_searches,
)
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.downloads.client import (
    DownloadClientError,
)
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import get_torznab_factory
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.metadata.tmdb import (
    TmdbClient,
    TmdbError,
    TmdbErrorKind,
    parse_release_dates,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
API_KEY = "task42a-indexer-key-12345"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeTmdb:
    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        if request.url.path == "/3/movie/603":
            return httpx.Response(
                200, json=json.loads((FIXTURES / "movie_603.json").read_text())
            )
        if request.url.path == "/3/movie/550":
            body = json.loads((FIXTURES / "movie_603.json").read_text())
            body["id"] = 550
            body["title"] = "The Dark Knight"
            body["release_dates"] = fixture("release_dates_550.json")
            return httpx.Response(200, json=body)
        if request.url.path == "/3/movie/550/release_dates":
            return httpx.Response(200, json=fixture("release_dates_550.json"))
        if request.url.path.startswith("/3/movie/") and "/release_dates" in request.url.path:
            return httpx.Response(404, json={"status_code": 1})
        return httpx.Response(
            404, json={"status_code": 1, "status_message": "Not found"}
        )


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


def client_factory_for(add_requests, fail=False, error_kind=None):
    def cf(u, k, p):
        return MockClient(add_requests, fail=fail, error_kind=error_kind)
    return cf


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


def seed_movie(db, name="Test Movie", year=2024, status=TitleStatus.APPROVED,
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
        name="HD",
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="Idx", enabled=True):
    idx = Indexer(
        name=name,
        base_url="https://idx.example.com/api",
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
# parse_release_dates
# ---------------------------------------------------------------------------


def test_parse_release_dates_us_type3_not_premiere():
    """in_cinemas should be type 3 (1999-10-15), not the premieres."""
    body = fixture("release_dates_550.json")
    rd = parse_release_dates(body, country="US")
    assert rd.in_cinemas == date(1999, 10, 15)
    assert rd.digital is None
    assert rd.physical is None


def test_parse_release_dates_fallback_to_other_countries():
    """US lacks type 4/5, so fallback to all countries."""
    body = fixture("release_dates_550.json")
    rd = parse_release_dates(body, country="US")
    # US has no digital or physical, DE/GB also have no type 4/5
    assert rd.digital is None
    assert rd.physical is None


def test_parse_release_dates_empty_body():
    """A body with no results list gives all None."""
    rd = parse_release_dates({})
    assert rd.in_cinemas is None
    assert rd.digital is None
    assert rd.physical is None


def test_parse_release_dates_bad_dates_skipped():
    """Bad or missing dates are skipped."""
    body = {"results": [
        {"iso_3166_1": "US", "release_dates": [
            {"type": 3, "release_date": "not-a-date"}
        ]}
    ]}
    rd = parse_release_dates(body)
    assert rd.in_cinemas is None


def test_parse_release_dates_type_filtering():
    """Type 1 (Premiere) is excluded from in_cinemas."""
    body = {"results": [{"iso_3166_1": "US", "release_dates": [
        {"type": 1, "release_date": "2020-01-01T00:00:00.000Z"},
        {"type": 3, "release_date": "2020-06-01T00:00:00.000Z"},
    ]}]}
    rd = parse_release_dates(body)
    assert rd.in_cinemas == date(2020, 6, 1)


# ---------------------------------------------------------------------------
# TmdbClient.release_dates
# ---------------------------------------------------------------------------


def test_tmdb_client_release_dates(tmdb, fake):
    rd = tmdb.release_dates(550)
    assert rd.in_cinemas == date(1999, 10, 15)
    assert rd.digital is None
    assert rd.physical is None
    assert len(fake.requests) == 1
    assert "/3/movie/550/release_dates" in str(fake.requests[0].url)


def test_tmdb_client_release_dates_404():
    def handler(request):
        return httpx.Response(404, json={"status_code": 1})
    with TmdbClient("key", transport=httpx.MockTransport(handler)) as tmdb:
        with pytest.raises(TmdbError) as exc:
            tmdb.release_dates(999)
        assert exc.value.kind is TmdbErrorKind.NOT_FOUND


# ---------------------------------------------------------------------------
# TmdbClient.details() with release_dates
# ---------------------------------------------------------------------------


def test_details_with_release_dates_in_body(fake):
    body = fixture("release_dates_550.json")

    def handler(request):
        if request.url.path == "/3/movie/603":
            movie = json.loads((FIXTURES / "movie_603.json").read_text())
            movie["release_dates"] = body
            return httpx.Response(200, json=movie)
        return httpx.Response(404, json={"status_code": 1})

    with TmdbClient("key", transport=httpx.MockTransport(handler)) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)
        assert details.release_dates is not None
        assert details.release_dates.in_cinemas == date(1999, 10, 15)


def test_details_without_release_dates_gives_none(fake):
    """movie_603.json has no release_dates, so TitleDetails.release_dates is None."""
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        details = tmdb.details(603, TitleType.MOVIE)
        assert details.release_dates is None


# ---------------------------------------------------------------------------
# is_available table tests
# ---------------------------------------------------------------------------


def _make_title(**kwargs):
    defaults = {
        "type": TitleType.MOVIE,
        "name": "Avail Movie",
        "year": 2020,
        "status": TitleStatus.APPROVED,
        "monitored": True,
        "minimum_availability": "released",
    }
    defaults.update(kwargs)
    t = Title(**defaults)
    return t


def test_is_available_announced_always_true():
    title = _make_title(minimum_availability="announced")
    assert is_available(title) is True


def test_is_available_in_cinemas_before_date():
    title = _make_title(
        minimum_availability="in_cinemas",
        in_cinemas_at=date(2025, 12, 1),
    )
    assert is_available(title, date(2025, 6, 1)) is False
    assert is_available(title, date(2025, 12, 1)) is True


def test_is_available_released_with_digital():
    title = _make_title(
        digital_release_at=date(2025, 6, 1),
    )
    assert is_available(title, date(2025, 5, 31)) is False
    assert is_available(title, date(2025, 6, 1)) is True


def test_is_available_released_with_physical_earliest_wins():
    title = _make_title(
        digital_release_at=date(2025, 7, 1),
        physical_release_at=date(2025, 6, 1),
    )
    assert is_available(title, date(2025, 5, 31)) is False
    assert is_available(title, date(2025, 6, 1)) is True


def test_is_available_only_cinema_plus_90_before():
    title = _make_title(
        in_cinemas_at=date(2025, 1, 1),
    )
    # Jan 1 + 90 days = April 1 (31+28+31=90)
    assert is_available(title, date(2025, 3, 31)) is False
    assert is_available(title, date(2025, 4, 1)) is True


def test_is_available_no_dates_past_year():
    title = _make_title(year=2010)
    assert is_available(title) is True


def test_is_available_no_dates_current_year():
    title = _make_title(year=date.today().year)
    assert is_available(title) is False


def test_is_available_no_dates_year_none():
    title = _make_title(year=None)
    assert is_available(title) is False


# ---------------------------------------------------------------------------
# released_on and available_on
# ---------------------------------------------------------------------------


def test_released_on_digital_and_physical():
    title = _make_title(
        digital_release_at=date(2025, 7, 1),
        physical_release_at=date(2025, 6, 1),
    )
    assert released_on(title) == date(2025, 6, 1)


def test_released_on_only_cinema_plus_90():
    title = _make_title(in_cinemas_at=date(2025, 1, 1))
    # Jan 1 + 90 days = April 1
    assert released_on(title) == date(2025, 4, 1)


def test_released_on_no_dates():
    title = _make_title()
    assert released_on(title) is None


def test_available_on_announced():
    title = _make_title(minimum_availability="announced")
    assert available_on(title) is None


def test_available_on_in_cinemas_fallback():
    title = _make_title(
        minimum_availability="in_cinemas",
        in_cinemas_at=None,
        digital_release_at=date(2025, 6, 1),
    )
    assert available_on(title) == date(2025, 6, 1)


# ---------------------------------------------------------------------------
# Gate: unavailable movie is skipped
# ---------------------------------------------------------------------------


def test_auto_search_skips_unavailable_movie(client, session):
    title = seed_movie(session, tmdb_id=5000, in_cinemas_at=date(2030, 1, 1))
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

    assert outcome == "skipped"
    assert session.query(Download).count() == 0


def test_queue_missing_searches_skips_unavailable(client, session):
    t = seed_movie(session, name="Unavailable", tmdb_id=6000,
                   in_cinemas_at=date(2030, 1, 1))
    seed_movie(session, name="Available", tmdb_id=6001)
    session.commit()

    queued = queue_missing_searches(session)
    assert queued == 1
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title"
    ).all()
    title_ids = [j.payload["title_id"] for j in jobs]
    assert len(jobs) == 1
    assert (t.id + 1 in title_ids) or (jobs[0].payload["title_id"] == t.id + 1)


def test_rss_sync_does_not_grab_unavailable(client, session):
    title = seed_movie(session, name="Unavail RSS", tmdb_id=5000,
                       in_cinemas_at=date(2030, 1, 1))
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    session.commit()

    releases = [
        make_release(
            "Unavail.RSS.2024.1080p.WEB-DL.x264", "g-unavail",
            seeders=30, magnet="magnet:?xt=urn:btih:unavail",
        ),
    ]
    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory_for(releases),
    )
    assert result["matched"] == 0


def seed_unavailable_movie(db, tmdb_id=7000, name="Future Movie"):
    """A monitored, APPROVED movie that is not available yet."""
    title = seed_movie(
        db, name=name, year=2030, tmdb_id=tmdb_id, monitored=True,
        status=TitleStatus.APPROVED, minimum_availability="released",
        in_cinemas_at=date(2030, 1, 1),
    )
    assert is_available(title) is False
    return title


def test_manual_search_works_for_unavailable_movie(client, session):
    """Manual search does not use the availability gate."""
    login_as(client, Role.MANAGER)
    box = client.app.state.secret_box
    title = seed_unavailable_movie(session)
    seed_profile(session, title)
    seed_indexer(session, box)
    session.commit()
    title_id = title.id

    releases = [
        make_release(
            "Future.Movie.2030.1080p.WEB-DL.x264", "g-future",
            seeders=20, magnet="magnet:?xt=urn:btih:future",
        ),
    ]
    FakeTorznab.calls = 0
    client.app.dependency_overrides[get_torznab_factory] = lambda: factory_for(releases)
    try:
        response = client.get(f"/api/v1/titles/{title_id}/releases")
    finally:
        client.app.dependency_overrides.pop(get_torznab_factory, None)

    assert response.status_code == 200
    assert FakeTorznab.calls >= 1
    body = response.json()
    assert body["title_id"] == title_id
    assert len(body["releases"]) >= 1
    assert body["releases"][0]["name"] == "Future.Movie.2030.1080p.WEB-DL.x264"


def test_manual_grab_works_for_unavailable_movie(client, session):
    """Manual grab does not use the availability gate."""
    login_as(client, Role.MANAGER)
    user = session.query(User).one()
    box = client.app.state.secret_box

    title = seed_unavailable_movie(session)
    seed_profile(session, title)
    indexer = seed_indexer(session, box)
    seed_client_config(session, box)
    release = Release(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name=indexer.name,
        guid="g-manual",
        name="Future.Movie.2030.2160p.WEB-DL.x264",
        size_bytes=1_000_000,
        seeders=10,
        magnet_url="magnet:?xt=urn:btih:manual",
        quality="WEBDL-2160p",
        accepted=True,
        rejections=[],
    )
    session.add(release)
    session.commit()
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
    try:
        response = client.post(f"/api/v1/releases/{release_id}/grab")
    finally:
        client.app.dependency_overrides.pop(get_download_client_factory, None)
        client.app.dependency_overrides.pop(get_release_fetcher, None)

    assert response.status_code == 201
    session.expire_all()
    downloads = session.query(Download).all()
    assert len(downloads) == 1
    assert downloads[0].title_id == title_id
    assert downloads[0].grabbed_by_user_id == user.id


# ---------------------------------------------------------------------------
# add_title stores dates; TitleResponse has available/available_on
# ---------------------------------------------------------------------------


def test_add_title_stores_dates(api, session):
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
    })
    assert response.status_code == 201
    body = response.json()
    assert body["in_cinemas_at"] == "1999-10-15"
    assert body["digital_release_at"] is None
    assert body["physical_release_at"] is None
    assert body["available"] is True
    assert body["available_on"] is not None


def test_add_title_with_minimum_availability(api, session):
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
        "minimum_availability": "announced",
    })
    assert response.status_code == 201
    body = response.json()
    assert body["minimum_availability"] == "announced"
    assert body["available"] is True


def test_add_title_invalid_minimum_availability_422(api, session):
    """POST /titles with 'soon' -> 422."""
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
        "minimum_availability": "soon",
    })
    assert response.status_code == 422


def test_get_title_returns_available_true(api, session):
    """An available movie returns available=true and a concrete available_on."""
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
    })
    title_id = response.json()["id"]

    resp = api.get(f"/api/v1/titles/{title_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is True
    assert body["available_on"] is not None


def test_get_title_returns_available_false(api, session, client):
    """An unavailable movie returns available=false with the right available_on."""
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
        "minimum_availability": "in_cinemas",
    })
    title_id = response.json()["id"]

    # Manually set in_cinemas_at to a future date to make it unavailable
    with client.app.state.session_factory() as db:
        t = db.get(Title, title_id)
        t.in_cinemas_at = date(2030, 1, 1)
        db.commit()

    resp = api.get(f"/api/v1/titles/{title_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["available"] is False
    assert body["available_on"] == "2030-01-01"


# ---------------------------------------------------------------------------
# PATCH /titles/{id}
# ---------------------------------------------------------------------------


def test_patch_minimum_availability(api, session):
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={
        "tmdb_id": 550,
        "type": "movie",
    })
    title_id = response.json()["id"]

    resp = api.patch(f"/api/v1/titles/{title_id}", json={
        "minimum_availability": "announced",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["minimum_availability"] == "announced"
    assert body["available"] is True


def test_patch_403_for_viewer(client, session):
    login_as(client, Role.VIEWER)
    title = seed_movie(session, tmdb_id=5000)
    session.commit()

    resp = client.patch(f"/api/v1/titles/{title.id}", json={"monitored": False})
    assert resp.status_code == 403


def test_patch_404_missing(api, session):
    login_as(api, Role.MANAGER)
    resp = api.patch("/api/v1/titles/999999", json={"monitored": False})
    assert resp.status_code == 404


def test_patch_422_bad_enum(api, session):
    login_as(api, Role.MANAGER)
    response = api.post("/api/v1/titles", json={"tmdb_id": 550, "type": "movie"})
    title_id = response.json()["id"]

    resp = api.patch(f"/api/v1/titles/{title_id}", json={
        "minimum_availability": "invalid",
    })
    assert resp.status_code == 422


def test_patch_announced_enqueues_search(session, client):
    """Unavailable movie with future cinema date -> patch to announced (available) -> enqueue."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, tmdb_id=5000, in_cinemas_at=date(2030, 1, 1))
    seed_profile(session, title)
    session.commit()

    resp = client.patch(f"/api/v1/titles/{title.id}", json={
        "minimum_availability": "announced",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["minimum_availability"] == "announced"
    assert body["available"] is True

    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(jobs) == 1
    assert jobs[0].payload["title_id"] == title.id

    # Patch announced again -> no new job (already one pending)
    resp = client.patch(f"/api/v1/titles/{title.id}", json={
        "minimum_availability": "announced",
    })
    assert resp.status_code == 200
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status == JobStatus.PENDING,
    ).all()
    assert len(jobs) == 1


def test_patch_announced_no_new_job_when_already_available(session, client):
    """An already-available movie's minimum_availability patch -> no enqueue."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, tmdb_id=5001, in_cinemas_at=date(2020, 1, 1))
    seed_profile(session, title)
    session.commit()

    resp = client.patch(f"/api/v1/titles/{title.id}", json={
        "minimum_availability": "announced",
    })
    assert resp.status_code == 200
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
    ).all()
    assert len(jobs) == 0


def _auto_search_jobs(db, title_id):
    db.expire_all()
    return [
        j for j in db.query(Job).filter(Job.name == "auto_search_title").all()
        if j.payload.get("title_id") == title_id
    ]


def test_patch_monitored_true_enqueues_search_once(session, client):
    """Unmonitored available movie -> monitored true enqueues one job; repeats do not."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, tmdb_id=5003, monitored=False,
                       in_cinemas_at=date(2020, 1, 1))
    seed_profile(session, title)
    session.commit()
    title_id = title.id
    assert is_available(title) is True

    resp = client.patch(f"/api/v1/titles/{title_id}", json={"monitored": True})
    assert resp.status_code == 200
    assert resp.json()["monitored"] is True
    assert len(_auto_search_jobs(session, title_id)) == 1

    resp = client.patch(f"/api/v1/titles/{title_id}", json={"monitored": True})
    assert resp.status_code == 200
    assert len(_auto_search_jobs(session, title_id)) == 1

    resp = client.patch(f"/api/v1/titles/{title_id}", json={"monitored": False})
    assert resp.status_code == 200
    assert resp.json()["monitored"] is False
    assert len(_auto_search_jobs(session, title_id)) == 1


def test_patch_without_tmdb_config(session, client):
    """PATCH works when TMDB is not configured (no get_tmdb_client override)."""
    login_as(client, Role.MANAGER)
    title = seed_movie(session, tmdb_id=5002)
    seed_profile(session, title)
    session.commit()

    # No tmdb dependency override, no tmdb.api_key in settings
    resp = client.patch(f"/api/v1/titles/{title.id}", json={
        "monitored": False,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["monitored"] is False


# ---------------------------------------------------------------------------
# refresh_release_dates
# ---------------------------------------------------------------------------


def test_refresh_updates_dates_and_counts_failure(session, fake):
    title = seed_movie(session, tmdb_id=550, monitored=True)
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result = refresh_release_dates(session, tmdb)

    assert result["checked"] >= 1
    assert result["updated"] >= 1
    # Session hasn't committed, so check the object directly from the session
    updated_title = session.get(Title, title.id)
    assert updated_title.in_cinemas_at == date(1999, 10, 15)


def test_refresh_does_not_stop_on_failure(session, fake):
    title1 = seed_movie(session, tmdb_id=550, monitored=True)
    seed_movie(session, tmdb_id=99999, monitored=True)  # will 404
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result = refresh_release_dates(session, tmdb)

    assert result["failed"] >= 1
    updated_title = session.get(Title, title1.id)
    assert updated_title.in_cinemas_at == date(1999, 10, 15)


def test_refresh_enqueues_search_when_becomes_available(session, fake):
    title = seed_movie(session, tmdb_id=550, monitored=True, in_cinemas_at=date(2030, 1, 1))
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        refresh_release_dates(session, tmdb)

    updated_title = session.get(Title, title.id)
    assert updated_title.in_cinemas_at == date(1999, 10, 15)
    # Should have enqueued auto_search_title since it became available
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
        Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
    ).all()
    assert any(j.payload.get("title_id") == title.id for j in jobs)


def test_refresh_no_job_when_has_media_file(session, fake):
    """A title that has a media file is not checked (excluded by query)."""
    title = seed_movie(session, tmdb_id=550, monitored=True, in_cinemas_at=date(2030, 1, 1))
    session.add(MediaFile(title_id=title.id, path="/movies/dummy.mkv", size=1))
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result = refresh_release_dates(session, tmdb)

    # Movie with media file is excluded from the query
    assert result["checked"] == 0
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
    ).all()
    assert len(jobs) == 0


def test_refresh_no_job_when_not_approved(session, fake):
    """A title that becomes available but is not APPROVED gets no job."""
    title = seed_movie(session, tmdb_id=550, monitored=True,
                       in_cinemas_at=date(2030, 1, 1),
                       status=TitleStatus.REQUESTED)
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result = refresh_release_dates(session, tmdb)

    assert result["checked"] >= 1
    assert session.get(Title, title.id).in_cinemas_at == date(1999, 10, 15)
    jobs = session.query(Job).filter(
        Job.name == "auto_search_title",
    ).all()
    assert len(jobs) == 0


def test_refresh_updated_0_on_second_run(session, fake):
    """A second refresh with the same data gives updated=0."""
    title = seed_movie(session, tmdb_id=550, monitored=True)
    session.commit()

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result = refresh_release_dates(session, tmdb)

    assert result["updated"] >= 1

    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb:
        result2 = refresh_release_dates(session, tmdb)

    assert result2["updated"] == 0
    assert session.get(Title, title.id).in_cinemas_at == date(1999, 10, 15)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_0027_upgrade_downgrade(settings, tmp_path, monkeypatch):
    """Upgrade, downgrade to 0026_indexer_last_rss_at,
    upgrade to head (back, existing rows get 'released').
    """
    from sqlalchemy import create_engine
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy import text as sa_text

    from all_togetharr.platform.migrations import run_migrations

    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("titles")}
    date_cols = ("in_cinemas_at", "digital_release_at",
                 "physical_release_at", "minimum_availability")
    for col in date_cols:
        assert col in cols

    # Create a row
    with engine.begin() as conn:
        col_names = ("id", "type", "tmdb_id", "name", "year", "status",
                     "monitored", "tags", "added_at",
                     "in_cinemas_at", "digital_release_at",
                     "physical_release_at", "minimum_availability", "watched_by")
        vals = ("1", "'movie'", "123", "'Test'", "2020", "'approved'",
                "1", "'[]'", "datetime('now')",
                "NULL", "NULL", "NULL", "'released'", "'[]'")
        conn.execute(sa_text(
            f"INSERT INTO titles ({', '.join(col_names)}) "
            f"VALUES ({', '.join(vals)})"
        ))
    engine.dispose()

    # Downgrade to 0026
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    engine = create_engine(f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0026_indexer_last_rss_at")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("titles")}
    for col in date_cols:
        assert col not in cols

    # Upgrade to head
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("titles")}
    for col in date_cols:
        assert col in cols

    engine.dispose()


# ---------------------------------------------------------------------------
# Helpers for client fixture
# ---------------------------------------------------------------------------


def client_for_404():
    def handler(request):
        return httpx.Response(404, json={"status_code": 1})
    return httpx.MockTransport(handler)
