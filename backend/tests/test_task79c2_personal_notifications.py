"""Tests for personal (per-requester) ntfy notifications — Task 79c2."""

from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import QualityDefinition, QualityProfile
from all_togetharr.downloads.blocklist import BlocklistEntry
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.models import Download
from all_togetharr.importer.service import _handle_failure, import_file
from all_togetharr.main import create_app
from all_togetharr.notifications.events import notify_requesters
from all_togetharr.notifications.senders import NotificationError
from all_togetharr.notifications.service import (
    PERSONAL_JOB,
    deliver_personal,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings import Settings
from all_togetharr.requests.models import MediaRequest, RequestStatus

PASSWORD = "correct horse battery"
EVENT_TITLE = "Test Movie"


# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture
def db_engine():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db_session(db_engine):
    session = sessionmaker(bind=db_engine)()
    yield session
    session.close()


@pytest.fixture
def settings(tmp_path):
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


@pytest.fixture
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


def _recorded_transport(status_code=200):
    recorded: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return httpx.Response(status_code, content="ok")

    return httpx.MockTransport(handler), recorded


def _add_user(session, name="alice", topic=None):
    user = create_user(session, name=name, role=Role.REQUESTER, password="password123")
    user.ntfy_topic = topic
    session.commit()
    session.refresh(user)
    return user


def _add_title(session, **kwargs):
    defaults = dict(
        type=TitleType.MOVIE,
        tmdb_id=1234,
        name=EVENT_TITLE,
        year=2024,
        status=TitleStatus.SEARCHING,
        monitored=True,
    )
    defaults.update(kwargs)
    title = Title(**defaults)
    session.add(title)
    session.commit()
    session.refresh(title)
    return title


def _add_download(session, title, release_name="Test.Movie.2024.720p"):
    dl = Download(
        title_id=title.id,
        release_name=release_name,
        indexer_name="idx",
        quality="720p",
        size_bytes=1_000_000_000,
        state=DownloadState.STALLED,
        client_kind="qbittorrent",
        client_tag="tag",
        indexer_id=1,
    )
    session.add(dl)
    session.commit()
    session.refresh(dl)
    return dl


def _add_request(session, user, title, status=RequestStatus.requested):
    row = MediaRequest(user_id=user.id, title_id=title.id, status=status)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _personal_jobs(session):
    return session.scalars(
        select(Job).where(
            Job.name == PERSONAL_JOB,
            Job.status == JobStatus.PENDING,
        )
    ).all()


# ── deliver_personal ──────────────────────────────────────────────────────

class TestDeliverPersonal:
    def test_posts_to_custom_base_url_with_title_header(self, settings):
        """A custom base URL from PUT /settings is used, topic in the path."""
        transport, recorded = _recorded_transport()
        app = create_app(settings)

        with TestClient(app) as client:
            # Keep the job runner out of the way (no real network).
            client.app.state.job_runner.stop()
            _login(client, Role.ADMIN, "admin")
            resp = client.put(
                "/api/v1/notifications/settings",
                json={"ntfy_base_url": "https://custom.ntfy.io/"},
            )
            assert resp.status_code == 200, resp.text

            secret_box = client.app.state.secret_box
            with client.app.state.session_factory() as session:
                user = _add_user(session, "alice", topic="alice-topic")
                deliver_personal(
                    session,
                    {
                        "user_id": user.id,
                        "title": "Ready to watch: Test Movie (2024)",
                        "body": "Title: Test Movie (2024)",
                    },
                    secret_box=secret_box,
                    transport=transport,
                )

        assert len(recorded) == 1
        assert str(recorded[0].url) == "https://custom.ntfy.io/alice-topic"
        assert recorded[0].headers["title"] == "Ready to watch: Test Movie (2024)"
        assert recorded[0].content == b"Title: Test Movie (2024)"

    def test_user_without_topic_makes_no_request(self, db_session, secret_box):
        transport, recorded = _recorded_transport()
        user = _add_user(db_session, "notopic", topic=None)

        deliver_personal(
            db_session,
            {"user_id": user.id, "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )

        assert recorded == []

    def test_deleted_user_makes_no_request(self, db_session, secret_box):
        transport, recorded = _recorded_transport()

        deliver_personal(
            db_session,
            {"user_id": 424242, "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )

        assert recorded == []

    def test_500_raises_notification_error(self, db_session, secret_box):
        transport, _recorded = _recorded_transport(status_code=500)
        user = _add_user(db_session, "alice", topic="alice-topic")

        with pytest.raises(NotificationError) as exc_info:
            deliver_personal(
                db_session,
                {"user_id": user.id, "title": "T", "body": "B"},
                secret_box=secret_box,
                transport=transport,
            )
        assert str(exc_info.value) == "HTTP 500"


# ── Available after a movie import ────────────────────────────────────────

class TestAvailableAfterImport:
    def test_only_requesters_with_topic_get_one_job_each(self, db_session, tmp_path):
        title = _add_title(db_session, status=TitleStatus.IMPORTING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        bob = _add_user(db_session, "bob", topic=None)
        _add_request(db_session, alice, title)
        _add_request(db_session, bob, title)

        root = tmp_path / "lib"
        root.mkdir(parents=True)
        root_folder = RootFolder(path=str(root))
        db_session.add(root_folder)
        db_session.commit()
        title.root_folder_id = root_folder.id
        db_session.flush()

        video = root / "movie.mp4"
        video.write_bytes(b"fake")

        import_file(
            db_session,
            title,
            video,
            quality="1080p",
            format_score=0,
            release_name="Test Movie 2024 1080p",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
        )

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["user_id"] == alice.id
        assert jobs[0].payload["title"] == "Ready to watch: Test Movie (2024)"
        assert "Title: Test Movie (2024)" in jobs[0].payload["body"]


# ── Available on POST /requests ───────────────────────────────────────────

class TestAvailableOnPost:
    def test_requester_with_topic_gets_one_job(self, settings, tmp_path):
        app = create_app(settings)
        app.dependency_overrides[_tmdb_dependency()] = _stub_tmdb

        with TestClient(app) as client:
            client.app.state.job_runner.stop()
            _setup_request_defaults(client, tmp_path)

            with client.app.state.session_factory() as session:
                root = tmp_path / "series"
                root.mkdir(parents=True, exist_ok=True)
                root_folder = RootFolder(path=str(root))
                session.add(root_folder)
                session.flush()

                title = Title(
                    type=TitleType.SERIES,
                    tmdb_id=1396,
                    name="Test Series",
                    year=2023,
                    status=TitleStatus.AVAILABLE,
                    monitored=True,
                    root_folder_id=root_folder.id,
                )
                session.add(title)
                session.flush()

                season = Season(title_id=title.id, season_number=1, monitored=True)
                session.add(season)
                session.flush()

                media_file = MediaFile(
                    title_id=title.id,
                    path=str(root / "S01E01.mkv"),
                    size=1,
                )
                session.add(media_file)
                session.flush()

                session.add(Episode(
                    title_id=title.id,
                    season_number=1,
                    episode_number=1,
                    name="Pilot",
                    monitored=True,
                    air_date=date(2023, 1, 1),
                    file_id=media_file.id,
                ))
                alice = _add_user(session, "alice", topic="alice-topic")
                session.commit()
                alice_id = alice.id

            resp = client.post(
                "/api/v1/auth/login",
                json={"name": "alice", "password": "password123"},
            )
            assert resp.status_code == 200, resp.text

            resp = client.post(
                "/api/v1/requests",
                json={"tmdb_id": 1396, "type": "series", "seasons": [1]},
            )
            assert resp.status_code == 201, resp.text

            with client.app.state.session_factory() as session:
                jobs = _personal_jobs(session)
                assert len(jobs) == 1
                assert jobs[0].payload["user_id"] == alice_id
                assert jobs[0].payload["title"] == "Ready to watch: Test Series (2023)"


# ── Failure notifications ─────────────────────────────────────────────────

class TestFailureNotifications:
    def test_download_failure_queues_personal_job(self, db_session, secret_box):
        title = _add_title(db_session, status=TitleStatus.DOWNLOADING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        request_row = _add_request(db_session, alice, title)
        _add_download(db_session, title)

        from all_togetharr.downloads.monitor import _fail_download

        dl = db_session.scalar(select(Download))
        _fail_download(db_session, dl, "client_error")

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["user_id"] == alice.id
        assert jobs[0].payload["title"] == "Couldn't get: Test Movie (2024)"
        assert "client_error" in jobs[0].payload["body"]

        # Failure is a warning only: the request stays open for a later search.
        db_session.refresh(request_row)
        assert request_row.status == RequestStatus.requested

    def test_import_failure_queues_personal_job(self, db_session, secret_box):
        title = _add_title(db_session, status=TitleStatus.IMPORTING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        _add_request(db_session, alice, title)
        _add_download(db_session, title, release_name="Bad.Release.2024.720p")

        dl = db_session.scalar(select(Download))
        _handle_failure(db_session, title, dl, "no_video_found", dl.release_name)

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["user_id"] == alice.id
        assert jobs[0].payload["title"] == "Couldn't get: Test Movie (2024)"
        assert "no_video_found" in jobs[0].payload["body"]

    def test_already_available_request_gets_no_failed_job(self, db_session, secret_box):
        title = _add_title(db_session, status=TitleStatus.IMPORTING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        row = _add_request(db_session, alice, title, status=RequestStatus.available)
        _add_download(db_session, title)

        dl = db_session.scalar(select(Download))
        _handle_failure(db_session, title, dl, "no_video_found", dl.release_name)

        assert _personal_jobs(db_session) == []
        db_session.refresh(row)
        assert row.status == RequestStatus.available

    def test_failed_title_without_year_has_no_none(self, db_session, secret_box):
        """A failed notification for a title with no year says just the name."""
        title = _add_title(db_session, name="Timeless", year=None,
                           status=TitleStatus.DOWNLOADING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        _add_request(db_session, alice, title)
        _add_download(db_session, title)

        from all_togetharr.downloads.monitor import _fail_download

        dl = db_session.scalar(select(Download))
        _fail_download(db_session, dl, "client_error")

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["title"] == "Couldn't get: Timeless"
        assert "Title: Timeless" in jobs[0].payload["body"]

    def test_query_error_does_not_break_download_failure(
        self, db_session, secret_box, monkeypatch
    ):
        """A failing request lookup must not roll back the failure handling."""
        title = _add_title(db_session, status=TitleStatus.DOWNLOADING)
        alice = _add_user(db_session, "alice", topic="alice-topic")
        _add_request(db_session, alice, title)
        _add_download(db_session, title)

        def boom(*args, **kwargs):
            raise SQLAlchemyError("requests table unavailable")

        monkeypatch.setattr(
            "all_togetharr.notifications.events._open_request_users", boom
        )

        from all_togetharr.downloads.monitor import _fail_download

        dl = db_session.scalar(select(Download))
        _fail_download(db_session, dl, "client_error")  # must NOT raise

        # The failure handling still happened: blocklist, reset, re-search.
        db_session.refresh(dl)
        assert dl.state == "failed"
        db_session.refresh(title)
        assert title.status == TitleStatus.APPROVED
        assert db_session.scalar(select(func.count()).select_from(BlocklistEntry)) == 1
        assert db_session.scalar(
            select(func.count()).select_from(Job).where(
                Job.name == "auto_search_title"
            )
        ) == 1
        assert _personal_jobs(db_session) == []


# ── notify_requesters ─────────────────────────────────────────────────────

class TestNotifyRequesters:
    def test_same_user_twice_queues_one_job(self, db_session):
        title = _add_title(db_session)
        alice = _add_user(db_session, "alice", topic="alice-topic")

        notify_requesters(db_session, "failed", title, [alice, alice])

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["user_id"] == alice.id

    def test_no_topic_and_missing_year(self, db_session):
        title = _add_title(db_session, name="Timeless", year=None)
        alice = _add_user(db_session, "alice", topic=None)

        notify_requesters(db_session, "available", title, [alice])

        assert _personal_jobs(db_session) == []

    def test_label_and_detail_in_body(self, db_session):
        title = _add_title(db_session)
        alice = _add_user(db_session, "alice", topic="alice-topic")

        notify_requesters(
            db_session, "failed", title, [alice],
            label="S01E02", detail="missing_from_client",
        )

        jobs = _personal_jobs(db_session)
        assert len(jobs) == 1
        body = jobs[0].payload["body"]
        assert "Title: Test Movie (2024)" in body
        assert "Episode: S01E02" in body
        assert "missing_from_client" in body

    def test_never_raises_when_queue_personal_raises(self, db_session, monkeypatch):
        title = _add_title(db_session)
        alice = _add_user(db_session, "alice", topic="alice-topic")

        def boom(*args, **kwargs):
            raise RuntimeError("queue down")

        monkeypatch.setattr(
            "all_togetharr.notifications.events.queue_personal", boom
        )
        notify_requesters(db_session, "available", title, [alice])

        assert _personal_jobs(db_session) == []


# ── Job registration ──────────────────────────────────────────────────────

def test_personal_job_is_registered(settings):
    app = create_app(settings)
    with TestClient(app):
        app.state.job_runner.stop()
        assert PERSONAL_JOB in app.state.job_runner._handlers


# ── Helpers ───────────────────────────────────────────────────────────────

def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as session:
        existing = session.scalar(
            select(User.id).where(User.name_key == name.casefold())
        )
        if existing is None:
            create_user(session, name, role, password=PASSWORD)
        session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text


def _tmdb_dependency():
    from all_togetharr.catalog.routes import get_tmdb_client

    return get_tmdb_client


def _stub_tmdb():
    yield object()


def _setup_request_defaults(client, tmp_path):
    with client.app.state.session_factory() as session:
        for name in ("Bluray-1080p", "WEBDL-1080p"):
            if session.query(QualityDefinition).filter_by(name=name).first() is None:
                session.add(
                    QualityDefinition(
                        name=name, rank=1, min_mb_per_min=0.3, max_mb_per_min=6.0
                    )
                )
        session.flush()
        if session.query(QualityProfile).filter_by(name="HD").first() is None:
            session.add(
                QualityProfile(
                    name="HD",
                    qualities=["Bluray-1080p", "WEBDL-1080p"],
                    cutoff="Bluray-1080p",
                )
            )
        session.flush()
        root_path = Path(tmp_path / "movies")
        root_path.mkdir(parents=True, exist_ok=True)
        root_folder = RootFolder(path=str(root_path))
        session.add(root_folder)
        session.flush()
        profile_id = session.query(QualityProfile).filter_by(name="HD").first().id
        folder_id = root_folder.id
        session.commit()

    _login(client, Role.ADMIN, "admin")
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
