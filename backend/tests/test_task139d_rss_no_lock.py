"""Task 139d: rss_sync holds no SQLite write lock while calling indexers."""

import itertools
import sqlite3
from datetime import UTC, datetime
from types import SimpleNamespace

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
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
# Fakes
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
        return Caps(movie_search_params=frozenset(["q", "imdbid", "tmdbid"]), categories=[2000])

    def rss(self, categories=None):
        return []


def make_torznab_factory():
    def factory(base_url, api_key):
        return FakeTorznab(base_url, api_key)

    return factory


class FakeCardigann:
    """A cardigann adapter that is its own context manager."""

    def __init__(self, name, db_path):
        self.name = name
        self.db_path = db_path
        self.secrets = [f"pk_{name}"]
        self.idx = None  # set to the Indexer this adapter serves
        self.probes = []
        self.rss_exc = None
        self.probe_before_rss = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        if self.idx is not None and getattr(self, "_touch_on_exit", False):
            self.idx.session_encrypted = "blob"
        return False

    def rss(self, categories=None):
        self.probes.append(can_write(self.db_path))
        if self.rss_exc is not None:
            raise self.rss_exc
        guid = f"https://tracker.test/dl/{self.name}?passkey=pk_{self.name}"
        return [
            ReleaseItem(
                guid=guid,
                title="Task 139d Movie 2024 1080p WEB-DL x264-GRP",
                size_bytes=2_000_000_000,
                seeders=10,
                peers=12,
                download_url=guid,
                magnet_url=None,
                published_at=None,
                info_url=None,
                flags=frozenset(),
            )
        ]


def make_cardigann_factory(adapters, session):
    def factory(idx):
        adapter = adapters[idx.name]
        adapter.idx = idx
        # The real CardigannFactory.__call__ reads settings from the DB
        # (SettingsStore.get). That query is the autoflush point: without
        # db.no_autoflush in rss_sync's fetch phase, it would flush the
        # previous adapter's __exit__ write to session_encrypted and hold
        # the SQLite write lock across this indexer's network call.
        session.query(Indexer).filter_by(name=idx.name).count()
        return adapter

    return factory


# ----------------------------------------------------------------------
# Seed helpers
# ----------------------------------------------------------------------


