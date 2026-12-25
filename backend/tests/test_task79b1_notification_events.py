"""Tests for notification events — notify() and integration at call sites."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import QualityDefinition, QualityProfile, Release
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.grab import grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.importer.library import adopt
from all_togetharr.importer.probe import MediaInfo
from all_togetharr.importer.service import _handle_failure, import_episode_file, import_file
from all_togetharr.indexers.models import Indexer
from all_togetharr.main import create_app
from all_togetharr.metadata.tmdb import (
    EpisodeDetails,
    SeasonDetails,
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.notifications.events import notify
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.requests.models import MediaRequest, RequestStatus

# ── Fixtures ──────────────────────────────────────────────────────────────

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
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


@pytest.fixture
def settings(tmp_path):
    from all_togetharr.platform.settings import Settings
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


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


def _add_user(session, name="testuser"):
    return create_user(session, name=name, password="password123", role=Role.REQUESTER)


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


def _add_series(session, **kwargs):
    defaults = dict(
        type=TitleType.SERIES,
        tmdb_id=5678,
        name="Test Series",
        year=2023,
        status=TitleStatus.SEARCHING,
        monitored=True,
    )
    defaults.update(kwargs)
    t = Title(**defaults)
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _add_indexer(session, name="TestIndexer"):
    idx = Indexer(
        name=name,
        base_url="https://indexer.example.com",
        api_key_encrypted=Fernet.generate_key().decode(),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)
    return idx


def _add_release(session, title, indexer, **kwargs):
    defaults = dict(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name=indexer.name,
        guid="http://example.com/r",
        name="Movie.Name.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=5,
        quality="Web-DL-1080p",
        accepted=True,
        rejections=[],
        download_url_encrypted=None,
        magnet_url="magnet:?fake",
        flags=[],
    )
    defaults.update(kwargs)
    r = Release(**defaults)
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def _get_pending_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


# ── Fixtures for API-based tests ──────────────────────────────────────────

PASSWORD = "correct horse battery"
FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
FIXTURES_PATH = FIXTURES
ROUTES = {
    "/3/movie/603": "movie_603.json",
    "/3/tv/1396": "tv_1396.json",
    "/3/tv/1396/season/0": "tv_1396_season_0.json",
    "/3/tv/1396/season/1": "tv_1396_season_1.json",
}


def fixture(name):
    return json.loads((FIXTURES_PATH / name).read_text())


class FakeTmdb:
    def __init__(self, details=None):
        self.requests = []
        self._custom_details = details or {}

    def __call__(self, request):
        self.requests.append(request)
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))

    def details(self, tmdb_id, title_type):
        self.requests.append(("details", tmdb_id, title_type))
        if tmdb_id in self._custom_details:
            return self._custom_details[tmdb_id]
        if tmdb_id == 603:
            m = fixture("movie_603.json")
            return TitleDetails(
                tmdb_id=603,
                type=TitleType.MOVIE,
                name=m.get("title", "Heat"),
                year=m.get("year"),
                overview=m.get("overview", ""),
                poster_path=m.get("poster_path"),
                imdb_id=m.get("imdb_id"),
                tvdb_id=m.get("tvdb_id"),
                runtime_minutes=m.get("runtime"),
                seasons=[],
                release_dates=None,
            )
        if tmdb_id == 1396:
            t = fixture("tv_1396.json")
            seasons = []
            for s in t.get("seasons", []):
                sn = s.get("season_number", 0)
                ep_count = s.get("episode_count", 0)
                episodes = [
                    EpisodeDetails(
                        season_number=sn,
                        episode_number=i + 1,
                        name=f"Episode {i + 1}",
                        air_date=date(2008, 1, 1),
                    )
                    for i in range(ep_count)
                ]
                seasons.append(SeasonDetails(
                    season_number=sn,
                    episodes=episodes,
                ))
            seasons.append(SeasonDetails(
                season_number=2,
                episodes=[
                    EpisodeDetails(
                        season_number=2,
                        episode_number=i + 1,
                        name=f"Episode {i + 1}",
                        air_date=date(2009, 1, 1),
                    )
                    for i in range(13)
                ],
            ))
            return TitleDetails(
                tmdb_id=1396,
                type=TitleType.SERIES,
                name=t.get("name", "Lost"),
                year=t.get("first_air_date", "")[:4] if t.get("first_air_date") else None,
                overview=t.get("overview", ""),
                poster_path=t.get("poster_path"),
                imdb_id=t.get("imdb_id"),
                tvdb_id=t.get("tvdb_id"),
                runtime_minutes=t.get("runtime"),
                seasons=seasons,
                release_dates=None,
            )
        raise TmdbError(TmdbErrorKind.NOT_FOUND)

@pytest.fixture
def client(tmp_path):
    from all_togetharr.catalog.routes import get_tmdb_client
    from all_togetharr.platform.settings import Settings
    settings = Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")
    app = create_app(settings)

    fake = FakeTmdb()
    app.dependency_overrides[get_tmdb_client] = lambda: fake

    from fastapi.testclient import TestClient
    with TestClient(app) as tc:
        yield tc


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        existing = db_session.scalar(
            select(User.id).where(User.name_key == name.casefold())
        )
        if existing is None:
            create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200


def _make_profile(session, name="HD", quality_names=None):
    if quality_names is None:
        quality_names = ["Bluray-1080p", "WEBDL-1080p"]
    for qn in quality_names:
        if not session.query(QualityDefinition).filter_by(name=qn).first():
            qd = QualityDefinition(name=qn, rank=1, min_mb_per_min=0.3, max_mb_per_min=6.0)
            session.add(qd)
    if not session.query(QualityProfile).filter_by(name=name).first():
        profile = QualityProfile(name=name, qualities=quality_names, cutoff="Bluray-1080p")
        session.add(profile)
    session.flush()
    return session.query(QualityProfile).filter_by(name=name).first()


def _make_root(session, tmp_path, name="data"):
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    rf = RootFolder(path=str(root))
    session.add(rf)
    session.flush()
    return root, rf


def _setup_defaults(client, tmp_path):
    with client.app.state.session_factory() as session:
        root, rf = _make_root(session, tmp_path)
        profile = _make_profile(session)
        profile_id = profile.id
        folder_id = rf.id
        session.commit()
    _add_channel(client.app.state.session_factory(), events=["requested"])
    _login(client, Role.ADMIN)
    resp = client.put(
        "/api/v1/requests/settings",
        json={
            "movie_quality_profile_id": profile_id,
            "movie_root_folder_id": folder_id,
            "series_quality_profile_id": profile_id,
            "series_root_folder_id": folder_id,
            "series_monitor": "all",
        },
    )
    assert resp.status_code == 200, resp.text
    return profile_id, folder_id


def _create_requester(client):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, "Alice", Role.REQUESTER, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": "Alice", "password": PASSWORD},
    )
    assert resp.status_code == 200


# ── Tests for notify() ───────────────────────────────────────────────────

class TestNotifyMessageFormat:
    """Test that notify() builds the correct title and body."""

    def test_notify_with_year(self, db_session):
        title = _add_title(db_session, name="The Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(
            db_session, "grabbed", title,
            label="S01E02", user_name="alice", detail="Release: 1080p.WEB",
        )

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["title"] == "Grabbed: The Movie (2024)"
        body = jobs[0].payload["body"]
        assert "Title: The Movie (2024)" in body
        assert "Episode: S01E02" in body
        assert "User: alice" in body
        assert "Release: 1080p.WEB" in body

    def test_notify_without_year(self, db_session):
        title = _add_title(db_session, name="Timeless Film", year=None)
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["title"] == "Grabbed: Timeless Film"
        assert "Title: Timeless Film" in jobs[0].payload["body"]
        assert "(2024)" not in jobs[0].payload["body"]

    def test_notify_no_enabled_channel(self, db_session):
        title = _add_title(db_session, name="No Notify", year=2024)
        # No channel subscribed
        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0

    def test_notify_disabled_channel(self, db_session):
        title = _add_title(db_session, name="Disabled", year=2024)
        _add_channel(db_session, events=["grabbed"], enabled=False)
        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0

    def test_notify_safety_when_queue_event_raises(self, db_session):
        title = _add_title(db_session, name="Safe", year=2024)
        _add_channel(db_session, events=["grabbed"])

        with patch(
            "all_togetharr.notifications.events.queue_event",
            side_effect=RuntimeError("boom"),
        ):
            notify(db_session, "grabbed", title)  # Should NOT raise

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0

    def test_notify_no_detail(self, db_session):
        title = _add_title(db_session, name="Minimal", year=2024)
        _add_channel(db_session, events=["imported"])
        notify(db_session, "imported", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert "Title: Minimal (2024)" in jobs[0].payload["body"]
        assert "Episode:" not in jobs[0].payload["body"]
        assert "User:" not in jobs[0].payload["body"]

    def test_notify_title_none_returns_early(self, db_session):
        """notify() must not raise when title is None."""
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", None)  # Should NOT raise

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0


# ── Integration: grab ─────────────────────────────────────────────────────

class TestGrabIntegration:
    """Test that grab_release triggers a notification."""

    def test_grab_queues_notification(self, db_session, secret_box):
        title = _add_title(db_session, status=TitleStatus.SEARCHING)
        user = _add_user(db_session)
        indexer = _add_indexer(db_session)
        enabled_channel = _add_channel(db_session, events=["grabbed"])
        _add_channel(db_session, events=["grabbed"], enabled=False)

        rel = _add_release(db_session, title, indexer)

        class FakeClient:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def ensure_category(self, name):
                pass
            def add(self, request):
                pass

        # Patch the fetcher, client, and config so grab doesn't need real services
        with patch("all_togetharr.downloads.grab.fetch_release") as mock_fetch, \
             patch("all_togetharr.downloads.grab.build_client") as mock_client, \
             patch("all_togetharr.downloads.grab.get_client_config") as mock_config:
            mock_fetch.return_value = type("FetchedRelease", (), {"magnet": "magnet:?x"})
            mock_client.return_value = FakeClient()
            mock_config.return_value = type(
                "Config", (),
                {"id": 1, "kind": "qbittorrent", "category": "movies"},
            )()

            grab_release(
                db_session, rel, user=user,
                override=False, secret_box=secret_box,
            )

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["channel_id"] == enabled_channel.id
        assert jobs[0].payload["event"] == "grabbed"
        assert "Test Movie" in jobs[0].payload["title"]
        assert "Release: Movie.Name.2024.1080p.WEB-DL.x264" in jobs[0].payload["body"]


# ── Integration: download_failed ──────────────────────────────────────────

class TestDownloadFailedIntegration:
    """Test that a download failure triggers a notification."""

    def test_download_failed_queues_notification(self, db_session, secret_box):
        title = _add_title(db_session, status=TitleStatus.DOWNLOADING)
        enabled_channel = _add_channel(db_session, events=["download_failed"])
        _add_channel(db_session, events=["download_failed"], enabled=False)

        # Create a download row
        dl = Download(
            title_id=title.id,
            release_name="Bad.Release.2024.720p",
            indexer_name="idx",
            quality="720p",
            size_bytes=1_000_000_000,
            state=DownloadState.STALLED,
            client_kind="qbittorrent", client_tag="test-tag", indexer_id=1,
        )
        db_session.add(dl)
        db_session.commit()
        db_session.refresh(dl)

        # Import and call the monitor's failure path
        from all_togetharr.downloads.monitor import _fail_download
        _fail_download(db_session, dl, "client_error")

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["channel_id"] == enabled_channel.id
        assert jobs[0].payload["event"] == "download_failed"
        assert "client_error" in jobs[0].payload["body"]

    def test_download_failed_with_episode_label(self, db_session, secret_box):
        """download_failed should pass the episode label."""
        series = _add_series(db_session, status=TitleStatus.DOWNLOADING)

        # Add season and episode
        season = Season(title_id=series.id, season_number=1)
        db_session.add(season)
        db_session.flush()

        ep = Episode(
            title_id=series.id,
            season_number=1,
            episode_number=2,
            name="Episode Two",
        )
        db_session.add(ep)
        db_session.commit()
        db_session.refresh(series)

        _add_channel(db_session, events=["download_failed"])

        # Create a download row linked to the series
        dl = Download(
            title_id=series.id,
            release_name="Test.Series.S01E02.720p",
            indexer_name="idx",
            quality="720p",
            size_bytes=1_000_000_000,
            state=DownloadState.STALLED,
            client_kind="qbittorrent", client_tag="test-tag", indexer_id=1,
        )
        db_session.add(dl)
        db_session.commit()
        db_session.refresh(dl)

        # Link the download to the episode
        from all_togetharr.downloads.models import DownloadEpisode
        db_session.add(DownloadEpisode(download_id=dl.id, episode_id=ep.id))
        db_session.commit()

        from all_togetharr.downloads.monitor import _fail_download
        _fail_download(db_session, dl, "client_error")

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert "Episode: S01E02" in jobs[0].payload["body"]


# ── Integration: movie import ─────────────────────────────────────────────

class TestMovieImportIntegration:
    """Test that movie import triggers a notification."""

    def test_movie_import_queues_notification(self, db_session, tmp_path):
        title = _add_title(db_session, status=TitleStatus.IMPORTING)
        enabled_channel = _add_channel(db_session, events=["imported"])
        _add_channel(db_session, events=["imported"], enabled=False)

        # Add root folder
        rf = Path(tmp_path / "lib")
        rf.mkdir(parents=True)
        real_rf = RootFolder(path=str(rf))
        db_session.add(real_rf)
        db_session.commit()
        title.root_folder_id = real_rf.id
        db_session.flush()

        # Create a video file
        video = rf / "movie.mp4"
        video.write_bytes(b"fake")

        import_file(
            db_session, title, video,
            quality="1080p", format_score=0,
            release_name="Test Movie 2024 1080p",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
        )

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["channel_id"] == enabled_channel.id
        assert jobs[0].payload["event"] == "imported"
        assert "Test Movie" in jobs[0].payload["title"]


# ── Integration: episode import ───────────────────────────────────────────

class TestEpisodeImportIntegration:
    """Test that episode import triggers a notification with episode label."""

    def test_episode_import_queues_notification(self, db_session, tmp_path):
        series = _add_series(db_session, status=TitleStatus.IMPORTING)
        enabled_channel = _add_channel(db_session, events=["imported"])
        _add_channel(db_session, events=["imported"], enabled=False)

        # Add season and episode
        season = Season(title_id=series.id, season_number=1)
        db_session.add(season)
        db_session.flush()

        ep = Episode(
            title_id=series.id,
            season_number=1,
            episode_number=2,
            name="Episode Two",
        )
        db_session.add(ep)
        db_session.commit()
        db_session.refresh(series)

        # Add root folder
        rf = Path(tmp_path / "lib")
        rf.mkdir(parents=True)
        real_rf = RootFolder(path=str(rf))
        db_session.add(real_rf)
        db_session.commit()
        series.root_folder_id = real_rf.id
        db_session.flush()

        # Create episode file
        video = rf / "Test.Series.S01E02.Episode.Two.mp4"
        video.write_bytes(b"fake")

        episodes = db_session.scalars(
            select(Episode).where(Episode.id == ep.id)
        ).all()

        def mock_probe(p): return None

        import_episode_file(
            db_session, series, video, episodes,
            quality="1080p", format_score=0,
            release_name="Test.Series.S01E02.1080p",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
            prober=mock_probe,
        )

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["channel_id"] == enabled_channel.id
        assert jobs[0].payload["event"] == "imported"
        assert "Test Series" in jobs[0].payload["title"]
        assert "Episode: S01E02" in jobs[0].payload["body"]


# ── Integration: import_failed ────────────────────────────────────────────

class TestImportFailedIntegration:
    """Test that import failure triggers a notification."""

    def test_import_failed_queues_notification(self, db_session, tmp_path):
        title = _add_title(db_session, status=TitleStatus.IMPORTING)
        enabled_channel = _add_channel(db_session, events=["import_failed"])
        _add_channel(db_session, events=["import_failed"], enabled=False)

        # Create a download row
        dl = Download(
            title_id=title.id,
            release_name="Bad.Release.2024.720p",
            indexer_name="idx",
            quality="720p",
            size_bytes=1_000_000_000,
            state=DownloadState.STALLED,
            client_kind="qbittorrent", client_tag="test-tag", indexer_id=1,
        )
        db_session.add(dl)
        db_session.commit()
        db_session.refresh(dl)

        # Call _handle_failure directly
        _handle_failure(db_session, title, dl, "no_video_found", "Bad.Release.2024.720p")

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["channel_id"] == enabled_channel.id
        assert jobs[0].payload["event"] == "import_failed"
        assert "no_video_found" in jobs[0].payload["body"]


# ── Integration: POST /requests ───────────────────────────────────────────

class TestRequestIntegration:
    """Test that POST /requests triggers a notification via the real route."""

    def test_request_post_queues_notification(self, client, tmp_path):
        """Sign in as a requester, POST /api/v1/requests for a series,
        and assert the 'requested' job has the right body."""
        _setup_defaults(client, tmp_path)
        _create_requester(client)

        resp = client.post(
            "/api/v1/requests",
            json={"tmdb_id": 1396, "type": "series", "seasons": [1, 2]},
        )
        assert resp.status_code == 201, resp.text

        with client.app.state.session_factory() as session:
            title = session.scalar(select(Title).where(Title.tmdb_id == 1396))
            assert title is not None

            # Check the requested job
            jobs = session.scalars(
                select(Job).where(
                    Job.name == "send_notification",
                    Job.status == JobStatus.PENDING,
                )
            ).all()
            requested_jobs = [j for j in jobs if j.payload["event"] == "requested"]
            assert len(requested_jobs) == 1
            assert "Breaking Bad" in requested_jobs[0].payload["title"]
            assert "User: Alice" in requested_jobs[0].payload["body"]
            assert "Seasons 1, 2" in requested_jobs[0].payload["body"]


# ── Integration: available after import ───────────────────────────────────

class TestAvailableIntegration:
    """Test that completing a request triggers ONE available notification."""

    def test_available_one_notification_per_call(self, db_session, tmp_path):
        series = _add_series(db_session, status=TitleStatus.AVAILABLE)

        # Add season and episode
        season = Season(title_id=series.id, season_number=1)
        db_session.add(season)
        db_session.flush()

        ep = Episode(
            title_id=series.id,
            season_number=1,
            episode_number=1,
            monitored=True,
            air_date=datetime(2023, 1, 1).date(),
        )
        db_session.add(ep)
        db_session.commit()
        db_session.refresh(series)

        # Add two users who requested
        user1 = _add_user(db_session, name="alice")
        user2 = _add_user(db_session, name="bob")

        req1 = MediaRequest(
            user_id=user1.id, title_id=series.id,
            seasons=[1], status=RequestStatus.requested,
        )
        req2 = MediaRequest(
            user_id=user2.id, title_id=series.id,
            seasons=[1], status=RequestStatus.requested,
        )
        db_session.add_all([req1, req2])
        db_session.commit()

        enabled_channel = _add_channel(db_session, events=["available"])
        _add_channel(db_session, events=["available"], enabled=False)

        # Add root folder and episode file
        rf = Path(tmp_path / "lib")
        rf.mkdir(parents=True)
        real_rf = RootFolder(path=str(rf))
        db_session.add(real_rf)
        db_session.commit()
        series.root_folder_id = real_rf.id
        db_session.flush()

        video = rf / "Test.Series.S01E01.mp4"
        video.write_bytes(b"fake")

        episodes = db_session.scalars(
            select(Episode).where(Episode.id == ep.id)
        ).all()

        import_episode_file(
            db_session, series, video, episodes,
            quality="1080p", format_score=0,
            release_name="Test.Series.S01E01.1080p",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
        )

        jobs = _get_pending_jobs(db_session)
        # Exactly ONE available job even though 2 users requested
        available_jobs = [j for j in jobs if j.payload["event"] == "available"]
        assert len(available_jobs) == 1
        assert available_jobs[0].payload["channel_id"] == enabled_channel.id
        assert "alice" in available_jobs[0].payload["body"]
        assert "bob" in available_jobs[0].payload["body"]


# ── Library imports: no notification ──────────────────────────────────────

class TestLibraryImportNoNotification:
    """Test that library imports do NOT trigger notifications.

    This is a behaviour test: run a real library import via adopt() and
    assert that zero send_notification jobs are queued even when an
    enabled channel subscribed to 'imported' exists.
    """

    def test_library_import_queues_no_notification(self, tmp_path):
        root, movie_dir, video = _make_library(tmp_path)
        engine, factory = _make_db(tmp_path)
        session = factory()

        # Add a root folder and an enabled 'imported' channel
        root_folder = RootFolder(path=str(root))
        session.add(root_folder)
        session.commit()
        session.refresh(root_folder)

        _add_channel(session, events=["imported"])

        # Adopt the movie via the library import path
        tmdb = FakeTmdb(details={603: _make_details(603, "Heat", 1995)})
        results = adopt(
            session, tmdb,
            [{"folder": str(movie_dir), "tmdb_id": 603}],
            monitored=True,
            prober=fake_prober,
        )

        assert len(results) == 1
        assert results[0]["ok"] is True

        # Assert zero send_notification jobs were queued
        notif_jobs = session.scalars(
            select(Job).where(Job.name == "send_notification")
        ).all()
        assert len(notif_jobs) == 0

        session.close()
        engine.dispose()


def _make_library(tmp_path, name="Heat (1995)", video_name="Heat (1995) [Bluray-1080p].mkv"):
    root = tmp_path / "movies"
    root.mkdir(parents=True, exist_ok=True)
    movie_dir = root / name
    movie_dir.mkdir()
    video = movie_dir / video_name
    video.write_bytes(b"fake video content")
    return root, movie_dir, video


def _make_db(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    return engine, factory


def _make_details(tmdb_id=603, name="The Matrix", year=1999, poster_path="/poster.jpg",
                  imdb_id="tt0133093"):
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.MOVIE,
        name=name,
        year=year,
        overview="overview",
        poster_path=poster_path,
        imdb_id=imdb_id,
        tvdb_id=None,
        runtime_minutes=136,
        seasons=[],
        release_dates=None,
    )


def fake_prober(path):
    return MediaInfo(
        video_codec="hevc",
        resolution="1080p",
        hdr="HDR10",
        audio=[{"codec": "aac", "channels": 2, "language": "eng"}],
        subtitle_languages=["eng"],
    )


# ── Safety: deleted title in monitor ──────────────────────────────────────

class TestMonitorSafety:
    """Test that the monitor's _fail_download handles a deleted title."""

    def test_fail_download_with_deleted_title(self, db_session, tmp_path):
        """When a title has been deleted, _fail_download should not raise
        and should still mark the download as failed."""
        # Create a download row with a title_id that doesn't exist
        dl = Download(
            title_id=99999,  # Non-existent title
            release_name="Bad.Release.2024.720p",
            indexer_name="idx",
            quality="720p",
            size_bytes=1_000_000_000,
            state=DownloadState.STALLED,
            client_kind="qbittorrent", client_tag="test-tag", indexer_id=1,
        )
        db_session.add(dl)
        db_session.commit()
        db_session.refresh(dl)

        # Import and call the monitor's failure path
        from all_togetharr.downloads.monitor import _fail_download
        _fail_download(db_session, dl, "client_error")

        # Download should be marked failed
        db_session.refresh(dl)
        assert dl.state == "failed"
        assert dl.error_kind == "client_error"

        # No notification should be queued (title is None)
        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0


