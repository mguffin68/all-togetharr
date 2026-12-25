"""Task 139f: auto_search_scope commits before each network step.

The movie auto-search (task 139e) commits before every indexer and client
network call so SQLite's write lock is never held while a .torrent is
fetched or a release is added to qBittorrent.  This file proves the same
for ``auto_search_scope`` (episodes and season packs), including the
multi-grab season case where each successful grab's writes are committed
before the next candidate's fetch and client add.
"""

import sqlite3
from datetime import UTC, datetime

import pytest

from all_togetharr.catalog.models import (
    Episode,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.auto_series import auto_search_scope
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.fetch import (
    FetchedRelease,
    ReleaseFetchError,
    ReleaseFetchErrorKind,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.jobs.queue import enqueue

NOW = datetime(2025, 1, 1, tzinfo=UTC)


# ---------------------------------------------------------------------------
# Lock probe
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Fake torznab factory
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
    """Context-manager torznab client that replays a fixed release list.

    When ``db_path`` and ``probes`` are given, each ``search_tv`` call
    records whether the database write lock is free at that moment.
    """

    def __init__(self, releases, db_path=None, probes=None):
        self.releases = releases
        self.db_path = db_path
        self.probes = probes

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(
            movie_search_params=frozenset(["q", "imdbid", "tmdbid"]),
            tv_search_params=frozenset(
                ["q", "imdbid", "tvdbid", "season", "episode"]
            ),
            categories=[5000],
        )

    def search_tv(self, caps, **kwargs):
        if self.probes is not None:
            self.probes.append(can_write(self.db_path))
        return self.releases


def factory_for(releases, db_path=None, probes=None):
    def factory(base_url, api_key):
        return FakeTorznab(releases, db_path=db_path, probes=probes)

    return factory


# ---------------------------------------------------------------------------
# Fake download client
# ---------------------------------------------------------------------------


class MockClient:
    """Context-manager download client.

    ``add`` appends to ``add_requests``, records a lock probe when
    ``db_path``/``probes`` are given, and raises ``DownloadClientError``
    on the call whose 1-based ordinal is ``fail_on``.  ``state`` is a
    shared dict counting add calls across client instances (the factory
    builds one client per grab).
    """

    def __init__(self, add_requests, db_path=None, probes=None, fail_on=None,
                 state=None):
        self.add_requests = add_requests
        self.db_path = db_path
        self.probes = probes
        self.fail_on = fail_on
        self.state = state if state is not None else {"add_calls": 0}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ensure_category(self, name):
        pass

    def add(self, request):
        self.state["add_calls"] += 1
        if self.probes is not None:
            self.probes.append(can_write(self.db_path))
        if self.fail_on is not None and self.state["add_calls"] == self.fail_on:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        self.add_requests.append(request)


def client_factory_for(add_requests, db_path=None, probes=None, fail_on=None):
    state = {"add_calls": 0}

    def factory(u, k, p):
        return MockClient(
            add_requests, db_path=db_path, probes=probes, fail_on=fail_on,
            state=state,
        )

    return factory


# ---------------------------------------------------------------------------
# Seed helpers
# ---------------------------------------------------------------------------


def seed_series(db, tmdb_id):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name="Test Series",
        monitored=True,
        status=TitleStatus.SEARCHING,
        series_type="standard",
    )
    db.add(title)
    db.flush()
    return title


def seed_season(db, title, season_number, episodes):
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


def seed_profile(db, title):
    existing = db.query(QualityProfile).filter_by(is_default=True).first()
    if existing is not None:
        title.quality_profile_id = existing.id
        db.flush()
        return existing
    profile = QualityProfile(
        name="Auto HD",
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    title.quality_profile_id = profile.id
    db.flush()
    return profile


def seed_indexer(db, box):
    idx = Indexer(
        name="AutoIdx",
        base_url="https://auto.example.com/api",
        api_key_encrypted=box.encrypt("auto-series-key-12345"),
        categories=[5000],
        priority=25,
        enabled=True,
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
        category="tv",
        enabled=True,
    )
    db.add(c)
    db.flush()
    return c


def seed_release(
    db,
    title,
    name,
    episode_ids,
    indexer_id,
    seeders=10,
    magnet="magnet:?fake",
    download_url_encrypted=None,
):
    r = Release(
        title_id=title.id,
        indexer_id=indexer_id,
        indexer_name="AutoIdx",
        guid=f"guid-{name}",
        name=name,
        size_bytes=1_000_000_000,
        seeders=seeders,
        accepted=True,
        rejections=[],
        flags=[],
        magnet_url=magnet,
        download_url_encrypted=download_url_encrypted,
        episode_ids=episode_ids,
        season_pack=False,
        score=0,
        format_score=0,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def _setup(client, session):
    # Stop the job runner: it writes to the database on its poll ticks and
    # would make the lock probe flaky.
    client.app.state.job_runner.stop()
    box = client.app.state.secret_box
    db_path = client.app.state.engine.url.database
    return box, db_path


def _episode_ids(session, title):
    eps = (
        session.query(Episode)
        .filter(Episode.title_id == title.id)
        .order_by(Episode.season_number, Episode.episode_number)
        .all()
    )
    return [e.id for e in eps]


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_second_grab_in_season_scope_sees_no_lock(client, session):
    """The second grab's client add sees a free write lock: the first
    grab's rows were committed before it."""
    box, db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13901)
    seed_season(
        session,
        title,
        1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
            {"episode_number": 3, "air_date": datetime(2024, 1, 3)},
        ],
    )
    seed_profile(session, title)
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    ep_ids = _episode_ids(session, title)
    seed_release(
        session, title, "Series.Name.S01E01.1080p", [ep_ids[0]],
        indexer_id=idx.id, seeders=10,
    )
    seed_release(
        session, title, "Series.Name.S01E02.1080p", [ep_ids[1]],
        indexer_id=idx.id, seeders=9,
    )

    add_requests: list = []
    probes: list = []
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        None,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(
            add_requests, db_path=db_path, probes=probes
        ),
        recheck=True,
        now=NOW,
    )

    assert outcome == "grabbed"
    assert len(add_requests) == 2
    # The second probe fails without the commit after the first grab.
    assert probes == [True, True]