def seed_movie(db):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=6139,
        name="Task 139d Movie",
        year=2024,
        status=TitleStatus.APPROVED,
        monitored=True,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db):
    if db.query(QualityProfile).filter_by(is_default=True).first() is not None:
        return
    profile = QualityProfile(
        name="Task 139d HD",
        qualities=["WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    return profile


def seed_cardigann_indexer(db, name, priority, **extra):
    idx = Indexer(
        name=name,
        kind="cardigann",
        definition_file="testdef",
        settings_encrypted="x",
        # The DB has a unique constraint on (kind, definition_file, url),
        # so each cardigann indexer needs a distinct URL.
        url=f"https://{name}.tracker.test/",
        categories=[2000],
        priority=priority,
        enabled=True,
        supports_rss=True,
        **extra,
    )
    db.add(idx)
    db.flush()
    return idx


def setup(client, session, names=("c1", "c2")):
    # The app's background JobRunner writes job rows right after startup,
    # which would collide with the lock probes. These tests probe the write
    # lock directly, so stop the runner first.
    client.app.state.job_runner.stop()
    box = client.app.state.secret_box
    db_path = client.app.state.engine.url.database
    seed_movie(session)
    seed_profile(session)
    adapters = {}
    for i, name in enumerate(names):
        seed_cardigann_indexer(session, name, priority=i + 1)
        adapters[name] = FakeCardigann(name, db_path)
    session.commit()
    return box, db_path, adapters


def run(client, session, box, adapters, now):
    return rss_sync(
        session,
        secret_box=box,
        torznab_factory=make_torznab_factory(),
        cardigann_factory=make_cardigann_factory(adapters, session),
        client_factory=None,
        fetcher=None,
        now=now,
    )


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


def test_no_write_lock_during_second_indexer_rss(client, session):
    """The write lock is not held while the second indexer fetches RSS."""
    box, db_path, adapters = setup(client, session)
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = run(client, session, box, adapters, now)

    assert result["indexers"] == 2
    assert result["failed"] == 0
    # c1 succeeded first; if its writes were flushed and the lock held,
    # c2's probe would fail. With the fetch phase first, it must succeed.
    assert adapters["c2"].probes == [True]


def test_no_write_lock_after_failed_rss(client, session):
    """A failed fetch does not leave the lock held for the next indexer."""
    box, db_path, adapters = setup(client, session)
    adapters["c1"].rss_exc = TorznabError(TorznabErrorKind.UNREACHABLE)
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = run(client, session, box, adapters, now)

    assert result["failed"] == 1
    assert adapters["c2"].probes == [True]


def test_client_exit_write_not_flushed_early(client, session):
    """A write the cardigann client's __exit__ sets is not autoflushed early."""
    box, db_path, adapters = setup(client, session)
    adapters["c1"]._touch_on_exit = True
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = run(client, session, box, adapters, now)

    assert result["indexers"] == 2
    assert adapters["c2"].probes == [True]
    session.commit()
    session.refresh(adapters["c1"].idx)
    assert adapters["c1"].idx.session_encrypted == "blob"


def test_summary_and_rows_unchanged(client, session):
    """Both indexers succeed: summary, last_rss_at and rows are as before."""
    box, db_path, adapters = setup(client, session)
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = run(client, session, box, adapters, now)

    assert result["indexers"] == 2
    assert result["failed"] == 0
    assert result["items"] == 2
    session.commit()
    for name in ("c1", "c2"):
        idx = session.query(Indexer).filter_by(name=name).one()
        assert idx.last_rss_at is not None
    movie = session.query(Title).filter_by(tmdb_id=6139).one()
    rows = session.query(Release).filter_by(title_id=movie.id).count()
    assert rows == 2
    # Each indexer's stored release guid has its own secret cleaned with
    # the same replacement _clean_secrets uses, so a row written with another
    # indexer's plain_key cannot pass.
    for name in ("c1", "c2"):
        idx = session.query(Indexer).filter_by(name=name).one()
        row = session.query(Release).filter_by(title_id=movie.id, indexer_id=idx.id).one()
        assert row.guid == f"https://tracker.test/dl/{name}?passkey=***"
        assert f"pk_{name}" not in row.guid
    for name in ("c1", "c2"):
        row = session.query(Release).filter(
            Release.title_id == movie.id,
            Release.guid.contains(f"pk_{name}"),
        ).first()
        assert row is None


def test_elapsed_ms_recorded_per_indexer(client, session, monkeypatch):
    """Each indexer's rss event records the real fetch duration."""
    box, db_path, adapters = setup(client, session)
    adapters["c1"].rss_exc = TorznabError(TorznabErrorKind.UNREACHABLE)
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)
    # rss_sync calls time.monotonic exactly twice per indexer: once for t0
    # before the network call and once after it, on both the TorznabError
    # path and the success path.  Stepping 0.05 s per call therefore
    # measures exactly 50 ms for each indexer.
    counter = itertools.count(start=0, step=0.05)
    monkeypatch.setattr(
        "all_togetharr.decisions.rss.time",
        SimpleNamespace(monotonic=lambda: next(counter)),
    )

    run(client, session, box, adapters, now)
    session.commit()

    events = session.query(IndexerEvent).filter_by(kind="rss").all()
    by_indexer = {event.indexer_id: event for event in events}
    for name in ("c1", "c2"):
        idx = session.query(Indexer).filter_by(name=name).one()
        event = by_indexer[idx.id]
        assert event.elapsed_ms == 50
    c1_idx = session.query(Indexer).filter_by(name="c1").one()
    c2_idx = session.query(Indexer).filter_by(name="c2").one()
    assert by_indexer[c1_idx.id].ok is False
    assert by_indexer[c1_idx.id].error_kind == TorznabErrorKind.UNREACHABLE
    assert by_indexer[c2_idx.id].ok is True


def test_skipped_indexer_counts(client, session):
    """A disabled_until indexer is skipped and its adapter never called."""
    box, db_path, adapters = setup(client, session)
    c1 = session.query(Indexer).filter_by(name="c1").one()
    c1.disabled_until = datetime(2099, 1, 1, tzinfo=UTC)
    session.commit()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = run(client, session, box, adapters, now)

    assert adapters["c1"].probes == []
    if "skipped" in result:
        assert result["skipped"] == 1
    assert adapters["c2"].probes == [True]