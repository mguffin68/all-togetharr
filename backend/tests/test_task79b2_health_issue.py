"""Tests for the health_watch notification job (task 79b2)."""

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from all_togetharr.main import create_app
from all_togetharr.notifications import health_watch as health_watch_module
from all_togetharr.notifications.health_watch import SETTING_KEY, watch_health
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.service import SEND_JOB
from all_togetharr.platform.db import Base
from all_togetharr.platform.health import HealthCheck
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import Setting, SettingsStore

# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture
def db_engine():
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


# ── Helpers ──────────────────────────────────────────────────────────────

CHECK_A = HealthCheck(
    "indexers",
    "warning",
    "No indexers are enabled.",
    "Add or enable an indexer in Settings > Indexers.",
)
CHECK_B = HealthCheck(
    "download_client",
    "error",
    "The download client is unreachable (connection).",
    "Check that the download client is running.",
)
CHECK_C = HealthCheck(
    "hardlinks",
    "warning",
    "Hardlinks are not supported.",
    "Use a filesystem that supports hardlinks.",
)


def _fake_run(checks: list[HealthCheck]):
    def run(db: Session, **kwargs) -> list[HealthCheck]:
        return list(checks)

    return run


def _add_channel(session: Session, **kwargs) -> NotificationChannel:
    ch = NotificationChannel(**kwargs)
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _jobs(session: Session) -> list[Job]:
    session.expire_all()
    return list(session.execute(select(Job)).scalars().all())


def _saved_keys(session: Session, secret_box: SecretBox) -> list[str]:
    store = SettingsStore(session, secret_box)
    return json.loads(store.get(SETTING_KEY))


# ── Tests ────────────────────────────────────────────────────────────────

def test_first_run_saves_baseline_and_queues_nothing(db_session, secret_box):
    _add_channel(
        db_session,
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
        secrets_encrypted=None,
    )

    count = watch_health(
        db_session, secret_box=secret_box, run=_fake_run([CHECK_A, CHECK_B]),
    )

    assert count == 0
    assert _jobs(db_session) == []
    assert _saved_keys(db_session, secret_box) == [
        "indexers|No indexers are enabled.",
        "download_client|The download client is unreachable (connection).",
    ]


def test_second_run_with_same_checks_queues_nothing(db_session, secret_box):
    _add_channel(
        db_session,
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
    )
    run = _fake_run([CHECK_A, CHECK_B])

    watch_health(db_session, secret_box=secret_box, run=run)
    count = watch_health(db_session, secret_box=secret_box, run=run)

    assert count == 0
    assert _jobs(db_session) == []


def test_new_failing_check_queues_one_job(db_session, secret_box):
    good_channel = _add_channel(
        db_session,
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
    )
    _add_channel(
        db_session,
        type="ntfy",
        name="disabled",
        enabled=False,
        events=["health_issue"],
        settings={"topic": "t"},
    )
    _add_channel(
        db_session,
        type="ntfy",
        name="other-events",
        enabled=True,
        events=["download_failed"],
        settings={"topic": "t"},
    )

    watch_health(db_session, secret_box=secret_box, run=_fake_run([CHECK_A]))
    count = watch_health(
        db_session, secret_box=secret_box, run=_fake_run([CHECK_A, CHECK_B]),
    )

    assert count == 1
    jobs = _jobs(db_session)
    assert len(jobs) == 1
    job = jobs[0]
    assert job.name == SEND_JOB
    assert job.payload == {
        "channel_id": good_channel.id,
        "event": "health_issue",
        "title": "Health issue: The download client is unreachable (connection).",
        "body": (
            "Source: download_client\n"
            "Level: error\n"
            "The download client is unreachable (connection).\n"
            "Fix: Check that the download client is running."
        ),
    }


def test_recovery_then_failure_again_alerts_again(db_session, secret_box):
    _add_channel(
        db_session,
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
    )

    watch_health(db_session, secret_box=secret_box, run=_fake_run([CHECK_A]))
    assert _jobs(db_session) == []

    # Recovery: check A is gone, so nothing new and the baseline is empty.
    assert watch_health(db_session, secret_box=secret_box, run=_fake_run([])) == 0
    assert _jobs(db_session) == []
    assert _saved_keys(db_session, secret_box) == []

    # Fails again: this is a new issue.
    assert watch_health(db_session, secret_box=secret_box, run=_fake_run([CHECK_A])) == 1
    jobs = _jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "health_issue"

    # And only once.
    assert watch_health(db_session, secret_box=secret_box, run=_fake_run([CHECK_A])) == 0
    assert len(_jobs(db_session)) == 1


def test_no_channels_returns_count_but_queues_nothing(db_session, secret_box):
    watch_health(db_session, secret_box=secret_box, run=_fake_run([CHECK_A]))

    count = watch_health(
        db_session, secret_box=secret_box, run=_fake_run([CHECK_A, CHECK_B, CHECK_C]),
    )

    assert count == 2
    assert _jobs(db_session) == []


def test_job_registered_and_scheduled_every_five_minutes(settings):
    app = create_app(settings)
    runner = app.state.job_runner

    assert "health_watch" in runner._handlers
    schedule = runner._schedules["health_watch"]
    assert schedule.interval == timedelta(minutes=5)
    assert schedule.max_attempts == 1


def test_handler_commits_saved_setting(settings, monkeypatch):
    app = create_app(settings)
    monkeypatch.setattr(
        health_watch_module, "run_checks", _fake_run([CHECK_B]),
    )

    with TestClient(app):
        # Stop the real runner first: otherwise its own tick could run
        # health_watch and commit, masking a handler that does not commit.
        app.state.job_runner.stop()
        session = app.state.session_factory()
        try:
            handler = app.state.job_runner._handlers["health_watch"]
            handler(session, {})
        finally:
            session.close()
        secret_box = app.state.secret_box

        fresh = app.state.session_factory()
        try:
            row = fresh.get(Setting, SETTING_KEY)
            assert row is not None
            store = SettingsStore(fresh, secret_box)
            assert json.loads(store.get(SETTING_KEY)) == [
                "download_client|The download client is unreachable (connection)."
            ]
            # First run is only a baseline: no health_issue events queued.
            health_jobs = [j for j in _jobs(fresh) if j.name == SEND_JOB]
            assert health_jobs == []
        finally:
            fresh.close()


def test_setting_definition_is_internal():
    from all_togetharr.platform.settings_store import DEFINITIONS

    definition = DEFINITIONS["notifications.health_failing"]
    assert definition.value_type is str
    assert definition.secret is False
    assert definition.internal is True
    assert definition.default is None
