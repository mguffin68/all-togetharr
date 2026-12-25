"""Task 143: the background JobRunner thread never starts in tests unless a test asks (#105)."""

import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from all_togetharr.main import create_app
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.migrations import run_migrations


def _migrated_engine(settings):
    engine = create_db_engine(settings)
    run_migrations(engine)
    return engine


def test_runner_not_started_by_default(client):
    assert client.app.state.job_runner.is_running is False


def test_inline_test_client_not_started(settings):
    # The pattern the ~30 test files that skip the conftest client fixture use.
    with TestClient(create_app(settings)) as c:
        assert c.app.state.job_runner.is_running is False


@pytest.mark.live_job_runner
def test_marker_keeps_real_start(client):
    assert client.app.state.job_runner.is_running is True


def test_queued_job_stays_pending(client, session):
    job = enqueue(session, "auto_search_title", {"title_id": 999999})
    session.commit()

    # More than two poll intervals: a live runner would have claimed and run it.
    time.sleep(2.5)

    session.expire_all()
    reloaded = session.get(Job, job.id)
    assert reloaded.status == JobStatus.PENDING
    assert reloaded.attempts == 0


def test_recover_still_runs_on_startup(settings):
    # The schema has to exist before the app starts: run_migrations, like task 7 does.
    engine = _migrated_engine(settings)
    with sessionmaker(bind=engine)() as session:
        job = enqueue(session, "auto_search_title", {"title_id": 999999})
        job.status = JobStatus.RUNNING
        job.started_at = datetime.now(UTC)
        session.commit()
        job_id = job.id
    engine.dispose()

    app = create_app(settings)
    # Recover() is not the background thread: it must still run on startup.
    with TestClient(app):
        with app.state.session_factory() as check:
            reloaded = check.get(Job, job_id)
            assert reloaded.status != JobStatus.RUNNING


def test_marker_registered(pytestconfig):
    assert any(line.startswith("live_job_runner") for line in pytestconfig.getini("markers"))
