"""Tests for the opt-in health checks forwarded by ``watch_health`` (task 162a)."""

import json
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from all_togetharr.indexers.models import Indexer
from all_togetharr.notifications.health_watch import SETTING_KEY, watch_health
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.service import SEND_JOB
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import SettingsStore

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


# ── Helpers ──────────────────────────────────────────────────────────────

def _add_channel(session: Session, **kwargs) -> NotificationChannel:
    ch = NotificationChannel(**kwargs)
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _jobs(session: Session) -> list[Job]:
    session.expire_all()
    return list(session.execute(select(Job)).scalars().all())


def _channel(db_session: Session) -> None:
    _add_channel(
        db_session,
        type="ntfy",
        name="alerts",
        enabled=True,
        events=["health_issue"],
        settings={"topic": "t"},
    )


def _add_cardigann_indexer(db_session: Session) -> None:
    db_session.add(Indexer(
        kind="cardigann",
        name="tracker",
        definition_file="tracker.yml",
        settings_encrypted="encrypted",
        url="https://tracker.test/",
        enabled=True,
        categories=[2000],
    ))
    db_session.commit()


def _add_flaresolverr_url(db_session: Session, secret_box: SecretBox) -> None:
    SettingsStore(db_session, secret_box).set(
        "indexers.flaresolverr_url", "http://flaresolverr:8191",
    )
    db_session.commit()


def _health_jobs(session: Session) -> list[Job]:
    return [job for job in _jobs(session) if job.name == SEND_JOB]


def _saved_keys(session: Session, secret_box: SecretBox) -> list[str]:
    return json.loads(SettingsStore(session, secret_box).get(SETTING_KEY))


# ── Tests ────────────────────────────────────────────────────────────────

def test_missing_definition_queues_once(db_session, secret_box):
    _channel(db_session)
    _add_cardigann_indexer(db_session)

    # Run 1: no callables, so the definition check is off (baseline only).
    assert watch_health(db_session, secret_box=secret_box) == 0
    assert _health_jobs(db_session) == []

    # Run 2: the definition is missing, so it is a new issue.
    count = watch_health(
        db_session, secret_box=secret_box, definition_exists=lambda f: False,
    )
    assert count == 1
    jobs = _health_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["title"] == (
        "Health issue: Indexer tracker uses definition tracker.yml, which is missing."
    )
    assert jobs[0].payload["event"] == "health_issue"
    assert "indexer_definitions|Indexer tracker uses definition tracker.yml, " \
           "which is missing." in _saved_keys(db_session, secret_box)

    # Run 3: the same failure is not new again.
    assert watch_health(
        db_session, secret_box=secret_box, definition_exists=lambda f: False,
    ) == 0
    assert len(_health_jobs(db_session)) == 1


def test_flaresolverr_unreachable_queues_once(db_session, secret_box):
    _channel(db_session)
    _add_flaresolverr_url(db_session, secret_box)

    seen: list[str] = []

    def reachable(url: str) -> bool:
        seen.append(url)
        return False

    assert watch_health(db_session, secret_box=secret_box) == 0
    assert _health_jobs(db_session) == []

    count = watch_health(
        db_session, secret_box=secret_box, flaresolverr_reachable=reachable,
    )
    assert count == 1
    jobs = _health_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["title"] == "Health issue: FlareSolverr can't be reached."
    # The configured URL is handed to the callable.
    assert seen[-1] == "http://flaresolverr:8191"

    assert watch_health(
        db_session, secret_box=secret_box, flaresolverr_reachable=reachable,
    ) == 0
    assert len(_health_jobs(db_session)) == 1


def test_definitions_never_downloaded_queues_once(db_session, secret_box):
    _channel(db_session)

    assert watch_health(db_session, secret_box=secret_box) == 0
    assert _health_jobs(db_session) == []

    count = watch_health(
        db_session, secret_box=secret_box, definitions_updated_at=lambda: None,
    )
    assert count == 1
    jobs = _health_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["title"] == (
        "Health issue: Indexer definitions have never been downloaded."
    )

    assert watch_health(
        db_session, secret_box=secret_box, definitions_updated_at=lambda: None,
    ) == 0
    assert len(_health_jobs(db_session)) == 1


def test_callables_off_by_default(db_session, secret_box):
    _channel(db_session)
    _add_cardigann_indexer(db_session)
    _add_flaresolverr_url(db_session, secret_box)

    assert watch_health(db_session, secret_box=secret_box) == 0
    assert watch_health(db_session, secret_box=secret_box) == 0

    assert _health_jobs(db_session) == []
    keys = _saved_keys(db_session, secret_box)
    assert not [key for key in keys if key.startswith("indexer_definitions|")]
    assert not [key for key in keys if key.startswith("flaresolverr|")]
    assert not [key for key in keys if key.startswith("definition_updates|")]


def test_healthy_callables_queue_nothing(db_session, secret_box):
    _channel(db_session)
    _add_cardigann_indexer(db_session)
    _add_flaresolverr_url(db_session, secret_box)

    assert watch_health(db_session, secret_box=secret_box) == 0

    count = watch_health(
        db_session,
        secret_box=secret_box,
        definition_exists=lambda f: True,
        flaresolverr_reachable=lambda url: True,
        definitions_updated_at=lambda: datetime.now(UTC),
    )
    assert count == 0
    assert _health_jobs(db_session) == []
