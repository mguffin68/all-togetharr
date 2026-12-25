"""Task 164c: poster_url carried through queue_event and deliver (Gitea #56)."""

import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.service import SEND_JOB, deliver, queue_event
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

# ── Fixtures and helpers (from tests/test_task79a2_notification_senders.py) ──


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


def _add_channel(session: Session, **kwargs) -> NotificationChannel:
    ch = NotificationChannel(**kwargs)
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _encrypt_secrets(secret_box: SecretBox, data: dict) -> str:
    return secret_box.encrypt(json.dumps(data))


def _make_recorded_transport() -> tuple[httpx.MockTransport, list[httpx.Request]]:
    recorded: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return httpx.Response(200, content="ok")

    return httpx.MockTransport(handler), recorded


POSTER = "https://image.tmdb.org/t/p/w342/x.jpg"


def _discord_channel(db_session, secret_box) -> NotificationChannel:
    return _add_channel(
        db_session,
        type="discord",
        name="D",
        enabled=True,
        events=["available"],
        settings={},
        secrets_encrypted=_encrypt_secrets(
            secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}
        ),
    )


# ── queue_event payload tests ─────────────────────────────────────────────


class TestQueueEventPosterPayload:
    def test_payload_includes_poster_url(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        count = queue_event(
            db_session, "available", "T", "B", poster_url=POSTER
        )
        assert count == 1
        jobs = db_session.query(Job).all()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.name == SEND_JOB
        assert job.payload == {
            "channel_id": ch.id,
            "event": "available",
            "title": "T",
            "body": "B",
            "poster_url": POSTER,
        }

    def test_payload_without_poster_url_has_no_key(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B")
        jobs = db_session.query(Job).all()
        assert len(jobs) == 1
        assert jobs[0].payload == {
            "channel_id": ch.id,
            "event": "available",
            "title": "T",
            "body": "B",
        }
        assert "poster_url" not in jobs[0].payload

    def test_payload_with_poster_url_none_has_no_key(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", poster_url=None)
        jobs = db_session.query(Job).all()
        assert len(jobs) == 1
        assert jobs[0].payload == {
            "channel_id": ch.id,
            "event": "available",
            "title": "T",
            "body": "B",
        }
        assert "poster_url" not in jobs[0].payload

    def test_payload_with_empty_poster_url_has_no_key(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", poster_url="")
        jobs = db_session.query(Job).all()
        assert len(jobs) == 1
        assert jobs[0].payload == {
            "channel_id": ch.id,
            "event": "available",
            "title": "T",
            "body": "B",
        }
        assert "poster_url" not in jobs[0].payload

    def test_poster_url_is_keyword_only(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        with pytest.raises(TypeError):
            queue_event(db_session, "available", "T", "B", "https://x")


# ── deliver tests ─────────────────────────────────────────────────────────


class TestDeliverPoster:
    def test_deliver_adds_thumbnail_when_poster_url_present(
        self, db_session, secret_box
    ):
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "poster_url": POSTER,
            },
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 1
        data = json.loads(recorded[0].content)
        assert data["embeds"][0]["thumbnail"] == {"url": POSTER}

    def test_deliver_old_payload_without_poster_url_has_no_thumbnail(
        self, db_session, secret_box
    ):
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {"channel_id": ch.id, "event": "available", "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 1
        data = json.loads(recorded[0].content)
        assert "thumbnail" not in data["embeds"][0]