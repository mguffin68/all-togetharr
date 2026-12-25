"""Task E12: engine stall unit test — stall handling through EmbeddedEngineClient."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads import service as service_mod
from all_togetharr.downloads.blocklist import BlocklistEntry
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import (
    STALL_TIMEOUT,
    monitor_downloads,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


@pytest.fixture()
def indexer(db_session, secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt(API_KEY),
        categories=[2000],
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
        kind="embedded",
        base_url="http://engine:8081",
        username="",
        password_encrypted=secret_box.encrypt("e2e-engine-token"),
        category="movies",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


@pytest.fixture()
def title_session(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.DOWNLOADING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def active_download(db_session, title_session, indexer, client_config):
    """A download in 'stalled' state, committed and refreshed."""
    d = Download(
        title_id=title_session.id,
        client_kind="embedded",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Stall.Movie.2024.1080p",
        release_guid="http://example.com/release",
        indexer_id=indexer.id,
        indexer_name="TestIndexer",
        quality="Web-DL-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="stalled",
        progress=0.4,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=5),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


# ---------------------------------------------------------------------------
# Mock transport helpers
# ---------------------------------------------------------------------------


TORRENTS_PATH = "/engine/v1/torrents"
ENGINE_TOKEN = "e2e-engine-token"


def make_torrent_json(
    state: str,
    *,
    progress: float = 0.4,
    downloaded: int = 800_000_000,
    speed_bps: int | None = None,
    eta_seconds: int | None = None,
    hash_val: str = "abc123",
    ratio: float = 0.0,
    seeding_seconds: int = 0,
) -> dict:
    """Return one engine /engine/v1/torrents payload, in the engine's shape."""
    return {
        "items": [{
            "hash": hash_val,
            "name": "Stall.Movie.2024.1080p",
            "state": state,
            # The engine puts the raw libtorrent status enum value here.
            "raw_state": "4",
            "progress": progress,
            "size_bytes": 2_000_000_000,
            "downloaded_bytes": downloaded,
            "eta_seconds": eta_seconds,
            "speed_bps": speed_bps,
            "save_path": "/downloads",
            "content_path": "/downloads/Stall.Movie.2024.1080p",
            "category": "movies",
            "ratio": ratio,
            "seeding_seconds": seeding_seconds,
            "queue_position": None,
        }]
    }


def make_engine_transport(
    torrent_data: dict,
    expected_tag: str,
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """MockTransport for the engine torrent list that checks every request.

    The handler asserts the exact path, the ``tag`` query parameter and the
    bearer token, so a client that stopped filtering by tag fails here instead
    of silently reading whichever torrent the engine listed first.
    """
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == TORRENTS_PATH
        assert request.url.params.get("tag") == expected_tag
        assert request.headers.get("authorization") == f"Bearer {ENGINE_TOKEN}"
        seen.append(request)
        return httpx.Response(200, json=torrent_data)

    return httpx.MockTransport(handler), seen


def use_engine(
    monkeypatch: pytest.MonkeyPatch,
    transport_for: Callable[[], httpx.MockTransport],
) -> None:
    """Point build_client's embedded branch at a MockTransport engine client.

    service.build_client still runs for real: it loads the embedded config,
    decrypts the token and calls the class replaced here. ``transport_for`` is
    called once per client build, so a test can answer each poll differently.
    """

    def factory(base_url: str, username: str, password: str) -> EmbeddedEngineClient:
        return EmbeddedEngineClient(
            base_url=base_url,
            username=username,
            password=password,
            transport=transport_for(),
        )

    monkeypatch.setattr(service_mod, "EmbeddedEngineClient", factory)


def no_qbittorrent(base_url: str, username: str, password: str):
    """client_factory that proves the embedded branch was taken instead."""
    raise AssertionError("embedded client must not use the qBittorrent factory")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_stalled_under_timeout(db_session, active_download, client_config,
                               monkeypatch, secret_box):
    """Stalled under the timeout stays stalled; stalled_since is set."""
    now = datetime.now(UTC)
    transport, seen = make_engine_transport(
        make_torrent_json("stalled"), active_download.client_tag,
    )
    use_engine(monkeypatch, lambda: transport)

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now,
    )
    db_session.commit()

    assert len(seen) == 1
    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None
    assert row.client_hash == "abc123"

    # Poll again past 3 hours, but stall_timeout is 6 hours.
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now + timedelta(hours=3),
    )
    db_session.commit()

    assert len(seen) == 2
    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None
    assert row.error_kind is None
    assert db_session.query(BlocklistEntry).count() == 0


def test_stalled_over_timeout_fails(db_session, active_download, client_config,
                                    monkeypatch, secret_box):
    """Stalled past stall_timeout -> failed with error_kind 'stalled'."""
    now = datetime.now(UTC)
    transport, seen = make_engine_transport(
        make_torrent_json("stalled"), active_download.client_tag,
    )
    use_engine(monkeypatch, lambda: transport)

    # First poll: set stalled_since
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now,
    )
    db_session.commit()

    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None

    # Second poll: past stall_timeout, the download must be failed.
    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now + STALL_TIMEOUT + timedelta(seconds=1),
    )
    db_session.commit()

    assert len(seen) == 2
    row = db_session.get(Download, active_download.id)
    assert row.state == "failed"
    assert row.error_kind == "stalled"

    # Blocklist entry should exist
    blocklist = db_session.query(BlocklistEntry).filter_by(
        title_id=active_download.title_id,
    ).all()
    assert len(blocklist) == 1
    assert blocklist[0].reason == "stalled"

    # Re-search job should be enqueued
    search_job = db_session.query(Job).filter_by(
        name="auto_search_title",
        status="pending",
    ).first()
    assert search_job is not None
    assert search_job.payload == {"title_id": active_download.title_id}

    # History event
    event = db_session.query(HistoryEvent).filter_by(
        title_id=active_download.title_id, type="download_failed",
    ).first()
    assert event is not None
    assert event.payload["download_id"] == active_download.id
    assert event.payload["reason"] == "stalled"

    # Title should be back to APPROVED
    title = db_session.get(Title, active_download.title_id)
    assert title.status == TitleStatus.APPROVED


def test_moving_clears_stalled_since(db_session, active_download, client_config,
                                     monkeypatch, secret_box):
    """When a stalled download starts downloading again, stalled_since clears."""
    now = datetime.now(UTC)
    stalled_transport, stalled_seen = make_engine_transport(
        make_torrent_json("stalled"), active_download.client_tag,
    )
    downloading_transport, downloading_seen = make_engine_transport(
        make_torrent_json(
            "downloading",
            progress=0.41,
            downloaded=820_000_000,
            speed_bps=1_000_000,
            eta_seconds=100,
        ),
        active_download.client_tag,
    )
    transports = iter([stalled_transport, downloading_transport])
    use_engine(monkeypatch, lambda: next(transports))

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now,
    )
    db_session.commit()

    assert len(stalled_seen) == 1
    row = db_session.get(Download, active_download.id)
    assert row.state == "stalled"
    assert row.stalled_since is not None

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=no_qbittorrent,
        now=now + timedelta(minutes=1),
    )
    db_session.commit()

    assert len(downloading_seen) == 1
    row = db_session.get(Download, active_download.id)
    assert row.state == "downloading"
    assert row.stalled_since is None
    assert row.error_kind is None
    assert db_session.query(BlocklistEntry).count() == 0
