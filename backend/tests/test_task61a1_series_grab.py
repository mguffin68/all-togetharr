"""Task 61a1: series grab — episode linking, season_pack, conflict checks."""

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Episode, Season, Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import alembic_config
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"


# ---------------------------------------------------------------------------
# Fixtures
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _get_episode_number(db, ep_id):
    ep = db.get(Episode, ep_id)
    return ep.episode_number, ep.season_number


# ---------------------------------------------------------------------------
# Tests: episode grab
# ---------------------------------------------------------------------------


def test_episode_grab_links_one_episode(series_title, db_session, indexer_encrypted,
                                        client_config, secret_box, user):
    """Episode grab links 1 episode, season_pack False, title status unchanged."""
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

    dl = db_session.query(Download).filter_by(title_id=series_title.id).first()
    assert dl is not None
    assert dl.season_pack is False
    assert dl.state == "queued"

    from all_togetharr.downloads.models import DownloadEpisode
    deps = db_session.query(DownloadEpisode).filter_by(download_id=dl.id).all()
    assert len(deps) == 1
    assert deps[0].episode_id == ep_id

    # Title status unchanged
    title = db_session.get(Title, series_title.id)
    assert title.status == TitleStatus.SEARCHING


def test_season_pack_grab_links_all_episodes(series_title, db_session, indexer_encrypted,
                                             client_config, secret_box, user):
    """Season pack grab links 3 episodes with season_pack True."""
    ep_ids = [
        row[0] for row in
        db_session.query(Episode.id).filter(
            Episode.title_id == series_title.id
        ).all()
    ]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01 Complete 1080p",
                        episode_ids=ep_ids, season_pack=True)

    grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )

    dl = db_session.query(Download).filter_by(title_id=series_title.id).first()
    assert dl is not None
    assert dl.season_pack is True

    from all_togetharr.downloads.models import DownloadEpisode
    deps = db_session.query(DownloadEpisode).filter_by(download_id=dl.id).all()
    assert len(deps) == 3
    linked_ids = {d.episode_id for d in deps}
    assert linked_ids == set(ep_ids)


# ---------------------------------------------------------------------------
# Tests: active episode conflict
# ---------------------------------------------------------------------------


def test_grab_other_episode_succeeds_with_active_episode(series_title, db_session,
                                                         indexer_encrypted, client_config,
                                                         secret_box, user):
    """Grab S01E02 while an active S01E01 download exists -> succeeds."""
    ep_rows = (
        db_session.query(Episode)
        .filter(Episode.title_id == series_title.id)
        .order_by(Episode.episode_number)
        .all()
    )
    e01_id = ep_rows[0].id
    e02_id = ep_rows[1].id

    # Create an active download for E01
    dl1 = Download(
        title_id=series_title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Breaking Bad S01E01 Pilot",
        release_guid="guid-e01",
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=1_000_000_000,
        score=50,
        accepted=True,
        rejections=[],
        state="downloading",
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    from all_togetharr.downloads.models import DownloadEpisode
    db_session.add(dl1)
    db_session.flush()
    db_session.add(DownloadEpisode(download_id=dl1.id, episode_id=e01_id))
    db_session.commit()

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E02 1080p",
                        episode_ids=[e02_id])

    result = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )
    assert result is not None
    assert result.season_pack is False


def test_grab_same_episode_conflicts_with_active(series_title, db_session,
                                                 indexer_encrypted, client_config,
                                                 secret_box, user):
    """Grab S01E01 again while active -> GrabConflict naming S01E01."""
    ep_rows = (
        db_session.query(Episode)
        .filter(Episode.title_id == series_title.id)
        .order_by(Episode.episode_number)
        .all()
    )
    e01_id = ep_rows[0].id

    dl1 = Download(
        title_id=series_title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Breaking Bad S01E01 Pilot",
        release_guid="guid-e01",
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=1_000_000_000,
        score=50,
        accepted=True,
        rejections=[],
        state="downloading",
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    from all_togetharr.downloads.models import DownloadEpisode
    db_session.add(dl1)
    db_session.flush()
    db_session.add(DownloadEpisode(download_id=dl1.id, episode_id=e01_id))
    db_session.commit()

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[e01_id])

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "S01E01 already has an active download" in str(exc_info.value)


