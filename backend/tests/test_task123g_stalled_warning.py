"""Task 123g: a download that enters the stalled state warns once per stall
episode.

The monitor's STALLED branch notifies "download_warning" only on the first
poll that sets ``stalled_since``; later polls within the stall timeout queue
nothing, and a poll past the timeout fails the download (download_failed)
without a new warning.

Fixtures and helpers follow tests/test_task123d_notify_fields.py.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Episode, Season, Title, TitleStatus, TitleType
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import STALL_TIMEOUT, monitor_downloads
from all_togetharr.indexers.models import Indexer
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox

# ── Fixtures and helpers (from tests/test_task123d_notify_fields.py) ──────


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db_session(db_engine):
    SessionLocal = sessionmaker(bind=db_engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture
def indexer(db_session, secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt("indexer-key-abcde-12345"),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


@pytest.fixture
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


def _add_channel(session, events=None, enabled=True, **kwargs):
    ch = NotificationChannel(
        name="TestChannel",
        type="webhook",
        enabled=enabled,
        events=events or [],
        settings={"url": "https://example.com/hook"},
        **kwargs,
    )
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _add_title(session, **kwargs):
    defaults = dict(
        type=TitleType.MOVIE,
        tmdb_id=1234,
        name="Test Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
        monitored=True,
    )
    defaults.update(kwargs)
    t = Title(**defaults)
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _add_download(session, title, **kwargs):
    defaults = dict(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Stall.Movie.2024.1080p",
        release_guid="http://example.com/release",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="downloading",
        progress=0.4,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    defaults.update(kwargs)
    d = Download(**defaults)
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


def _status(state: DownloadState) -> DownloadStatus:
    return DownloadStatus(
        hash="abc123",
        name="Stall.Movie.2024.1080p",
        state=state,
        raw_state=state.value,
        progress=0.4,
        size_bytes=2_000_000_000,
        downloaded_bytes=800_000_000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Stall.Movie.2024.1080p",
        category="movies",
    )


def _fake_client(status_map):
    class FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag):
            return status_map.get(tag)

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    return FakeClient()


def _get_pending_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


def _get_pending_warning_jobs(session):
    return [
        j for j in _get_pending_jobs(session)
        if j.payload.get("event") == "download_warning"
    ]


def _drain_jobs(session):
    """Delete all queued jobs (simulates delivery between polls)."""
    session.query(Job).delete()
    session.commit()


# ── 1. First entry into the stalled state warns once ──────────────────────


def test_first_stalled_entry_queues_warning(db_session, client_config, indexer,
                                            secret_box):
    _add_channel(db_session, events=["download_warning"])
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    client = _fake_client({download.client_tag: _status(DownloadState.STALLED)})
    now = datetime.now(UTC)

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()

    row = db_session.get(Download, download.id)
    assert row.state == "stalled"
    assert row.stalled_since == now

    jobs = _get_pending_warning_jobs(db_session)
    assert len(jobs) == 1
    payload = jobs[0].payload
    assert payload["event"] == "download_warning"
    assert payload["title"] == "Download warning: Test Movie (2024)"
    assert payload["body"] == "Title: Test Movie (2024)\nstalled"
    assert payload["title_id"] == title.id
    # The warning carries no episode label.
    assert "Episode:" not in payload["body"]
    assert "fields" not in payload


# ── 2. Later polls within the timeout queue nothing ───────────────────────


def test_second_poll_within_timeout_queues_nothing(db_session, client_config,
                                                    indexer, secret_box):
    _add_channel(db_session, events=["download_warning"])
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    stalled = _status(DownloadState.STALLED)
    client = _fake_client({download.client_tag: stalled})

    now = datetime.now(UTC)
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()
    # The first poll queued the one warning; deliver it.
    assert len(_get_pending_warning_jobs(db_session)) == 1
    _drain_jobs(db_session)

    # A later poll while still within the stall timeout must not warn again.
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + timedelta(hours=3),
    )
    db_session.commit()

    row = db_session.get(Download, download.id)
    assert row.state == "stalled"
    assert row.stalled_since == now  # never reset while stalled
    assert _get_pending_warning_jobs(db_session) == []


# ── 3. Past the timeout the download fails, without a new warning ─────────


def test_stalled_past_timeout_fails_without_new_warning(db_session, client_config,
                                                         indexer, secret_box):
    _add_channel(db_session, events=["download_warning", "download_failed"])
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    client = _fake_client({download.client_tag: _status(DownloadState.STALLED)})

    now = datetime.now(UTC)
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()
    _drain_jobs(db_session)

    # A poll past the timeout fails the download instead of warning again.
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + STALL_TIMEOUT + timedelta(seconds=1),
    )
    db_session.commit()

    row = db_session.get(Download, download.id)
    assert row.state == "failed"
    assert row.error_kind == "stalled"

    # The failure queues a download_failed notification, never a second
    # download_warning.
    events = [j.payload.get("event") for j in _get_pending_jobs(db_session)]
    assert "download_warning" not in events
    assert "download_failed" in events


# ── 4. A resumed-then-stalled-again download warns once per episode ───────


def test_resumed_then_stalled_again_warns_once_per_episode(db_session, client_config,
                                                            indexer, secret_box):
    _add_channel(db_session, events=["download_warning"])
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    stalled = _status(DownloadState.STALLED)
    downloading = _status(DownloadState.DOWNLOADING)

    now = datetime.now(UTC)

    # Episode 1: the download stalls.
    client = _fake_client({download.client_tag: stalled})
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now,
    )
    db_session.commit()
    assert len(_get_pending_warning_jobs(db_session)) == 1
    _drain_jobs(db_session)

    # The download resumes: stalled_since is cleared.
    client = _fake_client({download.client_tag: downloading})
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + timedelta(minutes=1),
    )
    db_session.commit()
    row = db_session.get(Download, download.id)
    assert row.state == "downloading"
    assert row.stalled_since is None

    # Episode 2: it stalls again, so a fresh warning is queued.
    client = _fake_client({download.client_tag: stalled})
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=now + timedelta(minutes=2),
    )
    db_session.commit()

    assert len(_get_pending_warning_jobs(db_session)) == 1


# ── 5. Channel toggles ─────────────────────────────────────────────────────


def test_channel_not_subscribed_to_warning_gets_nothing(db_session, client_config,
                                                         indexer, secret_box):
    _add_channel(db_session, events=["download_failed"])  # not download_warning
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    client = _fake_client({download.client_tag: _status(DownloadState.STALLED)})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    # The channel is not subscribed to "download_warning", so nothing is queued.
    assert _get_pending_jobs(db_session) == []


def test_disabled_channel_gets_nothing(db_session, client_config, indexer,
                                       secret_box):
    _add_channel(db_session, events=["download_warning"], enabled=False)
    title = _add_title(db_session)
    download = _add_download(db_session, title)

    client = _fake_client({download.client_tag: _status(DownloadState.STALLED)})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    assert _get_pending_jobs(db_session) == []


# ── 6. Two concurrent stalled downloads of one series each warn ────────────


def test_two_stalled_series_downloads_each_warn_once(db_session, client_config,
                                                     indexer, secret_box):
    """Two different downloads of the same series both stall: each warns once.

    Exact-duplicate suppression compares the whole payload, so the episode
    label in the body keeps the two warnings distinct. Without the label both
    payloads would be identical and the second warning would be silently
    dropped while the first job is still pending.
    """
    _add_channel(db_session, events=["download_warning"])
    title = _add_title(db_session, type=TitleType.SERIES, name="Test Series",
                       year=2024)
    season = Season(title_id=title.id, season_number=1)
    db_session.add(season)
    db_session.flush()
    ep1 = Episode(title_id=title.id, season_number=1, episode_number=1)
    ep2 = Episode(title_id=title.id, season_number=1, episode_number=2)
    db_session.add_all([ep1, ep2])
    db_session.commit()

    dl1 = _add_download(db_session, title,
                        release_name="Test.Series.S01E01.1080p")
    dl2 = _add_download(db_session, title,
                        release_name="Test.Series.S01E02.1080p")
    db_session.add_all(
        [
            DownloadEpisode(download_id=dl1.id, episode_id=ep1.id),
            DownloadEpisode(download_id=dl2.id, episode_id=ep2.id),
        ]
    )
    db_session.commit()

    stalled = _status(DownloadState.STALLED)
    client = _fake_client({dl1.client_tag: stalled, dl2.client_tag: stalled})

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    jobs = _get_pending_warning_jobs(db_session)
    assert len(jobs) == 2
    bodies = sorted(j.payload["body"] for j in jobs)
    assert bodies == [
        "Title: Test Series (2024)\nEpisode: S01E01\nstalled",
        "Title: Test Series (2024)\nEpisode: S01E02\nstalled",
    ]
    for j in jobs:
        assert j.payload["event"] == "download_warning"
        assert j.payload["title_id"] == title.id