def test_caller_writes_committed_before_search(client, session):
    """An uncommitted caller write (the marker job) is committed before
    search_title makes its indexer network call."""
    box, db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13902)
    seed_season(
        session,
        title,
        1,
        [{"episode_number": 1, "air_date": datetime(2024, 1, 1)}],
    )
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    enqueue(session, "marker", run_at=datetime(2099, 1, 1, tzinfo=UTC))
    session.flush()

    probes: list = []
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([], db_path=db_path, probes=probes),
        recheck=False,
        now=NOW,
    )

    assert outcome == "no_results"
    assert probes == [True]
    session.rollback()
    # The marker survived the rollback: it was committed before the search.
    assert session.query(Job).filter(Job.name == "marker").first() is not None


def test_no_lock_during_grab_after_search(client, session):
    """With a live search, the grab's client add sees a free write lock:
    the search's writes were committed before the grab loop."""
    box, db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13903)
    seed_season(
        session,
        title,
        1,
        [{"episode_number": 1, "air_date": datetime(2024, 1, 1)}],
    )
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    search_releases = [
        make_release(
            "Test.Series.S01E01.1080p.WEB-DL.x264",
            "guid-search-s01e01",
            10,
            magnet="magnet:?fake",
        )
    ]

    add_requests: list = []
    probes: list = []
    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for(search_releases),
        client_factory=client_factory_for(
            add_requests, db_path=db_path, probes=probes
        ),
        recheck=False,
        now=NOW,
    )

    assert outcome == "grabbed"
    assert probes == [True]


