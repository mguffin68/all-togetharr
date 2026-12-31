"""Task 139c: search_title holds no SQLite write lock during indexer calls."""

import itertools
import sqlite3
from types import SimpleNamespace

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.search import search_title
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind

# ----------------------------------------------------------------------
# Lock probe
# ----------------------------------------------------------------------


def can_write(db_path) -> bool:
    probe = sqlite3.connect(db_path, timeout=0, isolation_level=None)
    try:
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()


# ----------------------------------------------------------------------
# Fake torznab factory
# ----------------------------------------------------------------------


class FakeTorznab:
    def __init__(self, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(movie_search_params=frozenset({"q", "imdbid", "tmdbid"}), categories=[2000])

    def search_movie(self, caps, **kwargs):
        return []


def make_torznab_factory():
    def factory(base_url, api_key):
        return FakeTorznab(base_url, api_key)

    return factory


# ----------------------------------------------------------------------
# Fake cardigann factory
# ----------------------------------------------------------------------


class FakeCardigann:
    def __init__(self, db_path, guid, error=None, secret="pk123"):
        self.secrets = [secret]
        self.db_path = db_path
        self.guid = guid
        self.error = error
        self.write_session_on_exit = False
        self.probes = []

    def caps(self):
        return Caps(movie_search_params=frozenset({"q"}), categories=[2000])

    def search_movie(self, caps, **kw):
        self.probes.append(can_write(self.db_path))
        if self.error is not None:
            raise self.error
        return [
            ReleaseItem(
                guid=self.guid,
                title="Task 139c Movie 2024 1080p WEB-DL x264-GRP",
                size_bytes=2_000_000_000,
                seeders=10,
                peers=12,
                download_url=self.guid,
                magnet_url=None,
                published_at=None,
                info_url=None,
                flags=frozenset(),
            )
        ]


class _CardigannCtx:
    def __init__(self, adapter, idx=None):
        self.adapter = adapter
        self.idx = idx

    def __enter__(self):
        return self.adapter

    def __exit__(self, *args):
        if self.idx is not None and self.adapter.write_session_on_exit:
            self.idx.session_encrypted = "blob"
        return False


def make_cardigann_factory(adapters_by_indexer_name):
    def factory(idx):
        return _CardigannCtx(adapters_by_indexer_name[idx.name], idx)

    return factory


# ----------------------------------------------------------------------
# Seed helpers
# ----------------------------------------------------------------------


def seed_movie(db):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=6139,
        name="Task 139c Movie",
        year=2024,
        status=TitleStatus.APPROVED,
        monitored=True,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db):
    if db.query(QualityProfile).filter_by(is_default=True).first() is not None:
        return db.query(QualityProfile).filter_by(is_default=True).first()
    profile = QualityProfile(
        name="Task 139c HD",
        qualities=["WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    return profile


def seed_cardigann_indexer(db, name, priority):
    idx = Indexer(
        name=name,
        kind="cardigann",
        definition_file="testdef",
        settings_encrypted="x",
        url=f"https://{name}.tracker.test/",
        categories=[2000],
        priority=priority,
        query_limit_per_day=1000,
        enabled=True,
    )
    db.add(idx)
    db.flush()
    return idx


def _setup(client, session, *indexer_specs):
    # The job runner writes to the database on its poll ticks; stop it so a
    # background job cannot hold the SQLite write lock during a probe.
    client.app.state.job_runner.stop()
    box = client.app.state.secret_box
    db_path = client.app.state.engine.url.database
    title = seed_movie(session)
    seed_profile(session)
    indexers = []
    adapters = {}
    for name, priority, adapter_kwargs in indexer_specs:
        indexers.append(seed_cardigann_indexer(session, name, priority))
        adapters[name] = FakeCardigann(
            db_path,
            adapter_kwargs.pop("guid"),
            secret=adapter_kwargs.pop("secret", "pk123"),
        )
        if adapter_kwargs:
            for key, value in adapter_kwargs.items():
                setattr(adapters[name], key, value)
    session.commit()
    return box, title, indexers, adapters


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


def test_no_write_lock_during_indexer_call_with_old_releases(client, session):
    box, title, (c1,), adapters = _setup(
        client, session, ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123"})
    )
    adapter = adapters["c1"]
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()

    adapter.probes.clear()
    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    assert adapter.probes == [True]
    session.commit()


def test_no_write_lock_during_second_indexer_call(client, session):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123"}),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=pk123"}),
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    assert adapters["c2"].probes == [True]
    session.commit()


