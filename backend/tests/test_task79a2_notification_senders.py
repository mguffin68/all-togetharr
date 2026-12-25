"""Tests for notification senders, service, test route, and job registration."""

import json
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from all_togetharr.main import create_app
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.routes import get_notification_transport
from all_togetharr.notifications.senders import Message, NotificationError, send
from all_togetharr.notifications.service import MAX_ATTEMPTS, SEND_JOB, deliver, queue_event
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import UserExistsError, create_user
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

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


def _make_app(settings, transport=None):
    app = create_app(settings)
    if transport is not None:
        app.dependency_overrides[get_notification_transport] = lambda: transport
    return app


def _add_channel(session: Session, **kwargs) -> NotificationChannel:
    ch = NotificationChannel(**kwargs)
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _make_recorded_transport() -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """Return a MockTransport that records every request."""
    recorded: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        return httpx.Response(200, content="ok")

    return httpx.MockTransport(handler), recorded


def _encrypt_secrets(secret_box: SecretBox, data: dict) -> str:
    return secret_box.encrypt(json.dumps(data))


def _add_admin_user(client, name="admin", password="password"):
    """Create an admin user via the app's session factory."""
    with client.app.state.session_factory() as session:
        try:
            create_user(session, name, Role.ADMIN, password=password)
        except UserExistsError:
            pass
        session.commit()


def _login(client, name="admin", password="password"):
    return client.post("/api/v1/auth/login", json={"name": name, "password": password})


# ── send() tests ──────────────────────────────────────────────────────────

class TestSendDiscord:
    def test_posts_correct_url_and_json(self, secret_box):
        transport, recorded = _make_recorded_transport()
        msg = Message("available", "New movie", "Dune")
        send(
            "discord",
            {},
            {"webhook_url": "https://discord.com/api/webhooks/123/abc"},
            "https://ntfy.sh",
            msg,
            transport=transport,
        )
        assert len(recorded) == 1
        req = recorded[0]
        assert str(req.url).startswith("https://discord.com/api/webhooks/123/abc")
        data = json.loads(req.content)
        assert data["embeds"][0]["title"] == "New movie"
        assert data["embeds"][0]["description"] == "Dune"

    def test_non_2xx_raises_notification_error(self):
        def handler(request):
            return httpx.Response(500, content="server error")

        transport = httpx.MockTransport(handler)
        msg = Message("available", "T", "B")
        with pytest.raises(NotificationError) as exc_info:
            send("discord", {}, {"webhook_url": "https://discord.com/api/webhooks/1/2"},
                 "https://ntfy.sh", msg, transport=transport)
        assert str(exc_info.value) == "HTTP 500"
        # Secret URL must NOT appear in the error
        assert "webhooks/1/2" not in str(exc_info.value)


class TestSendNtfy:
    def test_posts_to_correct_url_with_title(self, secret_box):
        transport, recorded = _make_recorded_transport()
        msg = Message("grabbed", "Grabbed!", "Movie")
        send(
            "ntfy",
            {"topic": "mytopic"},
            {},
            "https://ntfy.example.com",
            msg,
            transport=transport,
        )
        assert len(recorded) == 1
        req = recorded[0]
        assert str(req.url) == "https://ntfy.example.com/mytopic"
        assert req.headers["title"] == "Grabbed!"
        assert req.content == b"Movie"
        assert "authorization" not in req.headers

    def test_includes_bearer_when_token_present(self, secret_box):
        transport, recorded = _make_recorded_transport()
        msg = Message("available", "T", "B")
        send(
            "ntfy",
            {"topic": "t"},
            {"token": "secret123"},
            "https://ntfy.sh",
            msg,
            transport=transport,
        )
        req = recorded[0]
        assert req.headers["authorization"] == "Bearer secret123"

    def test_uses_custom_ntfy_base_url_from_settings(self, settings, tmp_path):
        """When PUT /settings changed the base URL, deliver() uses it."""
        transport, recorded = _make_recorded_transport()
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            # Set custom ntfy base URL via the admin settings route
            resp = client.put(
                "/api/v1/notifications/settings",
                json={"ntfy_base_url": "https://custom.ntfy.io"},
            )
            assert resp.status_code == 200

            sb = client.app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="ntfy",
                    name="Custom ntfy",
                    enabled=True,
                    events=["available"],
                    settings={"topic": "custom"},
                    secrets_encrypted=_encrypt_secrets(sb, {}),
                )

                deliver(
                    session,
                    {"channel_id": ch.id, "event": "available", "title": "T", "body": "B"},
                    secret_box=sb,
                    transport=transport,
                )
            req = recorded[0]
            assert "custom.ntfy.io" in str(req.url)
            assert "/custom" in str(req.url)

    def test_500_response_raises_with_no_secret_leak(self):
        def handler(request):
            return httpx.Response(500, content="fail")

        transport = httpx.MockTransport(handler)
        msg = Message("available", "T", "B")
        with pytest.raises(NotificationError) as exc_info:
            send("ntfy", {"topic": "t"}, {"token": "tok123"},
                 "https://ntfy.sh", msg, transport=transport)
        assert str(exc_info.value) == "HTTP 500"
        assert "tok123" not in str(exc_info.value)


