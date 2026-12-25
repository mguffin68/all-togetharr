"""Task 164d: notify() passes the title's poster URL into the job payload."""

from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.notifications.events import notify, poster_url_for
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus

TMDB = "https://image.tmdb.org/t/p/w342"


# ── Fixtures and helpers (from tests/test_task79b1_notification_events.py) ──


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


def _get_pending_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


# ── poster_url_for unit tests ────────────────────────────────────────────


class TestPosterUrlFor:
    def test_https_override_wins(self):
        t = SimpleNamespace(poster_override_url="https://assets.fanart.tv/x.jpg",
                            poster_path="/p.jpg")
        assert poster_url_for(t) == "https://assets.fanart.tv/x.jpg"

    def test_tmdb_path_is_expanded_to_w342(self):
        t = SimpleNamespace(poster_override_url=None, poster_path="/p.jpg")
        assert poster_url_for(t) == "https://image.tmdb.org/t/p/w342/p.jpg"

    def test_plain_http_override_is_rejected(self):
        t = SimpleNamespace(poster_override_url="http://x/a.jpg", poster_path="/p.jpg")
        assert poster_url_for(t) == "https://image.tmdb.org/t/p/w342/p.jpg"

    def test_relative_proxy_override_is_rejected(self):
        t = SimpleNamespace(poster_override_url="/api/v1/images?src=x", poster_path=None)
        assert poster_url_for(t) is None

    def test_both_none_is_none(self):
        t = SimpleNamespace(poster_override_url=None, poster_path=None)
        assert poster_url_for(t) is None

    def test_empty_path_is_none(self):
        t = SimpleNamespace(poster_override_url=None, poster_path="")
        assert poster_url_for(t) is None

    def test_path_without_leading_slash_is_none(self):
        t = SimpleNamespace(poster_override_url=None, poster_path="p.jpg")
        assert poster_url_for(t) is None

    def test_empty_override_falls_through_to_path(self):
        t = SimpleNamespace(poster_override_url="", poster_path="/p.jpg")
        assert poster_url_for(t) == "https://image.tmdb.org/t/p/w342/p.jpg"


# ── notify passes the poster URL into the job payload ───────────────────


class TestNotifyPosterPayload:
    def test_notify_includes_tmdb_poster_url(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024,
                           poster_path="/p.jpg")
        _add_channel(db_session, events=["grabbed"])

        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        payload = jobs[0].payload
        assert payload["poster_url"] == "https://image.tmdb.org/t/p/w342/p.jpg"
        # title and body are unchanged from today
        assert payload["title"] == "Grabbed: Test Movie (2024)"
        assert "Title: Test Movie (2024)" in payload["body"]

    def test_notify_uses_override_url_when_set(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024,
                           poster_path="/p.jpg",
                           poster_override_url="https://assets.fanart.tv/x.jpg")
        _add_channel(db_session, events=["grabbed"])

        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload["poster_url"] == "https://assets.fanart.tv/x.jpg"

    def test_notify_without_poster_has_no_payload_key(self, db_session):
        title = _add_title(db_session, name="No Poster", year=2024,
                           poster_path=None, poster_override_url=None)
        _add_channel(db_session, events=["grabbed"])

        notify(db_session, "grabbed", title)

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        assert "poster_url" not in jobs[0].payload

    def test_notify_never_raises_when_poster_url_for_fails(self, db_session):
        from unittest.mock import patch

        title = _add_title(db_session, name="Safe", year=2024, poster_path="/p.jpg")
        _add_channel(db_session, events=["grabbed"])

        with patch(
            "all_togetharr.notifications.events.poster_url_for",
            side_effect=RuntimeError("boom"),
        ):
            notify(db_session, "grabbed", title)  # Should NOT raise

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 0