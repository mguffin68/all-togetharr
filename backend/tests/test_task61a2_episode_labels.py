"""Task 61a2: episode labels for downloads, and the series failure path."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Episode, Season, Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.downloads.episodes import episode_label, labels_for_downloads
from all_togetharr.downloads.grab import grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"
PASSWORD = "correct horse battery"


# ---------------------------------------------------------------------------
# db_session-based fixtures (direct DB access, no API)
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")

    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def run_migrations(engine):
    from all_togetharr.platform.migrations import run_migrations as _rm
    _rm(engine)


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def user():
    class User:
        id = 42
        name = "tester"
    return User()


@pytest.fixture()
def indexer_encrypted(db_session, secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt(API_KEY),
        categories=[5000],
        priority=25,
        enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


@pytest.fixture()
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="all-togetharr",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def series_title(db_session):
    t = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Breaking Bad",
        year=2008,
        series_type="standard",
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.flush()
    season = Season(season_number=1)
    for i, d in enumerate([
        datetime(2008, 1, 20), datetime(2008, 1, 27), datetime(2008, 2, 3),
    ], 1):
        ep = Episode(
            season_number=1,
            episode_number=i,
            air_date=d,
            monitored=True,
        )
        season.episodes.append(ep)
    t.seasons.append(season)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def series_title_multi_season(db_session):
    """A series with episodes across multiple seasons."""
    t = Title(
        type=TitleType.SERIES,
        tmdb_id=2081,
        name="The Big Bang Theory",
        year=2007,
        series_type="standard",
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.flush()

    season1 = Season(season_number=1)
    season2 = Season(season_number=2)
    for i, d in enumerate([
        datetime(2007, 9, 24), datetime(2007, 10, 1), datetime(2007, 10, 8),
    ], 1):
        ep = Episode(
            season_number=1,
            episode_number=i,
            air_date=d,
            monitored=True,
        )
        season1.episodes.append(ep)

    for i, d in enumerate([
        datetime(2008, 9, 22), datetime(2008, 9, 29),
    ], 5):
        ep = Episode(
            season_number=2,
            episode_number=i,
            air_date=d,
            monitored=True,
        )
        season2.episodes.append(ep)

    t.seasons.append(season1)
    t.seasons.append(season2)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def movie_title(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=123,
        name="The Matrix",
        year=1999,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.flush()
    db_session.commit()
    return t


def make_fake_client():
    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass
    return FakeClient()


def _seed_release(db, title, name, episode_ids=None, season_pack=False,
                  accepted=True, magnet_url="magnet:?fake"):
    r = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="TestIndexer",
        guid=f"guid-{name}",
        name=name,
        size_bytes=1_000_000_000,
        seeders=10,
        accepted=accepted,
        rejections=[],
        flags=[],
        magnet_url=magnet_url,
        episode_ids=episode_ids,
        season_pack=season_pack,
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return r


def make_fake_client_tag(tag_map=None):
    """Return a fake DownloadClient with a tag_map for get_by_tag."""
    _tag_map = tag_map or {}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag: str):
            return _tag_map.get(tag)
        def add(self, request):
            pass
        def remove(self, hash, *, delete_files=False):
            pass
        def version(self):
            return "4.6.0"
        def ensure_category(self, name):
            pass

    return FakeClient()


# ---------------------------------------------------------------------------
# Tests: episode_label unit
# ---------------------------------------------------------------------------


@dataclass
class _Ep:
    season_number: int
    episode_number: int


def test_episode_label_none_no_episodes():
    assert episode_label([], None) is None


def test_episode_label_single():
    assert episode_label([_Ep(1, 2)], None) == "S01E02"


def test_episode_label_range_same_season():
    assert episode_label([_Ep(1, 1), _Ep(1, 2), _Ep(1, 3)], None) == "S01E01-E03"


def test_episode_label_range_unsorted():
    assert episode_label([_Ep(1, 3), _Ep(1, 1), _Ep(1, 2)], None) == "S01E01-E03"


def test_episode_label_multi_season():
    assert episode_label([_Ep(1, 5), _Ep(2, 1)], None) == "S01E05-S02E01"


def test_episode_label_season_pack():
    assert episode_label([_Ep(1, 1), _Ep(1, 2), _Ep(1, 3)], True) == "Season 1"


def test_episode_label_season_pack_zero():
    assert episode_label([_Ep(0, 1), _Ep(0, 2)], True) == "Specials"


def test_episode_label_large_episode_number():
    assert episode_label([_Ep(1, 100)], None) == "S01E100"


# ---------------------------------------------------------------------------
# Tests: labels_for_downloads integration
# ---------------------------------------------------------------------------


def test_labels_for_downloads_episode_download(
    series_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """A grabbed episode download gets an episode_label."""
    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep_id])
    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    downloads = db_session.query(Download).all()
    labels = labels_for_downloads(db_session, [d.id for d in downloads])
    assert labels[downloads[0].id] == "S01E01"


def test_labels_for_downloads_season_pack(
    series_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """A grabbed season pack (3 episodes, season_pack=True) gets 'Season 1'."""
    ep_ids = [
        ep.id for ep in db_session.query(Episode.id)
        .filter(Episode.title_id == series_title.id).all()
    ]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01 Complete 1080p",
                        episode_ids=ep_ids, season_pack=True)
    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    downloads = db_session.query(Download).all()
    labels = labels_for_downloads(db_session, [d.id for d in downloads])
    assert labels[downloads[0].id] == "Season 1"


def test_labels_for_downloads_movie_absent(
    movie_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """A movie download has no episode_label."""
    rel = _seed_release(db_session, movie_title, "The Matrix 1999 1080p")
    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    downloads = db_session.query(Download).all()
    labels = labels_for_downloads(db_session, [d.id for d in downloads])
    # Movie downloads have no episode links, so no label
    assert movie_title.id not in labels


def test_labels_for_downloads_mixed(
    series_title, movie_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """Two downloads, one label for episode download, movie absent."""
    # Series episode download
    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]
    rel1 = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                         episode_ids=[ep_id])
    grab_release(
        db_session, rel1, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    # Movie download
    rel2 = _seed_release(db_session, movie_title, "The Matrix 1999 1080p")
    grab_release(
        db_session, rel2, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    downloads = db_session.query(Download).all()
    labels = labels_for_downloads(db_session, [d.id for d in downloads])
    assert len(labels) == 1
    assert series_title.id in labels
    assert labels[series_title.id] == "S01E01"


# ---------------------------------------------------------------------------
# Tests: API endpoints (use client+session from conftest)
# ---------------------------------------------------------------------------


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


def test_downloads_route_returns_episode_label(
    client, secret_box, user
):
    """GET /api/v1/downloads returns episode_label 'S01E01' for an episode download
    and null for a movie download."""
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        # Create indexer
        idx = Indexer(
            name="TestIndexer",
            base_url="https://indexer.example.com",
            api_key_encrypted=secret_box.encrypt(API_KEY),
            categories=[5000],
            priority=25,
            enabled=True,
        )
        db.add(idx)
        db.commit()

        # Create download client
        cc = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=secret_box.encrypt("qbpass"),
            category="all-togetharr",
            enabled=True,
        )
        db.add(cc)
        db.commit()

        # Series title
        series = Title(
            type=TitleType.SERIES,
            tmdb_id=1396,
            name="Breaking Bad",
            year=2008,
            series_type="standard",
            status=TitleStatus.SEARCHING,
        )
        db.add(series)
        db.flush()
        season = Season(season_number=1)
        for i, d in enumerate([
            datetime(2008, 1, 20), datetime(2008, 1, 27), datetime(2008, 2, 3),
        ], 1):
            ep = Episode(
                season_number=1,
                episode_number=i,
                air_date=d,
                monitored=True,
            )
            season.episodes.append(ep)
        series.seasons.append(season)
        db.commit()
        db.refresh(series)

        # Movie title
        movie = Title(
            type=TitleType.MOVIE,
            tmdb_id=123,
            name="The Matrix",
            year=1999,
            status=TitleStatus.SEARCHING,
        )
        db.add(movie)
        db.flush()
        db.commit()

        # Series episode download
        ep_id = db.query(Episode.id).filter(
            Episode.title_id == series.id
        ).first()[0]
        rel1 = _seed_release(db, series, "Breaking Bad S01E01 Pilot 1080p",
                             episode_ids=[ep_id])
        grab_release(
            db, rel1, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )

        # Movie download
        rel2 = _seed_release(db, movie, "The Matrix 1999 1080p")
        grab_release(
            db, rel2, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )

        db.commit()
        series_id = series.id
        movie_id = movie.id

    r = client.get("/api/v1/downloads")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 2

    episode_item = next(i for i in items if i["title_id"] == series_id)
    movie_item = next(i for i in items if i["title_id"] == movie_id)

    assert episode_item["episode_label"] == "S01E01"
    assert movie_item["episode_label"] is None


def test_title_downloads_route_returns_season_pack_label(
    client, secret_box, user
):
    """GET /api/v1/titles/{id}/downloads returns 'Season 1' for a season pack."""
    login_as(client, Role.ADMIN, "Admin")
    with client.app.state.session_factory() as db:
        # Create indexer
        idx = Indexer(
            name="TestIndexer",
            base_url="https://indexer.example.com",
            api_key_encrypted=secret_box.encrypt(API_KEY),
            categories=[5000],
            priority=25,
            enabled=True,
        )
        db.add(idx)
        db.commit()

        # Create download client
        cc = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=secret_box.encrypt("qbpass"),
            category="all-togetharr",
            enabled=True,
        )
        db.add(cc)
        db.commit()

        # Series title
        series = Title(
            type=TitleType.SERIES,
            tmdb_id=1396,
            name="Breaking Bad",
            year=2008,
            series_type="standard",
            status=TitleStatus.SEARCHING,
        )
        db.add(series)
        db.flush()
        season = Season(season_number=1)
        for i, d in enumerate([
            datetime(2008, 1, 20), datetime(2008, 1, 27), datetime(2008, 2, 3),
        ], 1):
            ep = Episode(
                season_number=1,
                episode_number=i,
                air_date=d,
                monitored=True,
            )
            season.episodes.append(ep)
        series.seasons.append(season)
        db.commit()
        db.refresh(series)

        # Season pack download
        ep_ids = [
            ep.id for ep in db.query(Episode.id)
            .filter(Episode.title_id == series.id).all()
        ]
        rel = _seed_release(db, series, "Breaking Bad S01 Complete 1080p",
                            episode_ids=ep_ids, season_pack=True)
        grab_release(
            db, rel, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )

        db.commit()
        series_id = series.id

    r = client.get(f"/api/v1/titles/{series_id}/downloads")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["episode_label"] == "Season 1"


# ---------------------------------------------------------------------------
# Tests: grabbed history payload
# ---------------------------------------------------------------------------


def test_grabbed_history_has_episode_label(
    series_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """The grabbed history event has episode_label for a series."""
    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep_id])

    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    event = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id, type="grabbed"
    ).first()
    assert event is not None
    assert event.payload["episode_ids"] == [ep_id]
    assert event.payload["episode_label"] == "S01E01"


def test_grabbed_history_has_season_pack_label(
    series_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """The grabbed history event has 'Season 1' for a season pack."""
    ep_ids = [
        ep.id for ep in db_session.query(Episode.id)
        .filter(Episode.title_id == series_title.id).all()
    ]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01 Complete 1080p",
                        episode_ids=ep_ids, season_pack=True)

    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    event = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id, type="grabbed"
    ).first()
    assert event is not None
    assert event.payload["episode_ids"] == sorted(ep_ids)
    assert event.payload["episode_label"] == "Season 1"


# ---------------------------------------------------------------------------
# Tests: _fail_download for series
# ---------------------------------------------------------------------------


def test_fail_download_series(
    series_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """_fail_download via monitor_downloads with ERROR state: series title status
    unchanged, no auto_search_title job, one blocklist entry, download_failed
    payload has episode_ids and episode_label."""
    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep_id])

    dl = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    # Build a fake client that reports ERROR
    status = DownloadStatus(
        hash="abc123",
        name=dl.release_name,
        state=DownloadState.ERROR,
        raw_state="error",
        progress=0.3,
        size_bytes=dl.size_bytes,
        downloaded_bytes=300_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Breaking.Bad.S01E01",
        category="all-togetharr",
    )

    client = make_fake_client_tag({dl.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
    )

    db_session.commit()

    # Download should be failed
    row = db_session.get(Download, dl.id)
    assert row.state == "failed"
    assert row.error_kind == "client_error"

    # Title status unchanged (still SEARCHING)
    title = db_session.get(Title, series_title.id)
    assert title.status == TitleStatus.SEARCHING

    # No auto_search_title job
    from all_togetharr.platform.jobs.models import Job
    search_jobs = db_session.query(Job).filter_by(
        name="auto_search_title", status="pending"
    ).all()
    assert len(search_jobs) == 0

    # One blocklist entry
    from all_togetharr.downloads.blocklist import BlocklistEntry
    blocklist = db_session.query(BlocklistEntry).filter_by(
        title_id=series_title.id,
    ).all()
    assert len(blocklist) == 1
    assert blocklist[0].reason == "client_error"

    # download_failed payload has episode_ids and episode_label
    event = db_session.query(HistoryEvent).filter_by(
        title_id=series_title.id, type="download_failed"
    ).first()
    assert event is not None
    assert event.payload["download_id"] == dl.id
    assert event.payload["reason"] == "client_error"
    assert event.payload["episode_ids"] == [ep_id]
    assert event.payload["episode_label"] == "S01E01"


def test_fail_download_series_multi_season(
    series_title_multi_season, db_session, indexer_encrypted, client_config, secret_box, user
):
    """_fail_download on a multi-season series: episode_ids and episode_label
    span two seasons."""
    eps = db_session.query(Episode).filter(
        Episode.title_id == series_title_multi_season.id
    ).order_by(Episode.season_number, Episode.episode_number).all()
    ep_ids = [ep.id for ep in eps]

    rel = _seed_release(
        db_session, series_title_multi_season,
        "Big Bang Theory S01-S02 Complete 1080p",
        episode_ids=ep_ids, season_pack=True
    )

    dl = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    status = DownloadStatus(
        hash="abc123",
        name=dl.release_name,
        state=DownloadState.ERROR,
        raw_state="error",
        progress=0.3,
        size_bytes=dl.size_bytes,
        downloaded_bytes=300_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Big.Bang.Theory.S01-S02",
        category="all-togetharr",
    )

    client = make_fake_client_tag({dl.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
    )

    db_session.commit()

    # Title status unchanged
    title = db_session.get(Title, series_title_multi_season.id)
    assert title.status == TitleStatus.SEARCHING

    # download_failed payload
    event = db_session.query(HistoryEvent).filter_by(
        title_id=series_title_multi_season.id, type="download_failed"
    ).first()
    assert event is not None
    assert event.payload["episode_ids"] == sorted(ep_ids)
    assert event.payload["episode_label"] == "Season 1"


def test_fail_download_movie_unchanged(
    movie_title, db_session, indexer_encrypted, client_config, secret_box, user
):
    """Movie download failure still resets title to APPROVED and enqueues
    auto_search_title."""
    rel = _seed_release(db_session, movie_title, "The Matrix 1999 1080p")
    dl = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    # Movie downloads set title status to DOWNLOADING
    title = db_session.get(Title, movie_title.id)
    assert title.status == TitleStatus.DOWNLOADING

    status = DownloadStatus(
        hash="abc123",
        name=dl.release_name,
        state=DownloadState.ERROR,
        raw_state="error",
        progress=0.3,
        size_bytes=dl.size_bytes,
        downloaded_bytes=300_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/The.Matrix.1999",
        category="movies",
    )

    client = make_fake_client_tag({dl.client_tag: status})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
    )

    db_session.commit()

    # Movie title should be reset to APPROVED
    title = db_session.get(Title, movie_title.id)
    assert title.status == TitleStatus.APPROVED

    # auto_search_title job should be enqueued
    from all_togetharr.platform.jobs.models import Job
    search_jobs = db_session.query(Job).filter_by(
        name="auto_search_title", status="pending"
    ).all()
    assert len(search_jobs) == 1
    assert search_jobs[0].payload == {"title_id": movie_title.id}

    # download_failed payload should NOT have episode_ids
    event = db_session.query(HistoryEvent).filter_by(
        title_id=movie_title.id, type="download_failed"
    ).first()
    assert event is not None
    assert "episode_ids" not in event.payload