class TestSendWebhook:
    def test_posts_correct_url_and_json(self, secret_box):
        transport, recorded = _make_recorded_transport()
        msg = Message("imported", "Imported!", "Film")
        send(
            "webhook",
            {},
            {"url": "https://hooks.example.com/notify"},
            "https://ntfy.sh",
            msg,
            transport=transport,
        )
        assert len(recorded) == 1
        req = recorded[0]
        assert str(req.url).startswith("https://hooks.example.com/notify")
        data = json.loads(req.content)
        assert data["event"] == "imported"
        assert data["title"] == "Imported!"
        assert data["message"] == "Film"

    def test_non_2xx_raises_notification_error(self):
        def handler(request):
            return httpx.Response(403, content="forbidden")

        transport = httpx.MockTransport(handler)
        msg = Message("available", "T", "B")
        with pytest.raises(NotificationError) as exc_info:
            send("webhook", {}, {"url": "https://hooks.example.com/x"},
                 "https://ntfy.sh", msg, transport=transport)
        assert str(exc_info.value) == "HTTP 403"
        assert "hooks.example.com" not in str(exc_info.value)

    def test_301_redirect_raises_notification_error(self):
        def handler(request):
            return httpx.Response(301, content="redirect")

        transport = httpx.MockTransport(handler)
        msg = Message("available", "T", "B")
        with pytest.raises(NotificationError) as exc_info:
            send("webhook", {}, {"url": "https://hooks.example.com/x"},
                 "https://ntfy.sh", msg, transport=transport)
        assert str(exc_info.value) == "HTTP 301"
        assert "hooks.example.com" not in str(exc_info.value)


class TestSendConnectionError:
    def test_http_error_gives_couldnt_reach(self):
        def handler(request):
            raise httpx.ConnectError("boom")

        transport = httpx.MockTransport(handler)
        msg = Message("available", "T", "B")
        with pytest.raises(NotificationError) as exc_info:
            send("discord", {}, {"webhook_url": "https://discord.com/api/webhooks/1/2"},
                 "https://ntfy.sh", msg, transport=transport)
        assert str(exc_info.value) == "Couldn't reach the server"
        assert "webhooks/1/2" not in str(exc_info.value)


# ── queue_event tests ─────────────────────────────────────────────────────

