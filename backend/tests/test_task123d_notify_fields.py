"""Task 123d — notify() passes structured fields and title_id into the job
payload, and the three new event labels render correctly.

Fixtures and helpers follow tests/test_task164d_notify_poster.py (db_engine,
db_session, _add_title, _add_channel, _get_pending_jobs).
"""

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.notifications.events import notify
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus

# ── Fixtures and helpers (from tests/test_task164d_notify_poster.py) ──────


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


# ── 1. notify with fields stores them (and title_id) in the payload ────────


class TestNotifyFieldsPayload:
    def test_notify_with_fields_stores_them_in_payload(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])

        notify(
            db_session,
            "grabbed",
            title,
            fields=[("Quality", "2160p"), ("Indexer", "NZBGeek")],
        )

        jobs = _get_pending_jobs(db_session)
        assert len(jobs) == 1
        payload = jobs[0].payload
        assert payload["fields"] == [["Quality", "2160p"], ["Indexer", "NZBGeek"]]
        assert payload["title_id"] == title.id
        assert payload["event"] == "grabbed"
        assert payload["title"] == "Grabbed: Test Movie (2024)"

    def test_fields_are_stored_as_lists_of_pairs(self, db_session):
        # JSON has no tuples: each pair must round-trip as a two-element list.
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", title, fields=[("Quality", "2160p")])
        stored = _get_pending_jobs(db_session)[0].payload["fields"]
        assert stored == [["Quality", "2160p"]]
        assert all(isinstance(pair, list) for pair in stored)
        assert all(len(pair) == 2 for pair in stored)

    def test_notify_without_fields_has_no_fields_key(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert "fields" not in payload

    def test_notify_with_empty_fields_list_has_no_fields_key(self, db_session):
        # An empty list means "no fields": the key is omitted, not stored as [].
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", title, fields=[])
        payload = _get_pending_jobs(db_session)[0].payload
        assert "fields" not in payload

    def test_title_id_is_always_stored_even_without_fields(self, db_session):
        # title_id rides on every notify call (123c stores it only when set).
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(db_session, "grabbed", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title_id"] == title.id

    def test_fields_and_label_do_not_disturb_the_body(self, db_session):
        # The plain-text body is built from label/user_name/detail only; the
        # structured fields ride alongside it and never change the body text.
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        notify(
            db_session,
            "grabbed",
            title,
            label="S01E02",
            user_name="alice",
            detail="Release: Movie.Name.2024.1080p.WEB-DL.x264",
            fields=[("Quality", "1080p")],
        )
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["body"] == (
            "Title: Test Movie (2024)\n"
            "Episode: S01E02\n"
            "User: alice\n"
            "Release: Movie.Name.2024.1080p.WEB-DL.x264"
        )
        assert payload["fields"] == [["Quality", "1080p"]]

    def test_fields_must_be_passed_as_keyword(self, db_session):
        # fields is keyword-only (it follows the * in the notify signature).
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["grabbed"])
        with pytest.raises(TypeError):
            notify(db_session, "grabbed", title, None, None, None, [("Q", "2160p")])


# ── 2. the three new event labels render in the message title ──────────────


class TestNewEventLabels:
    def test_upgrade_label(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["upgrade"])
        notify(db_session, "upgrade", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title"] == "Upgrade: Test Movie (2024)"
        assert payload["event"] == "upgrade"

    def test_deleted_label(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["deleted"])
        notify(db_session, "deleted", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title"] == "Deleted: Test Movie (2024)"
        assert payload["event"] == "deleted"

    def test_download_warning_label(self, db_session):
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["download_warning"])
        notify(db_session, "download_warning", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title"] == "Download warning: Test Movie (2024)"
        assert payload["event"] == "download_warning"

    def test_label_without_year_omits_the_parenthetical(self, db_session):
        title = _add_title(db_session, name="No Year", year=None)
        _add_channel(db_session, events=["upgrade"])
        notify(db_session, "upgrade", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title"] == "Upgrade: No Year"

    def test_unknown_event_falls_back_to_the_raw_event_name(self, db_session):
        # An event missing from EVENT_LABELS uses the raw name as the label.
        title = _add_title(db_session, name="Test Movie", year=2024)
        _add_channel(db_session, events=["health_issue"])
        notify(db_session, "health_issue", title)
        payload = _get_pending_jobs(db_session)[0].payload
        assert payload["title"] == "health_issue: Test Movie (2024)"


# ── 3. notify never raises when queue_event fails ──────────────────────────


class TestNotifyNeverRaises:
    def test_notify_never_raises_when_queue_event_fails(self, db_session):
        from unittest.mock import patch

        title = _add_title(db_session, name="Safe", year=2024)
        _add_channel(db_session, events=["grabbed"])

        with patch(
            "all_togetharr.notifications.events.queue_event",
            side_effect=RuntimeError("boom"),
        ):
            notify(db_session, "grabbed", title)  # Should NOT raise

        # The patched queue_event never ran the real enqueue, so nothing was queued.
        assert len(_get_pending_jobs(db_session)) == 0

    def test_notify_never_raises_when_fields_cause_a_failure(self, db_session):
        # A non-serialisable fields value must not crash the caller: the
        # never-raise guard swallows whatever queue_event raises.
        title = _add_title(db_session, name="Safe", year=2024)
        _add_channel(db_session, events=["grabbed"])
        # object() is not JSON-serialisable; queue_event's enqueue would fail,
        # but notify must still return quietly.
        notify(db_session, "grabbed", title, fields=[("Quality", object())])
        # No assertion on the job: the point is that notify did not raise.
