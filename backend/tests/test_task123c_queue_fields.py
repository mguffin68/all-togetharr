"""Task 123c — queue_event fields/title_id payload, exact-duplicate suppression,
and _deliver link composition (Gitea #56 follow-up).

Fixtures and helpers follow tests/test_task164c_service_poster.py; the
429-then-204 retry test follows the runner pattern from
tests/test_task79a2_notification_senders.py (TestRunnerRetries).
"""

import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from all_togetharr.main import create_app
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.service import (
    SEND_JOB,
    deliver,
    queue_event,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import UserExistsError, create_user
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings import Settings

# ── Fixtures and helpers (from tests/test_task164c_service_poster.py) ──────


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
    return Settings(config_dir=tmp_path / "config", data_dir=tmp_path / "data")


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
APP_URL = "https://media.example.com"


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


def _jobs(db_session, name=SEND_JOB):
    return db_session.query(Job).filter_by(name=name).all()


# ── 1. queue_event payload: fields and title_id present only when set ───────


class TestQueueEventFieldsPayload:
    def test_payload_includes_fields_and_title_id(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        count = queue_event(
            db_session,
            "available",
            "T",
            "B",
            fields=(("Quality", "2160p"), ("Indexer", "NZBGeek")),
            title_id=42,
        )
        assert count == 1
        jobs = _jobs(db_session)
        assert len(jobs) == 1
        assert jobs[0].payload == {
            "channel_id": ch.id,
            "event": "available",
            "title": "T",
            "body": "B",
            "fields": [["Quality", "2160p"], ["Indexer", "NZBGeek"]],
            "title_id": 42,
        }

    def test_fields_are_stored_as_lists_of_pairs(self, db_session, secret_box):
        # JSON has no tuples: each pair must round-trip as a two-element list.
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", fields=(("K", "V"),), title_id=7)
        stored = _jobs(db_session)[0].payload["fields"]
        assert stored == [["K", "V"]]
        assert all(isinstance(pair, list) for pair in stored)
        assert all(len(pair) == 2 for pair in stored)

    def test_payload_without_fields_has_no_key(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B")
        assert "fields" not in _jobs(db_session)[0].payload

    def test_payload_with_empty_fields_has_no_key(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", fields=())
        assert "fields" not in _jobs(db_session)[0].payload

    def test_payload_without_title_id_has_no_key(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", title_id=None)
        assert "title_id" not in _jobs(db_session)[0].payload

    def test_title_id_zero_is_stored(self, db_session, secret_box):
        # 0 is a falsy id but a valid title_id; the key must still be present.
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", title_id=0)
        assert _jobs(db_session)[0].payload["title_id"] == 0

    def test_fields_and_title_id_are_keyword_only(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        with pytest.raises(TypeError):
            queue_event(db_session, "available", "T", "B", (), 42)


# ── 2. Exact-duplicate suppression ──────────────────────────────────────────


class TestQueueEventDedupe:
    def test_duplicate_returns_zero_and_leaves_one_job(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        first = queue_event(db_session, "available", "T", "B")
        second = queue_event(db_session, "available", "T", "B")
        assert first == 1
        assert second == 0
        assert len(_jobs(db_session)) == 1

    def test_duplicate_including_fields_and_title_id_is_suppressed(
        self, db_session, secret_box
    ):
        _discord_channel(db_session, secret_box)
        queue_event(
            db_session, "available", "T", "B",
            fields=(("Quality", "2160p"),), title_id=42,
        )
        second = queue_event(
            db_session, "available", "T", "B",
            fields=(("Quality", "2160p"),), title_id=42,
        )
        assert second == 0
        assert len(_jobs(db_session)) == 1

    def test_different_fields_is_not_a_duplicate(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", fields=(("A", "1"),))
        second = queue_event(db_session, "available", "T", "B", fields=(("A", "2"),))
        assert second == 1
        assert len(_jobs(db_session)) == 2

    def test_different_title_id_is_not_a_duplicate(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B", title_id=1)
        second = queue_event(db_session, "available", "T", "B", title_id=2)
        assert second == 1
        assert len(_jobs(db_session)) == 2

    def test_different_body_still_queues(self, db_session, secret_box):
        _discord_channel(db_session, secret_box)
        queue_event(db_session, "available", "T", "B1")
        second = queue_event(db_session, "available", "T", "B2")
        assert second == 1
        assert len(_jobs(db_session)) == 2

    def test_different_event_still_queues(self, db_session, secret_box):
        ch = _add_channel(
            db_session,
            type="discord",
            name="D",
            enabled=True,
            events=["available", "grabbed"],
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}
            ),
        )
        queue_event(db_session, "available", "T", "B")
        second = queue_event(db_session, "grabbed", "T", "B")
        assert second == 1
        assert len(_jobs(db_session)) == 2
        assert {j.payload["event"] for j in _jobs(db_session)} == {"available", "grabbed"}
        assert ch.id is not None

    def test_different_channel_still_queues(self, db_session, secret_box):
        _add_channel(
            db_session,
            type="discord",
            name="D2",
            enabled=True,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/3/4"}
            ),
        )
        _discord_channel(db_session, secret_box)
        # Both channels subscribe to "available"; each gets its own job.
        count = queue_event(db_session, "available", "T", "B")
        assert count == 2
        assert len(_jobs(db_session)) == 2

    def test_disabled_channel_still_queues_nothing(self, db_session, secret_box):
        _add_channel(
            db_session,
            type="discord",
            name="Off",
            enabled=False,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}
            ),
        )
        assert queue_event(db_session, "available", "T", "B") == 0
        assert len(_jobs(db_session)) == 0

    def test_non_subscribed_channel_still_queues_nothing(self, db_session, secret_box):
        _add_channel(
            db_session,
            type="discord",
            name="Other",
            enabled=True,
            events=["grabbed"],  # not "available"
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}
            ),
        )
        assert queue_event(db_session, "available", "T", "B") == 0
        assert len(_jobs(db_session)) == 0

    def test_dedupe_does_not_suppress_across_channels(self, db_session, secret_box):
        # Two enabled channels both subscribed: identical event/title/body but
        # different channel_id, so both must be queued.
        _add_channel(
            db_session,
            type="discord",
            name="D2",
            enabled=True,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/3/4"}
            ),
        )
        _discord_channel(db_session, secret_box)
        assert queue_event(db_session, "available", "T", "B") == 2
        assert len(_jobs(db_session)) == 2


# ── 3. _deliver: fields and url composition ─────────────────────────────────


class TestDeliverFieldsAndUrl:
    def test_deliver_renders_fields_in_discord(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "fields": [["Quality", "2160p"], ["Indexer", "NZBGeek"]],
            },
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 1
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert embed["fields"] == [
            {"name": "Quality", "value": "2160p", "inline": True},
            {"name": "Indexer", "value": "NZBGeek", "inline": True},
        ]

    def test_deliver_builds_url_when_app_url_and_title_id(
        self, db_session, secret_box, monkeypatch
    ):
        monkeypatch.setattr(
            "all_togetharr.notifications.service.get_app_url", lambda store: APP_URL
        )
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "title_id": 42,
            },
            secret_box=secret_box,
            transport=transport,
        )
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert embed["url"] == "https://media.example.com/titles/42"

    def test_deliver_strips_trailing_slash_from_app_url(self, db_session, secret_box, monkeypatch):
        monkeypatch.setattr(
            "all_togetharr.notifications.service.get_app_url",
            lambda store: "https://media.example.com/",
        )
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "title_id": 42,
            },
            secret_box=secret_box,
            transport=transport,
        )
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert embed["url"] == "https://media.example.com/titles/42"

    def test_deliver_omits_url_without_app_url(self, db_session, secret_box):
        # No app_url configured: get_app_url returns "" and the url key is absent.
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "title_id": 42,
            },
            secret_box=secret_box,
            transport=transport,
        )
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert "url" not in embed

    def test_deliver_omits_url_without_title_id(self, db_session, secret_box, monkeypatch):
        monkeypatch.setattr(
            "all_togetharr.notifications.service.get_app_url", lambda store: APP_URL
        )
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
            },
            secret_box=secret_box,
            transport=transport,
        )
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert "url" not in embed

    def test_deliver_old_payload_without_fields_works(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {"channel_id": ch.id, "event": "available", "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 1
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert embed["title"] == "T"
        assert embed["description"] == "B"
        assert "fields" not in embed
        assert "url" not in embed

    def test_deliver_field_value_truncated_to_1024(self, db_session, secret_box):
        ch = _discord_channel(db_session, secret_box)
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
                "fields": [["K", "v" * 2000]],
            },
            secret_box=secret_box,
            transport=transport,
        )
        embed = json.loads(recorded[0].content)["embeds"][0]
        assert len(embed["fields"][0]["value"]) == 1024

    def test_deliver_disabled_channel_silent(self, db_session, secret_box):
        ch = _add_channel(
            db_session,
            type="discord",
            name="Off",
            enabled=False,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(
                secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}
            ),
        )
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": ch.id,
                "event": "available",
                "title": "T",
                "body": "B",
            },
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 0

    def test_deliver_missing_channel_silent(self, db_session, secret_box):
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {
                "channel_id": 999,
                "event": "available",
                "title": "T",
                "body": "B",
            },
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 0