def test_season_pack_conflict_names_first_active_episode(series_title, db_session,
                                                         indexer_encrypted, client_config,
                                                         secret_box, user):
    """A season pack while E01 is active -> conflict naming S01E01."""
    ep_rows = (
        db_session.query(Episode)
        .filter(Episode.title_id == series_title.id)
        .order_by(Episode.episode_number)
        .all()
    )
    e01_id = ep_rows[0].id
    e02_id = ep_rows[1].id
    e03_id = ep_rows[2].id

    dl1 = Download(
        title_id=series_title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Breaking Bad S01E01 Pilot",
        release_guid="guid-e01",
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=1_000_000_000,
        score=50,
        accepted=True,
        rejections=[],
        state="downloading",
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    from all_togetharr.downloads.models import DownloadEpisode
    db_session.add(dl1)
    db_session.flush()
    db_session.add(DownloadEpisode(download_id=dl1.id, episode_id=e01_id))
    db_session.commit()

    rel = _seed_release(db_session, series_title, "Breaking Bad S01 Complete 1080p",
                        episode_ids=[e01_id, e02_id, e03_id], season_pack=True)

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "S01E01 already has an active download" in str(exc_info.value)


def test_failed_download_does_not_block(series_title, db_session, indexer_encrypted,
                                        client_config, secret_box, user):
    """A failed/completed E01 download does not block."""
    ep_rows = (
        db_session.query(Episode)
        .filter(Episode.title_id == series_title.id)
        .order_by(Episode.episode_number)
        .all()
    )
    e01_id = ep_rows[0].id

    dl1 = Download(
        title_id=series_title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Breaking Bad S01E01 Pilot",
        release_guid="guid-e01",
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=1_000_000_000,
        score=50,
        accepted=True,
        rejections=[],
        state="failed",
        grabbed_at=datetime.now(UTC) - timedelta(minutes=30),
    )
    from all_togetharr.downloads.models import DownloadEpisode
    db_session.add(dl1)
    db_session.flush()
    db_session.add(DownloadEpisode(download_id=dl1.id, episode_id=e01_id))
    db_session.commit()

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[e01_id])

    result = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )
    assert result is not None


# ---------------------------------------------------------------------------
# Tests: status guards
# ---------------------------------------------------------------------------


def test_series_available_can_grab(series_title, db_session, indexer_encrypted,
                                   client_config, secret_box, user):
    """Series title with status AVAILABLE can still grab."""
    series_title.status = TitleStatus.AVAILABLE
    db_session.commit()

    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep_id])

    result = grab_release(
        db_session, rel, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
    )
    assert result is not None


def test_series_requested_cannot_grab(series_title, db_session, indexer_encrypted,
                                      client_config, secret_box, user):
    """Series title with status REQUESTED cannot grab."""
    series_title.status = TitleStatus.REQUESTED
    db_session.commit()

    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep_id])

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "Title is requested; cannot grab at this time" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Tests: episode_ids validation
# ---------------------------------------------------------------------------


def test_release_no_episode_ids_conflict(series_title, db_session, indexer_encrypted,
                                         client_config, secret_box, user):
    """Override grab of a release with episode_ids None -> 'Release covers no episodes'."""
    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=None)

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user, override=True,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "Release covers no episodes" in str(exc_info.value)


def test_release_no_episode_ids_conflict_empty(series_title, db_session, indexer_encrypted,
                                               client_config, secret_box, user):
    """Override grab of a release with episode_ids [] -> 'Release covers no episodes'."""
    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[])

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user, override=True,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "Release covers no episodes" in str(exc_info.value)


def test_release_out_of_date_episodes(series_title, db_session, indexer_encrypted,
                                      client_config, secret_box, user):
    """Override grab of a release with an id of another title's episode -> 'out of date'."""
    other = Title(
        type=TitleType.SERIES,
        tmdb_id=9999,
        name="Other Show",
        year=2020,
        series_type="standard",
        status=TitleStatus.SEARCHING,
    )
    db_session.add(other)
    db_session.flush()
    season = Season(season_number=1)
    ep = Episode(season_number=1, episode_number=1, monitored=True)
    season.episodes.append(ep)
    other.seasons.append(season)
    db_session.commit()
    db_session.refresh(other)

    rel = _seed_release(db_session, series_title, "Breaking Bad S01E01 Pilot 1080p",
                        episode_ids=[ep.id])

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, rel, user=user, override=True,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(),
        )
    assert "Release episodes are out of date, search again" in str(exc_info.value)


# ---------------------------------------------------------------------------
# Tests: grabbed history event
# ---------------------------------------------------------------------------


def test_grabbed_history_has_episode_ids(series_title, db_session, indexer_encrypted,
                                         client_config, secret_box, user):
    """The grabbed history event has episode_ids for a series."""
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


# ---------------------------------------------------------------------------
# Tests: monitor
# ---------------------------------------------------------------------------


