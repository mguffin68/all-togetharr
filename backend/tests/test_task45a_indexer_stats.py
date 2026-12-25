"""Task 45a: Indexer stats, automatic backoff and daily limits."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from alembic import command
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.downloads.fetch import ReleaseFetchError, ReleaseFetchErrorKind
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.service import (
    check_usable,
    prune_events,
    record_failure,
    record_success,
)
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind, TorznabRelease
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "stats-test-key-abcde-12345"
PASSWORD = "correct horse battery"


def make_release(name, guid, seeders=10, magnet=None, download_url=None):
    return TorznabRelease(
        guid=guid, title=name, size_bytes=1_073_741_824, seeders=seeders,
        peers=1, download_url=download_url, magnet_url=magnet,
        published_at=None, info_url=None, flags=frozenset(),
    )


def seed_indexer(db, box, name=None, enabled=True, **extra):
    if name is None:
        name = f"Idx-{uuid4().hex[:8]}"
    idx = Indexer(
        name=name, base_url="https://example.com/api",
        api_key_encrypted=box.encrypt(API_KEY), categories=[2000],
        priority=25, enabled=enabled, **extra,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_movie(db, name="Test Movie", year=2024, **extra):
    t = Title(
        type=TitleType.MOVIE, tmdb_id=9999, name=name, year=year,
        status=TitleStatus.SEARCHING, **extra,
    )
    db.add(t)
    db.flush()
    return t


def seed_profile(db, title=None):
    p = QualityProfile(
        name="Default", qualities=["WEBDL-1080p"],
        cutoff="WEBDL-1080p", is_default=True,
    )
    db.add(p)
    db.flush()
    if title is not None:
        title.quality_profile_id = p.id
    return p


def make_db(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    return engine, factory()


def factory_for(releases):
    class FakeClient:
        def __init__(self, _releases):
            self.releases = _releases
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def caps(self):
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def rss(self, categories=None):
            return self.releases
    return lambda u, k: FakeClient(releases)


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def login_as_admin(client):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, "Admin", Role.ADMIN, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": "Admin", "password": PASSWORD})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Backoff tests
# ---------------------------------------------------------------------------


def test_backoff_3_failures_sets_15_min(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    db.commit()
    db.refresh(idx)

    for _ in range(3):
        record_failure(db, idx, "unauthorized", now=now["dt"])
    db.commit()
    db.refresh(idx)
    assert idx.consecutive_failures == 3
    assert idx.disabled_until == now["dt"] + timedelta(minutes=15)


def test_backoff_4th_failure_sets_1_hour(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    base = now["dt"]
    db.commit()
    db.refresh(idx)

    for _ in range(3):
        record_failure(db, idx, "unauthorized", now=base)
    db.commit()
    db.refresh(idx)
    assert idx.consecutive_failures == 3
    assert idx.disabled_until == base + timedelta(minutes=15)

    record_failure(db, idx, "unauthorized", now=base)
    db.commit()
    db.refresh(idx)
    assert idx.consecutive_failures == 4
    assert idx.disabled_until == base + timedelta(hours=1)


def test_backoff_5th_and_6th_sets_6_hours(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    base = now["dt"]
    db.commit()
    db.refresh(idx)

    for _ in range(4):
        record_failure(db, idx, "unauthorized", now=base)
    db.commit()
    db.refresh(idx)
    assert idx.disabled_until == base + timedelta(hours=1)

    record_failure(db, idx, "unauthorized", now=base)
    db.commit()
    db.refresh(idx)
    assert idx.consecutive_failures == 5
    assert idx.disabled_until == base + timedelta(hours=6)

    record_failure(db, idx, "unauthorized", now=base)
    db.commit()
    db.refresh(idx)
    assert idx.consecutive_failures == 6
    assert idx.disabled_until == base + timedelta(hours=6)


def test_success_clears_backoff(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    db.commit()
    db.refresh(idx)

    for _ in range(5):
        record_failure(db, idx, "unauthorized", now=now["dt"])
    db.commit()
    db.refresh(idx)
    assert idx.disabled_until is not None

    record_success(db, idx, now=now["dt"])
    db.commit()
    db.refresh(idx)
    assert idx.disabled_until is None
    assert idx.consecutive_failures == 0


# ---------------------------------------------------------------------------
# check_usable tests
# ---------------------------------------------------------------------------


def test_check_usable_backoff_returns_backoff(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.disabled_until = now["dt"] + timedelta(minutes=10)
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) == "backoff"


def test_check_usable_past_disabled_until_is_ok(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.disabled_until = now["dt"] - timedelta(minutes=10)
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) is None


def test_check_usable_query_limit_reached(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.query_limit_per_day = 2
    db.commit()
    for _ in range(2):
        db.add(IndexerEvent(
            indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
            error_kind=None, created_at=now["dt"] - timedelta(hours=1),
        ))
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) == "limit_reached"


def test_check_usable_query_limit_events_older_than_24h_dont_count(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.query_limit_per_day = 2
    db.commit()
    for _ in range(2):
        db.add(IndexerEvent(
            indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
            error_kind=None, created_at=now["dt"] - timedelta(days=2),
        ))
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) is None


def test_check_usable_rss_events_count_toward_query_limit(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.query_limit_per_day = 2
    db.commit()
    db.add(IndexerEvent(
        indexer_id=idx.id, kind="rss", ok=True, elapsed_ms=50,
        error_kind=None, created_at=now["dt"] - timedelta(hours=1),
    ))
    db.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
        error_kind=None, created_at=now["dt"] - timedelta(hours=2),
    ))
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) == "limit_reached"


def test_check_usable_grab_limit_reached(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    idx.grab_limit_per_day = 1
    db.commit()
    db.add(IndexerEvent(
        indexer_id=idx.id, kind="grab", ok=True, elapsed_ms=200,
        error_kind=None, created_at=now["dt"] - timedelta(hours=1),
    ))
    db.commit()
    assert check_usable(db, idx, kind="grab", now=now["dt"]) == "limit_reached"


def test_check_usable_no_limits_is_ok(now):
    engine, db = make_db(now["tmp_path"])
    idx = seed_indexer(db, SecretBox(Fernet.generate_key()))
    db.commit()
    assert check_usable(db, idx, kind="query", now=now["dt"]) is None
    assert check_usable(db, idx, kind="grab", now=now["dt"]) is None


# ---------------------------------------------------------------------------
# Search skips backed-off / limit-reached indexer
# ---------------------------------------------------------------------------


def test_search_skips_backed_off_indexer(client, session, now):
    login_as_admin(client)

    title = seed_movie(session, name=f"BackoffSearch-{uuid4().hex[:8]}")
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    bad_idx = seed_indexer(session, box, name=f"BadSearch-{uuid4().hex[:8]}")
    bad_idx.disabled_until = datetime.now(UTC) + timedelta(minutes=10)
    session.commit()

    factory_called = []
    class MockClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def caps(self): return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw):
            factory_called.append(True)
            return []

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient
    routes_mod.TorznabClient = MockClient

    response = client.get(f"/api/v1/titles/{title.id}/releases")
    routes_mod.TorznabClient = original

    assert response.status_code == 200
    health = response.json()["indexers"]
    names = {h["name"] for h in health}
    name_part = bad_idx.name.split('-')[-1]
    assert f"BadSearch-{name_part}" in names or any(
        "BadSearch" in h["name"] for h in health
    )
    bad_health = [h for h in health if "BadSearch" in h["name"]][0]
    assert bad_health["ok"] is False
    assert bad_health["error_kind"] == "backoff"


def test_search_skips_limit_reached_indexer(client, session, now):
    login_as_admin(client)
    title = seed_movie(session, name=f"LimitSearch-{uuid4().hex[:8]}")
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box, name=f"LimitIdx-{uuid4().hex[:8]}")
    idx.query_limit_per_day = 2
    session.commit()

    now_dt = datetime.now(UTC)
    for _ in range(2):
        session.add(IndexerEvent(
            indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
            error_kind=None, created_at=now_dt - timedelta(hours=1),
        ))
    session.commit()

    class MockClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def caps(self): return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw): return []

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient
    routes_mod.TorznabClient = MockClient

    response = client.get(f"/api/v1/titles/{title.id}/releases")
    routes_mod.TorznabClient = original

    assert response.status_code == 200
    health = response.json()["indexers"]
    bad_health = [h for h in health if "LimitIdx" in h["name"]][0]
    assert bad_health["error_kind"] == "limit_reached"


# ---------------------------------------------------------------------------
# Event recording tests
# ---------------------------------------------------------------------------


def test_search_records_query_event(client, session, now):
    login_as_admin(client)

    title = seed_movie(session, name=f"EventSearch-{uuid4().hex[:8]}")
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box, name=f"EventIdx-{uuid4().hex[:8]}")
    session.commit()

    class MockClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def caps(self): return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw): return []

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient
    routes_mod.TorznabClient = MockClient

    client.get(f"/api/v1/titles/{title.id}/releases")
    routes_mod.TorznabClient = original

    session.commit()
    events = session.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 1
    assert events[0].kind == "query"
    assert events[0].ok is True
    assert events[0].elapsed_ms is not None


def test_search_failing_indexer_records_event(client, session, now):
    login_as_admin(client)
    title = seed_movie(session, name=f"FailEventSearch-{uuid4().hex[:8]}")
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box, name=f"FailEventIdx-{uuid4().hex[:8]}")
    session.commit()

    class MockClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def caps(self): return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw):
            raise TorznabError(TorznabErrorKind.UNREACHABLE)

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient
    routes_mod.TorznabClient = MockClient

    client.get(f"/api/v1/titles/{title.id}/releases")
    routes_mod.TorznabClient = original

    session.commit()
    events = session.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 1
    assert events[0].kind == "query"
    assert events[0].ok is False
    assert events[0].error_kind == "unreachable"


def test_rss_records_rss_events(client, session, now):
    login_as_admin(client)
    box = client.app.state.secret_box
    t = Title(
        type=TitleType.MOVIE, tmdb_id=9998, name="Rss Movie",
        year=2024, status=TitleStatus.APPROVED, monitored=True,
    )
    session.add(t)
    idx = seed_indexer(session, box, name=f"RssEventIdx-{uuid4().hex[:8]}")
    session.commit()

    rss_sync(
        session, secret_box=box,
        torznab_factory=factory_for([make_release("Rss.Event.2024.1080p", "g-rss", magnet="m:")]),
    )

    session.commit()
    events = session.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 1
    assert events[0].kind == "rss"
    assert events[0].ok is True


def test_rss_event_created_at_matches_now(now):
    """rss_sync with a fixed now writes its 'rss' event with created_at == that now."""
    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    t = Title(
        type=TitleType.MOVIE, tmdb_id=9996, name="RssAtMovie",
        year=2024, status=TitleStatus.APPROVED, monitored=True,
    )
    db.add(t)
    idx = seed_indexer(db, box, name="RssAtIdx")
    db.commit()

    rss_sync(
        db, secret_box=box,
        torznab_factory=factory_for([make_release("Rss.At.2024.1080p", "g-rssat", magnet="m:")]),
        now=now["dt"],
    )

    events = db.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 1
    assert events[0].kind == "rss"
    assert events[0].created_at == now["dt"]


def test_grab_records_grab_event(db_session, indexer_encrypted, client_config, secret_box):
    t = Title(
        type=TitleType.MOVIE, tmdb_id=9001, name="Grab Event",
        year=2024, status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.flush()
    seed_profile(db_session, t)

    r = Release(
        title_id=t.id, indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer", guid="g-grab-event",
        name="Grab.Event.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10,
        quality="WEBDL-1080p", accepted=True,
        magnet_url="magnet:?xt=urn:btih:grab-event",
        rejections=[], flags=[],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)

    class FakeClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    grab_release(
        db_session, r, user=None, secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
    )

    events = db_session.query(IndexerEvent).filter_by(indexer_id=indexer_encrypted.id).all()
    assert len(events) == 1
    assert events[0].kind == "grab"
    assert events[0].ok is True


def test_grab_fetch_failure_records_event(now):
    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    idx = seed_indexer(db, box, name="FetchFailIdx")
    db.commit()
    db.refresh(idx)

    c = DownloadClientModel(
        kind="qbittorrent", base_url="https://qb.example.com",
        username="qbuser", password_encrypted=box.encrypt("qbpass"),
        category="movies", enabled=True,
    )
    db.add(c)
    db.commit()

    t = Title(
        type=TitleType.MOVIE, tmdb_id=9002, name="Fetch Fail",
        year=2024, status=TitleStatus.SEARCHING,
    )
    db.add(t)
    db.flush()
    seed_profile(db, t)

    clean_url = "https://indexer.example.com/download?pass=***&auth=xyz"
    encrypted = box.encrypt(clean_url)
    r = Release(
        title_id=t.id, indexer_id=idx.id, indexer_name="TestIndexer",
        guid="g-fetch-fail", name="Fetch.Fail.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10, quality="WEBDL-1080p",
        accepted=True, download_url_encrypted=encrypted, magnet_url=None,
        rejections=[], flags=[],
    )
    db.add(r)
    db.commit()
    db.refresh(r)

    class FakeClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    def bad_fetcher(url):
        raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)

    with pytest.raises(ReleaseFetchError):
        grab_release(
            db, r, user=None, secret_box=box,
            client_factory=lambda u, k, p: FakeClient(),
            fetcher=bad_fetcher,
        )

    events = db.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 1
    assert events[0].kind == "grab"
    assert events[0].ok is False
    assert events[0].error_kind == "fetch_failed"


def test_test_route_adds_no_event(client, session, now):
    login_as_admin(client)
    idx = seed_indexer(session, client.app.state.secret_box, name=f"TestRouteIdx-{uuid4().hex[:8]}")
    session.commit()

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClient:
        def __init__(self, *a, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def caps(self): return Caps(movie_search_params=frozenset(["q"]), categories=[2000])

    routes_mod.TorznabClient = MockClient
    client.post(f"/api/v1/indexers/{idx.id}/test")
    routes_mod.TorznabClient = original

    events = session.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(events) == 0


# ---------------------------------------------------------------------------
# RSS summary has "skipped"
# ---------------------------------------------------------------------------


def test_rss_summary_has_skipped(now):
    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    t = Title(
        type=TitleType.MOVIE, tmdb_id=9997, name="Skipped Movie",
        year=2024, status=TitleStatus.APPROVED, monitored=True,
    )
    db.add(t)
    seed_indexer(db, box, name="RssSkipped1")
    idx2 = seed_indexer(db, box, name="RssSkipped2")
    idx2.disabled_until = now["dt"] + timedelta(minutes=10)
    db.commit()

    result = rss_sync(
        db, secret_box=box, torznab_factory=factory_for([]),
        now=now["dt"],
    )
    assert "skipped" in result
    assert result["skipped"] == 1


def test_rss_due_ignores_backed_off_indexers(now):
    from all_togetharr.decisions.rss import rss_due
    from all_togetharr.platform.settings_store import SettingsStore

    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    idx = seed_indexer(db, box, name="BackoffRssIdx")
    idx.disabled_until = now["dt"] + timedelta(minutes=10)
    db.commit()

    ss = SettingsStore(db, box)
    assert rss_due(db, ss, now=now["dt"]) is False


# ---------------------------------------------------------------------------
# Grab limit raises GrabConflict
# ---------------------------------------------------------------------------


def test_grab_release_raises_grab_conflict_on_limit(now):
    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    idx = seed_indexer(db, box, name="LimitGrabIdx")
    idx.grab_limit_per_day = 1
    db.commit()
    db.refresh(idx)

    c = DownloadClientModel(
        kind="qbittorrent", base_url="https://qb.example.com",
        username="qbuser", password_encrypted=box.encrypt("qbpass"),
        category="movies", enabled=True,
    )
    db.add(c)
    db.commit()

    db.add(IndexerEvent(
        indexer_id=idx.id, kind="grab", ok=True, elapsed_ms=100,
        error_kind=None, created_at=datetime.now(UTC) - timedelta(hours=1),
    ))
    db.commit()

    t = Title(
        type=TitleType.MOVIE, tmdb_id=9003, name="Limit Grab",
        year=2024, status=TitleStatus.SEARCHING,
    )
    db.add(t)
    db.flush()
    seed_profile(db, t)

    r = Release(
        title_id=t.id, indexer_id=idx.id, indexer_name="TestIndexer",
        guid="g-limit-grab", name="Limit.Grab.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10, quality="WEBDL-1080p",
        accepted=True, magnet_url="magnet:?xt=urn:btih:limit-grab",
        rejections=[], flags=[],
    )
    db.add(r)
    db.commit()
    db.refresh(r)

    class FakeClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db, r, user=None, secret_box=box,
            client_factory=lambda u, k, p: FakeClient(),
        )
    assert "daily grab limit" in str(exc_info.value)


def test_manual_grab_route_returns_409_on_limit(client, session, now):
    login_as_admin(client)
    title = seed_movie(session, name=f"ManualLimit-{uuid4().hex[:8]}")
    seed_profile(session, title)
    box = client.app.state.secret_box
    idx = seed_indexer(session, box, name=f"ManualLimitIdx-{uuid4().hex[:8]}")
    idx.grab_limit_per_day = 1
    session.commit()

    session.add(IndexerEvent(
        indexer_id=idx.id, kind="grab", ok=True, elapsed_ms=100,
        error_kind=None, created_at=datetime.now(UTC) - timedelta(hours=1),
    ))
    session.commit()

    r = Release(
        title_id=title.id, indexer_id=idx.id, indexer_name="TestIndexer",
        guid="g-manual-limit", name="Manual.Limit.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10, quality="WEBDL-1080p",
        accepted=True, magnet_url="magnet:?xt=urn:btih:manual-limit",
        rejections=[], flags=[],
    )
    session.add(r)
    session.commit()
    session.refresh(r)

    response = client.post(f"/api/v1/releases/{r.id}/grab")
    assert response.status_code == 409


# ---------------------------------------------------------------------------
# Stats endpoint tests
# ---------------------------------------------------------------------------


def test_stats_endpoint_counts_and_failure_rate(client, session, now):
    login_as_admin(client)
    idx = seed_indexer(session, client.app.state.secret_box)
    session.commit()

    now_dt = datetime.now(UTC)
    for i in range(2):
        session.add(IndexerEvent(
            indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
            error_kind=None, created_at=now_dt - timedelta(hours=i),
        ))
    session.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=False, elapsed_ms=50,
        error_kind="unreachable", created_at=now_dt - timedelta(hours=3),
    ))
    session.add(IndexerEvent(
        indexer_id=idx.id, kind="grab", ok=True, elapsed_ms=200,
        error_kind=None, created_at=now_dt - timedelta(hours=1),
    ))
    session.commit()

    response = client.get("/api/v1/indexers/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["days"] == 7
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["queries"] == 3
    assert item["query_failures"] == 1
    assert item["grab_failures"] == 0
    assert item["failure_rate"] == pytest.approx(1 / 3, abs=0.001)
    assert item["avg_response_ms"] == 100
    assert item["queries_last_24h"] == 3
    assert item["grabs_last_24h"] == 1
    assert item["status"] == "ok"


def test_stats_status_values(client, session, now):
    login_as_admin(client)
    uid = uuid4().hex[:8]
    box = client.app.state.secret_box
    seed_indexer(session, box, name=f"DisabledStats-{uid}", enabled=False)
    backoff_idx = seed_indexer(session, box, name=f"BackoffStats-{uid}")
    backoff_idx.disabled_until = datetime.now(UTC) + timedelta(minutes=10)
    failing_idx = seed_indexer(session, box, name=f"FailingStats-{uid}")
    session.commit()

    record_failure(session, failing_idx, "unreachable")
    session.commit()

    response = client.get("/api/v1/indexers/stats")
    assert response.status_code == 200
    items = {i["name"]: i["status"] for i in response.json()["items"]}
    assert items[f"DisabledStats-{uid}"] == "disabled"
    assert items[f"BackoffStats-{uid}"] == "backoff"
    assert items[f"FailingStats-{uid}"] == "failing"


def test_stats_days_window(client, session):
    """API-based: seed indexer + two query events (8d and 1d), verify days filter."""
    login_as_admin(client)
    idx = seed_indexer(session, client.app.state.secret_box)
    now_dt = datetime.now(UTC)
    session.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
        error_kind=None, created_at=now_dt - timedelta(days=8),
    ))
    session.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=True, elapsed_ms=200,
        error_kind=None, created_at=now_dt - timedelta(days=1),
    ))
    session.commit()

    resp_7 = client.get("/api/v1/indexers/stats", params={"days": 7})
    assert resp_7.status_code == 200
    assert resp_7.json()["items"][0]["queries"] == 1

    resp_30 = client.get("/api/v1/indexers/stats", params={"days": 30})
    assert resp_30.status_code == 200
    assert resp_30.json()["items"][0]["queries"] == 2


def test_stats_manager_gets_200(client, session):
    """Manager (not admin) can access /api/v1/indexers/stats."""
    login_as(client, Role.MANAGER)
    seed_indexer(session, client.app.state.secret_box)
    session.commit()
    assert client.get("/api/v1/indexers/stats").status_code == 200


def test_stats_viewer_gets_403(client, session):
    """Viewer cannot access /api/v1/indexers/stats."""
    login_as(client, Role.VIEWER)
    assert client.get("/api/v1/indexers/stats").status_code == 403


def test_stats_422_for_days_0_and_91(client, session):
    login_as_admin(client)
    assert client.get("/api/v1/indexers/stats", params={"days": 0}).status_code == 422
    assert client.get("/api/v1/indexers/stats", params={"days": 91}).status_code == 422


def test_stats_expired_backoff_with_failures(client, session, now):
    """Expired disabled_until with consecutive_failures > 0 -> status is 'failing'."""
    login_as_admin(client)
    uid = uuid4().hex[:8]
    box = client.app.state.secret_box
    idx = seed_indexer(session, box, name=f"ExpBackoff-{uid}")
    idx.disabled_until = now["dt"] - timedelta(minutes=10)
    session.commit()

    record_failure(session, idx, "unreachable", now=now["dt"])
    session.commit()

    resp = client.get("/api/v1/indexers/stats")
    assert resp.status_code == 200
    item = [i for i in resp.json()["items"] if i["name"] == f"ExpBackoff-{uid}"][0]
    assert item["status"] == "failing"


# ---------------------------------------------------------------------------
# prune_events tests
# ---------------------------------------------------------------------------


def test_prune_events_deletes_only_old_events(now):
    engine, db = make_db(now["tmp_path"])
    box = SecretBox(Fernet.generate_key())
    idx = seed_indexer(db, box)
    db.commit()
    db.refresh(idx)

    db.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=True, elapsed_ms=100,
        error_kind=None, created_at=now["dt"] - timedelta(days=40),
    ))
    db.add(IndexerEvent(
        indexer_id=idx.id, kind="query", ok=True, elapsed_ms=200,
        error_kind=None, created_at=now["dt"] - timedelta(days=5),
    ))
    db.commit()

    count = prune_events(db, now=now["dt"], days=30)
    assert count == 1

    remaining = db.query(IndexerEvent).filter_by(indexer_id=idx.id).all()
    assert len(remaining) == 1
    assert remaining[0].elapsed_ms == 200


# ---------------------------------------------------------------------------
# Indexer create/update accepts limits
# ---------------------------------------------------------------------------


def test_create_indexer_accepts_limits(admin, session):
    from uuid import uuid4
    response = admin.post("/api/v1/indexers", json={
        "name": f"LimitCreate-{uuid4().hex[:8]}",
        "base_url": "https://example.com/api", "api_key": API_KEY,
        "categories": [2000], "priority": 25, "enabled": True,
        "query_limit_per_day": 10, "grab_limit_per_day": 5,
    })
    assert response.status_code == 201
    body = response.json()
    assert body["query_limit_per_day"] == 10
    assert body["grab_limit_per_day"] == 5

    stored = session.get(Indexer, body["id"])
    assert stored.query_limit_per_day == 10
    assert stored.grab_limit_per_day == 5


def test_update_indexer_accepts_limits(admin, session):
    from uuid import uuid4
    resp = admin.post("/api/v1/indexers", json={
        "name": f"LimitUpdate-{uuid4().hex[:8]}",
        "base_url": "https://example.com/api", "api_key": API_KEY,
        "categories": [2000], "priority": 25, "enabled": True,
    })
    idx_id = resp.json()["id"]

    response = admin.put(f"/api/v1/indexers/{idx_id}", json={
        "query_limit_per_day": 15, "grab_limit_per_day": 8,
    })
    assert response.status_code == 200
    body = response.json()
    assert body["query_limit_per_day"] == 15
    assert body["grab_limit_per_day"] == 8


def test_create_rejects_zero_limit(admin):
    from uuid import uuid4
    assert admin.post("/api/v1/indexers", json={
        "name": f"ZeroLimit-{uuid4().hex[:8]}",
        "base_url": "https://example.com/api", "api_key": API_KEY,
        "categories": [2000], "priority": 25, "enabled": True,
        "query_limit_per_day": 0,
    }).status_code == 422


def test_update_rejects_zero_limit(admin, session):
    from uuid import uuid4
    resp = admin.post("/api/v1/indexers", json={
        "name": f"ZeroUpdate-{uuid4().hex[:8]}",
        "base_url": "https://example.com/api", "api_key": API_KEY,
        "categories": [2000], "priority": 25, "enabled": True,
    })
    idx_id = resp.json()["id"]

    assert admin.put(f"/api/v1/indexers/{idx_id}", json={
        "query_limit_per_day": 0,
    }).status_code == 422


def test_update_clears_limit_with_null(admin, session):
    """PUT with null clears the limit; PUT without the field keeps it."""
    from uuid import uuid4
    resp = admin.post("/api/v1/indexers", json={
        "name": f"NullClear-{uuid4().hex[:8]}",
        "base_url": "https://example.com/api", "api_key": API_KEY,
        "categories": [2000], "priority": 25, "enabled": True,
        "query_limit_per_day": 10, "grab_limit_per_day": 5,
    })
    assert resp.status_code == 201
    idx_id = resp.json()["id"]

    response = admin.put(f"/api/v1/indexers/{idx_id}", json={
        "query_limit_per_day": None, "grab_limit_per_day": None,
    })
    assert response.status_code == 200
    assert response.json()["query_limit_per_day"] is None
    assert response.json()["grab_limit_per_day"] is None

    response = admin.put(f"/api/v1/indexers/{idx_id}", json={
        "enabled": True,
    })
    assert response.status_code == 200
    assert response.json()["query_limit_per_day"] is None
    assert response.json()["grab_limit_per_day"] is None


# ---------------------------------------------------------------------------
# Migration tests
# ---------------------------------------------------------------------------


def test_migration_upgrade_downgrade_to_0028(settings, tmp_path, monkeypatch):
    engine = create_db_engine(settings)
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "indexer_events" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "query_limit_per_day" in cols
    assert "grab_limit_per_day" in cols
    assert "disabled_until" in cols

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0028_media_info")

    insp = sa_inspect(engine)
    assert "indexer_events" not in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "query_limit_per_day" not in cols
    assert "grab_limit_per_day" not in cols
    assert "disabled_until" not in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "indexer_events" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "query_limit_per_day" in cols
    assert "grab_limit_per_day" in cols
    assert "disabled_until" in cols

    engine.dispose()


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def now(tmp_path):
    dt = datetime(2025, 1, 15, 12, 0, 0, tzinfo=UTC)
    return {"dt": dt, "tmp_path": tmp_path}


@pytest.fixture
def admin(client):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, "Admin", Role.ADMIN, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": "Admin", "password": PASSWORD})
    assert response.status_code == 200
    return client


@pytest.fixture
def db_session(tmp_path):
    engine, db = make_db(tmp_path)
    yield db
    db.close()
    engine.dispose()


@pytest.fixture
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture
def indexer_encrypted(db_session, secret_box):
    idx = Indexer(
        name="TestIndexer", base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt(API_KEY), categories=[2000],
        priority=25, enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


@pytest.fixture
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent", base_url="https://qb.example.com",
        username="qbuser", password_encrypted=secret_box.encrypt("qbpass"),
        category="movies", enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c