class TestQueueEvent:
    def test_queues_only_matching_enabled_channels(self, db_session, secret_box):
        """With 3 channels (disabled, no event match, matching), queues exactly 1."""
        _add_channel(
            db_session,
            type="discord",
            name="Disabled",
            enabled=False,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
        )
        _add_channel(
            db_session,
            type="discord",
            name="Wrong event",
            enabled=True,
            events=["grabbed"],
            settings={},
            secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/3/4"}),
        )
        ch3 = _add_channel(
            db_session,
            type="discord",
            name="Matching",
            enabled=True,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/5/6"}),
        )

        count = queue_event(db_session, "available", "New", "Movie")
        assert count == 1

        # Check the queued job
        jobs = db_session.query(Job).all()
        assert len(jobs) == 1
        job = jobs[0]
        assert job.name == SEND_JOB
        assert job.payload["channel_id"] == ch3.id
        assert job.payload["event"] == "available"
        assert job.payload["title"] == "New"
        assert job.payload["body"] == "Movie"
        assert job.max_attempts == MAX_ATTEMPTS  # 4

    def test_unknown_event_raises_value_error(self, db_session):
        with pytest.raises(ValueError) as exc_info:
            queue_event(db_session, "nonexistent", "T", "B")
        assert "nonexistent" in str(exc_info.value)

    def test_does_not_commit(self, tmp_path, secret_box):
        """queue_event does NOT commit: a second session sees 0 jobs."""
        # Use a file-based SQLite so a fresh engine sees uncommitted data.
        db_file = tmp_path / "test.db"
        engine = create_engine(f"sqlite:///{db_file}")
        Base.metadata.create_all(engine)
        SessionLocal = sessionmaker(bind=engine)

        with SessionLocal() as db_session:
            _add_channel(
                db_session,
                type="discord",
                name="Ch",
                enabled=True,
                events=["available"],
                settings={},
                secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
            )
            queue_event(db_session, "available", "T", "B")
            # queue_event does not commit; flush may have written to the
            # first session's buffer, but a fresh session should see 0 jobs.
            with SessionLocal() as session2:
                jobs = session2.query(Job).all()
                assert len(jobs) == 0
        # After rollback the first session also sees nothing.
        db_session.rollback()
        jobs = db_session.query(Job).all()
        assert len(jobs) == 0


# ── deliver tests ─────────────────────────────────────────────────────────