# ── Safety: notify doesn't raise ──────────────────────────────────────────

class TestNotifySafety:
    """Test that notify never raises even when queue_event fails."""

    def test_grab_succeeds_when_notify_fails(self, db_session, tmp_path, secret_box):
        """Even if queue_event raises, grab_release should succeed."""
        title = _add_title(db_session, status=TitleStatus.SEARCHING)
        user = _add_user(db_session)
        indexer = _add_indexer(db_session)
        rel = _add_release(db_session, title, indexer)

        def raising_queue(*a, **kw):
            raise RuntimeError("queue_event is broken")

        class FakeClient:
            def __enter__(self):
                return self
            def __exit__(self, *a):
                pass
            def ensure_category(self, name):
                pass
            def add(self, request):
                pass

        with patch("all_togetharr.notifications.events.queue_event", raising_queue), \
             patch("all_togetharr.downloads.grab.fetch_release") as mock_fetch, \
             patch("all_togetharr.downloads.grab.build_client") as mock_client, \
             patch("all_togetharr.downloads.grab.get_client_config") as mock_config:
            mock_fetch.return_value = type("FetchedRelease", (), {"magnet": "magnet:?x"})
            mock_client.return_value = FakeClient()
            mock_config.return_value = type(
                "Config", (),
                {"id": 1, "kind": "qbittorrent", "category": "movies"},
            )()

            # Should NOT raise
            result = grab_release(
                db_session, rel, user=user,
                override=False, secret_box=secret_box,
            )

        assert result is not None
