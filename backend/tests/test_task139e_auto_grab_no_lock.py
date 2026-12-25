"""Task 139e: auto_search_title must not hold SQLite's write lock across
network calls (torrent fetch, client add), and must commit the caller's
pending writes before the search starts.

Every mutant is caught by this file alone:

- M1: no commit after the eligibility check -> test 3
- M2: no commit after search_title          -> tests 1 and 2
- M3: no commit after a ReleaseFetchError   -> test 4
- M4: the commit after search_title moved
      after the grab loop                   -> tests 1 and 2
- M5: the first commit moved before the
      eligibility check                     -> test 7
- M6: the continue after a fetch failure
      replaced by return "fetch_failed"     -> test 6
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.auto import auto_search_title
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.downloads.fetch import (
    FetchedRelease,
    ReleaseFetchError,
    ReleaseFetchErrorKind,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.torznab import Caps, TorznabRelease
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.jobs.queue import enqueue


def can_write(db_path: str) -> bool:
    probe = sqlite3.connect(db_path, timeout=0, isolation_level=None)
    try:
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
        return True
    except sqlite3.OperationalError:
        return False
    finally:
        probe.close()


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
    def __init__(self, releases, on_search=None):
        self.releases = releases
        self.on_search = on_search

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(
            movie_search_params=frozenset(["q", "imdbid", "tmdbid"]),
            categories=[2000],
        )

    def search_movie(self, caps, **kw):
        if self.on_search is not None:
            self.on_search()
        return list(self.releases)


def factory_for(releases, on_search=None):
    def factory(base_url, api_key):
        return FakeTorznab(releases, on_search=on_search)

    return factory


class MockClient:
    def __init__(self, add_requests, on_add=None):
        self.add_requests = add_requests
        self.on_add = on_add

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ensure_category(self, name):
        pass

    def add(self, request):
        if self.on_add is not None:
            self.on_add()
        self.add_requests.append(request)


def client_factory_for(add_requests, on_add=None):
    def factory(u, k, p):
        return MockClient(add_requests, on_add=on_add)

    return factory


def seed_movie(db):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=5139,
        name="Auto Hero",
        year=2024,
        status=TitleStatus.APPROVED,
        monitored=True,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db, title):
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
    indexer = Indexer(
        name="AutoIdx",
        base_url="https://auto.example.com/api",
        api_key_encrypted=box.encrypt("auto-search-indexer-key-12345"),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db.add(indexer)
    db.flush()
    return indexer


def seed_client_config(db, box):
    config = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db.add(config)
    db.flush()
    return config


def seed_all(db, client):
    # The job runner writes to the database on its poll ticks; stop it so a
    # background job cannot hold the SQLite write lock during a probe.
    client.app.state.job_runner.stop()
    box = client.app.state.secret_box
    title = seed_movie(db)
    seed_profile(db, title)
    seed_indexer(db, box)
    seed_client_config(db, box)
    return box, title


def test_no_write_lock_during_torrent_fetch(client, session):
    box, title = seed_all(session, client)
    session.commit()
    db_path = client.app.state.engine.url.database

    release = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264",
        "guid-dl-1",
        10,
        download_url="https://auto.example.com/dl/1?apikey=***",
    )
    probes = []

    def fetcher(url):
        probes.append(can_write(db_path))
        return FetchedRelease(magnet="magnet:?xt=urn:btih:abc")

    adds = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([release]),
        client_factory=client_factory_for(adds),
        fetcher=fetcher,
    )
    assert outcome == "grabbed"
    assert probes == [True]


def test_no_write_lock_during_client_add(client, session):
    box, title = seed_all(session, client)
    session.commit()
    db_path = client.app.state.engine.url.database

    release = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264",
        "guid-magnet-1",
        10,
        magnet="magnet:?xt=urn:btih:abc",
    )
    probes = []

    def on_add():
        probes.append(can_write(db_path))

    adds = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([release]),
        client_factory=client_factory_for(adds, on_add=on_add),
    )
    assert outcome == "grabbed"
    assert probes == [True]


def test_caller_writes_committed_before_search(client, session):
    box, title = seed_all(session, client)
    session.commit()
    db_path = client.app.state.engine.url.database

    marker = enqueue(session, "marker", run_at=datetime(2099, 1, 1, tzinfo=UTC))
    session.flush()  # in the open transaction, not committed

    probes = []

    def on_search():
        probes.append(can_write(db_path))

    release = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264",
        "guid-commit-1",
        10,
        download_url="https://auto.example.com/dl/1?apikey=***",
    )
    adds = []
    auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([release], on_search=on_search),
        client_factory=client_factory_for(adds),
        fetcher=lambda url: FetchedRelease(magnet="magnet:?xt=urn:btih:abc"),
    )
    assert probes == [True]

    session.rollback()
    still = session.get(Job, marker.id)
    assert still is not None  # the marker survived: it was committed


def test_failed_fetch_is_saved_before_next_candidate(client, session):
    box, title = seed_all(session, client)
    session.commit()
    db_path = client.app.state.engine.url.database

    url1 = "https://auto.example.com/dl/1"
    url2 = "https://auto.example.com/dl/2"
    better = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264", "guid-bad", 100,
        download_url=url1 + "?apikey=***",
    )
    worse = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264", "guid-good", 10,
        download_url=url2 + "?apikey=***",
    )
    probes = []

    def fetcher(url):
        probes.append(can_write(db_path))
        if url.startswith(url1):
            raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
        return FetchedRelease(magnet="magnet:?xt=urn:btih:abc")

    adds = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([better, worse]),
        client_factory=client_factory_for(adds),
        fetcher=fetcher,
    )
    assert outcome == "grabbed"
    assert len(probes) == 2
    assert probes[1] is True

    session.rollback()
    failures = (
        session.query(IndexerEvent)
        .filter(IndexerEvent.kind == "grab", IndexerEvent.ok.is_(False))
        .all()
    )
    assert len(failures) == 1


def test_grab_outcome_and_rows_unchanged(client, session):
    box, title = seed_all(session, client)
    session.commit()

    release = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264",
        "guid-dl-1",
        10,
        download_url="https://auto.example.com/dl/1?apikey=***",
    )
    adds = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([release]),
        client_factory=client_factory_for(adds),
        fetcher=lambda url: FetchedRelease(magnet="magnet:?xt=urn:btih:abc"),
    )
    session.commit()

    assert outcome == "grabbed"
    downloads = session.query(Download).filter(Download.title_id == title.id).all()
    assert len(downloads) == 1
    assert len(adds) == 1
    session.refresh(title)
    assert title.status is TitleStatus.DOWNLOADING


def test_fetch_failure_event_recorded(client, session):
    box, title = seed_all(session, client)
    session.commit()

    url1 = "https://auto.example.com/dl/1"
    url2 = "https://auto.example.com/dl/2"
    better = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264", "guid-bad", 100,
        download_url=url1 + "?apikey=***",
    )
    worse = make_release(
        "Auto.Hero.2024.1080p.WEB-DL.x264", "guid-good", 10,
        download_url=url2 + "?apikey=***",
    )

    def fetcher(url):
        if url.startswith(url1):
            raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
        return FetchedRelease(magnet="magnet:?xt=urn:btih:abc")

    adds = []
    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([better, worse]),
        client_factory=client_factory_for(adds),
        fetcher=fetcher,
    )
    session.commit()

    assert outcome == "grabbed"
    failures = (
        session.query(IndexerEvent)
        .filter(IndexerEvent.kind == "grab", IndexerEvent.ok.is_(False))
        .all()
    )
    assert len(failures) == 1
    assert failures[0].error_kind == "fetch_failed"

    downloads = session.query(Download).filter(Download.title_id == title.id).all()
    assert len(downloads) == 1
    assert downloads[0].release_guid == "guid-good"


def test_skipped_title_commits_nothing_extra(client, session):
    box = client.app.state.secret_box
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=5139,
        name="Auto Hero",
        year=2024,
        status=TitleStatus.AVAILABLE,
        monitored=True,
    )
    session.add(title)
    session.flush()

    marker = enqueue(session, "marker", run_at=datetime(2099, 1, 1, tzinfo=UTC))
    session.flush()  # in the open transaction, not committed

    outcome = auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=factory_for([]),
    )
    assert outcome == "skipped"

    session.rollback()
    assert session.get(Job, marker.id) is None  # eligibility check returns first