def test_no_write_lock_after_failing_indexer(client, session):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        (
            "c1",
            1,
            {
                "guid": "https://tracker.test/dl/1?passkey=pk123",
                "error": TorznabError(TorznabErrorKind.UNREACHABLE),
            },
        ),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=pk123"}),
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    assert adapters["c2"].probes == [True]
    health = {h["id"]: h for h in result["indexers"]}
    assert health[c1.id]["ok"] is False
    assert health[c1.id]["error_kind"] == "unreachable"
    assert health[c2.id]["result_count"] == 1
    session.commit()


def test_results_unchanged(client, session):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123"}),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=pk123"}),
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()

    rows = session.query(Release).filter_by(title_id=title.id).all()
    assert len(rows) == 2
    assert [h["id"] for h in result["indexers"]] == [c1.id, c2.id]
    for health in result["indexers"]:
        assert health["ok"] is True
        assert health["result_count"] == 1
    # Outcomes are written in loop order: c1's row gets the lower id, and
    # the response sorts equal names by id, so c1 comes first.
    assert [r["indexer_id"] for r in result["releases"]] == [c1.id, c2.id]
    session.refresh(c1)
    session.refresh(c2)
    assert c1.last_success_at is not None
    assert c2.last_success_at is not None


def test_old_rows_replaced_not_duplicated(client, session):
    box, title, (c1,), adapters = _setup(
        client, session, ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123"})
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()
    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()

    rows = session.query(Release).filter_by(title_id=title.id).all()
    assert len(rows) == 1


def test_session_write_from_client_exit_not_flushed_early(client, session):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123"}),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=pk123"}),
    )
    adapters["c1"].write_session_on_exit = True
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    assert adapters["c2"].probes == [True]
    session.commit()
    session.refresh(c1)
    assert c1.session_encrypted == "blob"


def test_each_indexer_cleans_its_own_secret(client, session):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        ("c1", 1, {"guid": "https://tracker.test/dl/1?passkey=pk123", "secret": "pk123"}),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=abc456", "secret": "abc456"}),
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()

    row_c1 = session.query(Release).filter_by(title_id=title.id, indexer_id=c1.id).one()
    row_c2 = session.query(Release).filter_by(title_id=title.id, indexer_id=c2.id).one()
    assert row_c1.guid == "https://tracker.test/dl/1?passkey=***"
    assert row_c2.guid == "https://tracker.test/dl/2?passkey=***"
    for row in (row_c1, row_c2):
        assert "pk123" not in row.guid
        assert "abc456" not in row.guid


def test_elapsed_ms_recorded_per_indexer(client, session, monkeypatch):
    box, title, (c1, c2), adapters = _setup(
        client,
        session,
        (
            "c1",
            1,
            {
                "guid": "https://tracker.test/dl/1?passkey=pk123",
                "error": TorznabError(TorznabErrorKind.UNREACHABLE),
            },
        ),
        ("c2", 2, {"guid": "https://tracker.test/dl/2?passkey=pk123"}),
    )
    # search_title calls time.monotonic exactly twice per indexer: once
    # for t0 before the network call and once after it, on both the
    # success path and the TorznabError path.  Stepping 0.05 s per call
    # therefore measures exactly 50 ms for each indexer.
    counter = itertools.count(start=0, step=0.05)
    monkeypatch.setattr(
        "all_togetharr.decisions.search.time",
        SimpleNamespace(monotonic=lambda: next(counter)),
    )
    torznab_factory = make_torznab_factory()
    cardigann_factory = make_cardigann_factory(adapters)

    search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )
    session.commit()

    events = session.query(IndexerEvent).filter_by(kind="query").all()
    by_indexer = {event.indexer_id: event for event in events}
    assert by_indexer[c1.id].ok is False
    assert by_indexer[c1.id].elapsed_ms == 50
    assert by_indexer[c2.id].ok is True
    assert by_indexer[c2.id].elapsed_ms == 50