def test_monitor_completes_series_download_enqueues_import(series_title, db_session,
                                                          indexer_encrypted, client_config,
                                                          secret_box, user):
    """A completed series download enqueues import_download and leaves title status unchanged."""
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

    # Build a fake client that reports the download as completed
    status = DownloadStatus(
        hash="abc123",
        name=dl.release_name,
        state=DownloadState.COMPLETED,
        raw_state="completed",
        progress=1.0,
        size_bytes=dl.size_bytes,
        downloaded_bytes=dl.size_bytes,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Breaking.Bad.S01E01",
        category="all-togetharr",
    )

    class CompletedClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return status
        def add(self, request):
            pass
        def remove(self, hash, *, delete_files=False):
            pass
        def version(self):
            return "4.6.0"
        def ensure_category(self, name):
            pass

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: CompletedClient(),
    )

    # Download should be completed
    db_session.refresh(dl)
    assert dl.state == "completed"
    assert dl.progress == 1.0

    # Exactly one pending Job named "import_download"
    from all_togetharr.platform.jobs.models import Job
    jobs = db_session.query(Job).filter_by(
        name="import_download", status="pending"
    ).all()
    assert len(jobs) == 1
    assert jobs[0].payload == {"download_id": dl.id}

    # Title status unchanged (still SEARCHING)
    title = db_session.get(Title, series_title.id)
    assert title.status == TitleStatus.SEARCHING


# ---------------------------------------------------------------------------
# Tests: import_download for series
# ---------------------------------------------------------------------------


def test_import_download_series_imports_episode(series_title, db_session, indexer_encrypted,
                                                 client_config, secret_box, user, tmp_path):
    """import_download on a completed S01E01 series download imports the episode."""
    # Set up root folder
    from all_togetharr.catalog.models import RootFolder
    from all_togetharr.downloads.client import DownloadStatus
    root = RootFolder(path=str(tmp_path / "series"))
    db_session.add(root)
    db_session.commit()
    series_title.root_folder_id = root.id
    db_session.commit()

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

    # Mark download as completed
    dl.state = "completed"
    db_session.commit()

    # Create content directory with the episode file
    content_dir = tmp_path / "downloads" / "Breaking.Bad.S01E01.1080p"
    content_dir.mkdir(parents=True)
    video_file = content_dir / "Breaking.Bad.S01E01.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    # Set up fake client that returns the content
    class FakeClientWithGet:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def get_by_tag(self, tag):
            return DownloadStatus(
                hash="abc123", name="Breaking.Bad.S01E01.1080p",
                state="completed", raw_state="completed", progress=1.0,
                size_bytes=1_000_000_000, downloaded_bytes=1_000_000_000,
                eta_seconds=0, save_path=str(tmp_path / "downloads"),
                content_path=str(content_dir), category="all-togetharr",
            )
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    from all_togetharr.importer.service import import_download
    import_download(
        db_session, dl.id,
        secret_box=secret_box,
        recycle_dir=tmp_path / "recycle",
        client_factory=lambda u, k, p: FakeClientWithGet(),
    )

    # Refresh download
    db_session.refresh(dl)
    assert dl.imported_at is not None
    assert dl.error_kind is None

    # Episode should have a file
    ep = db_session.get(Episode, ep_id)
    assert ep.file is not None
    assert "Season 01" in ep.file.path
    assert ep.file.path.endswith(".mkv")

    # MediaFile exists on disk
    assert Path(ep.file.path).exists()

    # History: grabbed + imported
    events = db_session.query(HistoryEvent).filter_by(title_id=series_title.id).all()
    assert len(events) == 2


# ---------------------------------------------------------------------------
# Tests: cascade delete
# ---------------------------------------------------------------------------


def test_delete_download_cascades_download_episodes(series_title, db_session,
                                                    indexer_encrypted, client_config,
                                                    secret_box, user):
    """Deleting a Download deletes its download_episodes rows (FKs are on)."""
    from all_togetharr.downloads.models import DownloadEpisode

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

    # Verify DownloadEpisode exists
    deps = db_session.query(DownloadEpisode).filter_by(download_id=dl.id).all()
    assert len(deps) == 1

    # Delete the download
    db_session.delete(dl)
    db_session.commit()

    # Verify cascade
    deps_after = db_session.query(DownloadEpisode).filter_by(download_id=dl.id).all()
    assert len(deps_after) == 0


# ---------------------------------------------------------------------------
# Tests: migration
# ---------------------------------------------------------------------------


def test_migration_0033_upgrade_downgrade(tmp_path, monkeypatch):
    """Migration 0033 upgrade/downgrade."""
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0032_release_episodes")

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = inspect(engine)
    assert "download_episodes" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "season_pack" in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0032_release_episodes")

    insp = inspect(engine)
    assert "download_episodes" not in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "season_pack" not in cols

    # Re-upgrade to head to leave DB clean
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    engine.dispose()