# ── 4. 429-then-204 retry through the real runner ───────────────────────────


def _make_app(settings):
    return create_app(settings)


def _add_admin_user(client, name="admin", password="password"):
    with client.app.state.session_factory() as session:
        try:
            create_user(session, name, Role.ADMIN, password=password)
        except UserExistsError:
            pass
        session.commit()


class TestRunnerRetry:
    def test_429_then_204_succeeds(self, settings, tmp_path, monkeypatch):
        app = _make_app(settings)
        webhook_url = "https://discord.com/api/webhooks/retries/secret"

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")

            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Retry",
                    enabled=True,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(
                        app.state.secret_box, {"webhook_url": webhook_url}
                    ),
                )
                queue_event(
                    session,
                    "available",
                    "T",
                    "B",
                    fields=(("Quality", "2160p"),),
                    title_id=ch.id,
                )
                job = session.query(Job).filter_by(name=SEND_JOB).first()
                job.run_at = datetime(2020, 1, 1, tzinfo=UTC)
                session.commit()

            # Only our send_notification job should be claimed.
            with client.app.state.session_factory() as session:
                session.query(Job).filter(Job.name != SEND_JOB).delete()
                session.commit()

            attempts = {"n": 0}

            def wrapper(channel_type, public_settings, secrets, ntfy_base_url, message, **kwargs):
                attempts["n"] += 1
                n = attempts["n"]

                def handler(request):
                    return httpx.Response(429 if n == 1 else 204)

                kwargs["transport"] = httpx.MockTransport(handler)
                from all_togetharr.notifications.senders import send as real_send

                return real_send(
                    channel_type, public_settings, secrets, ntfy_base_url, message, **kwargs
                )

            monkeypatch.setattr("all_togetharr.notifications.service.send", wrapper)

            # First run: 429 -> retry scheduled.
            client.app.state.job_runner.run_once()

            with client.app.state.session_factory() as session:
                job = session.query(Job).filter_by(name=SEND_JOB).first()
                assert job is not None
                assert job.status == JobStatus.PENDING
                assert job.attempts == 1
                assert "HTTP 429" in job.last_error
                assert webhook_url not in job.last_error

            # Second run: 204 -> success.
            with client.app.state.session_factory() as session:
                job = session.query(Job).filter_by(name=SEND_JOB).first()
                job.run_at = datetime(2020, 1, 1, tzinfo=UTC)
                session.commit()

            client.app.state.job_runner.run_once()

            with client.app.state.session_factory() as session:
                job = session.query(Job).filter_by(name=SEND_JOB).first()
                assert job is not None
                assert job.status == JobStatus.SUCCEEDED
                assert job.attempts == 2
                assert job.last_error is None

            assert attempts["n"] == 2