def test_failed_fetch_saved_before_next_candidate(client, session):
    """The failed fetch's IndexerEvent is committed before the next
    candidate's fetch network call."""
    box, db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13904)
    seed_season(
        session,
        title,
        1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    seed_profile(session, title)
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    ep_ids = _episode_ids(session, title)
    # Fetch-path releases: no magnet, encrypted download URL.  E01 has more
    # seeders so it is the first candidate; its fetch fails.
    seed_release(
        session, title, "Series.Name.S01E01.1080p", [ep_ids[0]],
        indexer_id=idx.id, seeders=10, magnet=None,
        download_url_encrypted=box.encrypt(
            "https://auto.example.com/dl/1?apikey=***"
        ),
    )
    seed_release(
        session, title, "Series.Name.S01E02.1080p", [ep_ids[1]],
        indexer_id=idx.id, seeders=5, magnet=None,
        download_url_encrypted=box.encrypt(
            "https://auto.example.com/dl/2?apikey=***"
        ),
    )

    probes: list = []
    state = {"calls": 0}

    def fetcher(url):
        state["calls"] += 1
        if state["calls"] == 1:
            raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
        probes.append(can_write(db_path))
        return FetchedRelease(magnet="magnet:?xt=urn:btih:abc")

    add_requests: list = []
    auto_search_scope(
        session,
        title.id,
        1,
        None,
        secret_box=box,
        torznab_factory=factory_for([]),
        client_factory=client_factory_for(add_requests),
        fetcher=fetcher,
        recheck=True,
        now=NOW,
    )

    # The second candidate's fetch saw a free write lock.
    assert probes == [True]
    session.rollback()
    events = (
        session.query(IndexerEvent)
        .filter(
            IndexerEvent.kind == "grab",
            IndexerEvent.ok.is_(False),
            IndexerEvent.error_kind == "fetch_failed",
        )
        .all()
    )
    # The failed fetch's event survived the rollback: it was committed.
    assert len(events) == 1


def test_first_grab_kept_when_second_client_add_fails(client, session):
    """A client-add failure on the second grab does not roll back the
    first grab: it was committed, matching what is really in qBittorrent."""
    box, _db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13905)
    seed_season(
        session,
        title,
        1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1)},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2)},
        ],
    )
    seed_profile(session, title)
    idx = seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    ep_ids = _episode_ids(session, title)
    seed_release(
        session, title, "Series.Name.S01E01.1080p", [ep_ids[0]],
        indexer_id=idx.id, seeders=10,
    )
    seed_release(
        session, title, "Series.Name.S01E02.1080p", [ep_ids[1]],
        indexer_id=idx.id, seeders=9,
    )

    add_requests: list = []
    with pytest.raises(DownloadClientError):
        auto_search_scope(
            session,
            title.id,
            1,
            None,
            secret_box=box,
            torznab_factory=factory_for([]),
            client_factory=client_factory_for(add_requests, fail_on=2),
            recheck=True,
            now=NOW,
        )

    session.rollback()
    downloads = (
        session.query(Download).filter(Download.title_id == title.id).all()
    )
    # Exactly one download: the first grab was committed.
    assert len(downloads) == 1


def test_skipped_scope_commits_nothing(client, session):
    """A scope with no wanted episodes returns 'skipped' without
    committing the caller's uncommitted write."""
    box, _db_path = _setup(client, session)
    title = seed_series(session, tmdb_id=13906)
    seed_season(
        session,
        title,
        1,
        [
            {"episode_number": 1, "air_date": datetime(2024, 1, 1),
             "monitored": False},
            {"episode_number": 2, "air_date": datetime(2024, 1, 2),
             "monitored": False},
        ],
    )
    seed_profile(session, title)
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    enqueue(session, "marker", run_at=datetime(2099, 1, 1, tzinfo=UTC))
    session.flush()

    outcome = auto_search_scope(
        session,
        title.id,
        1,
        1,
        secret_box=box,
        torznab_factory=factory_for([]),
        recheck=True,
        now=NOW,
    )

    assert outcome == "skipped"
    session.rollback()
    # The marker is gone: the skipped path committed nothing.
    assert session.query(Job).filter(Job.name == "marker").first() is None