class TestDeliver:
    def test_deleted_channel_returns_quietly(self, db_session, secret_box):
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {"channel_id": 999, "event": "available", "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 0

    def test_disabled_channel_returns_quietly(self, db_session, secret_box):
        ch = _add_channel(
            db_session,
            type="discord",
            name="Disabled",
            enabled=False,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
        )
        transport, recorded = _make_recorded_transport()
        deliver(
            db_session,
            {"channel_id": ch.id, "event": "available", "title": "T", "body": "B"},
            secret_box=secret_box,
            transport=transport,
        )
        assert len(recorded) == 0

    def test_failing_transport_raises_notification_error(self, db_session, secret_box):
        def handler(request):
            return httpx.Response(500)

        ch = _add_channel(
            db_session,
            type="discord",
            name="Fail",
            enabled=True,
            events=["available"],
            settings={},
            secrets_encrypted=_encrypt_secrets(secret_box, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
        )
        transport = httpx.MockTransport(handler)
        with pytest.raises(NotificationError) as exc_info:
            deliver(
                db_session,
                {"channel_id": ch.id, "event": "available", "title": "T", "body": "B"},
                secret_box=secret_box,
                transport=transport,
            )
        assert str(exc_info.value) == "HTTP 500"


# ── Job registration test ─────────────────────────────────────────────────

class TestJobRegistration:
    def test_send_notification_is_registered(self, settings):
        app = create_app(settings)
        assert SEND_JOB in app.state.job_runner._handlers


# ── Retries through runner test ───────────────────────────────────────────

class TestRunnerRetries:
    def test_runner_retries_on_failure(self, settings, tmp_path, monkeypatch):
        """Runner retries a failed job: attempts increments, last_error set."""
        app = _make_app(settings)
        webhook_url = "https://discord.com/api/webhooks/retries/secret"

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            # Create a discord channel through the API as admin
            resp = client.post(
                "/api/v1/notifications/channels",
                json={
                    "type": "discord",
                    "name": "Retry",
                    "enabled": True,
                    "events": ["available"],
                    "settings": {"webhook_url": webhook_url},
                },
            )
            assert resp.status_code == 201

            fake_calls = []

            def fake(*args, **kwargs):
                fake_calls.append((args, kwargs))
                raise NotificationError("HTTP 500")

            monkeypatch.setattr("all_togetharr.notifications.service.send", fake)

            with client.app.state.session_factory() as session:
                queue_event(session, "available", "T", "B")
                # Ensure our job has the earliest run_at so it's claimed first
                job = session.query(Job).filter_by(name=SEND_JOB).order_by(Job.id.desc()).first()
                job.run_at = datetime(2020, 1, 1, tzinfo=UTC)
                session.commit()

            # Clear all other jobs so only our send_notification job is claimed
            with client.app.state.session_factory() as session:
                session.query(Job).filter(Job.name != SEND_JOB).delete()
                session.commit()

            # Run the job through the runner
            client.app.state.job_runner.run_once()

            # Verify: PENDING with attempts=1 (retry scheduled)
            with client.app.state.session_factory() as session:
                job = session.query(Job).filter_by(name=SEND_JOB).first()
                assert job is not None
                assert job.status == JobStatus.PENDING
                assert job.attempts == 1
                assert "HTTP 500" in job.last_error
                # Secret URL must NOT appear in the error
                assert webhook_url not in job.last_error
                # Verify the real sender was called through deliver
                assert len(fake_calls) == 1


# ── POST /channels/{id}/test route tests ──────────────────────────────────

class TestTestChannelRoute:
    def test_200_ok_with_success(self, settings, tmp_path):
        transport, recorded = _make_recorded_transport()
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            # Use the app's own secret_box to encrypt secrets
            sb = app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Test Ch",
                    enabled=True,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(sb, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
                )

            resp = client.post(f"/api/v1/notifications/channels/{ch.id}/test")
            assert resp.status_code == 200
            assert resp.json() == {"ok": True}
            assert len(recorded) == 1
            data = json.loads(recorded[0].content)
            assert data["embeds"][0]["title"] == "Test notification"

    def test_502_on_send_failure(self, settings, tmp_path):
        def failing_handler(request):
            return httpx.Response(500)

        transport = httpx.MockTransport(failing_handler)
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            sb = app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Fail Ch",
                    enabled=True,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(sb, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
                )

            resp = client.post(f"/api/v1/notifications/channels/{ch.id}/test")
            assert resp.status_code == 502
            assert "HTTP 500" in resp.json()["detail"]

    def test_404_on_missing_channel(self, settings):
        app = _make_app(settings)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")
            resp = client.post("/api/v1/notifications/channels/9999/test")
            assert resp.status_code == 404

    def test_403_for_manager(self, settings, tmp_path):
        transport, _ = _make_recorded_transport()
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            # Create a manager user
            with client.app.state.session_factory() as session:
                try:
                    create_user(session, "manager", Role.MANAGER, password="password")
                except UserExistsError:
                    pass
                session.commit()
            _login(client, "manager", "password")

            sb = app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Test",
                    enabled=True,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(sb, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
                )

            resp = client.post(f"/api/v1/notifications/channels/{ch.id}/test")
            assert resp.status_code == 403

    def test_works_on_disabled_channel(self, settings, tmp_path):
        transport, recorded = _make_recorded_transport()
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            sb = app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Disabled Test",
                    enabled=False,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(sb, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
                )

            resp = client.post(f"/api/v1/notifications/channels/{ch.id}/test")
            assert resp.status_code == 200
            assert resp.json() == {"ok": True}
            # Test should still send even though disabled
            assert len(recorded) == 1

    def test_502_on_corrupt_secrets(self, settings, tmp_path):
        """Corrupt secrets_encrypted → /test returns 502 with detail."""
        transport, _ = _make_recorded_transport()
        app = _make_app(settings, transport=transport)

        with TestClient(app) as client:
            _add_admin_user(client, "admin", "password")
            _login(client, "admin", "password")

            sb = app.state.secret_box
            with client.app.state.session_factory() as session:
                ch = _add_channel(
                    session,
                    type="discord",
                    name="Corrupt",
                    enabled=True,
                    events=["available"],
                    settings={},
                    secrets_encrypted=_encrypt_secrets(sb, {"webhook_url": "https://discord.com/api/webhooks/1/2"}),
                )
                # Corrupt the encrypted secrets
                ch.secrets_encrypted = "GARBAGE_DATA_NOT_ENCRYPTED"
                session.commit()
                ch_id = ch.id

            resp = client.post(f"/api/v1/notifications/channels/{ch_id}/test")
            assert resp.status_code == 502
            assert "Channel secrets could not be read" in resp.json()["detail"]
