"""Task 139b (Gitea #98): a job never stays stuck in `running`.

A stale-job watchdog requeues RUNNING jobs older than `stale_after`, and
status writes retry on fresh sessions so a 'database is locked' commit can
never escape run_once or leave a job RUNNING forever.
"""

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.jobs.runner import JobRunner
from all_togetharr.platform.migrations import run_migrations

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture
def session_factory(engine):
    return sessionmaker(bind=engine)


def add_job(session_factory, name="task", run_at=NOW, **kwargs):
    with session_factory() as session:
        job_id = enqueue(session, name, run_at=run_at, **kwargs).id
        session.commit()
    return job_id


def get_job(session_factory, job_id):
    with session_factory() as session:
        return session.get(Job, job_id)


def add_stuck_job(session_factory, name="task", attempts=1, started_at=NOW, **kwargs):
    """A job already RUNNING, started at `started_at` after `attempts` tries."""
    job_id = add_job(session_factory, name, **kwargs)
    with session_factory() as session:
        job = session.get(Job, job_id)
        job.status = JobStatus.RUNNING
        job.attempts = attempts
        job.started_at = started_at
        session.commit()
    return job_id


def locked():
    return OperationalError("UPDATE jobs", {}, sqlite3.OperationalError("database is locked"))


class FlakyFactory:
    """Sessions whose commit() raises 'database is locked' while armed, `fail_left` times."""

    def __init__(self, real):
        self.real = real
        self.armed = False
        self.fail_left = 0

    def __call__(self):
        s = self.real()
        real_commit = s.commit

        def commit():
            if self.armed and self.fail_left > 0:
                self.fail_left -= 1
                raise locked()
            return real_commit()

        s.commit = commit
        return s


def noop(session, payload):
    return None


def test_stale_running_job_is_requeued_and_run(session_factory):
    job_id = add_stuck_job(
        session_factory,
        attempts=1,
        started_at=NOW - timedelta(minutes=11),
        max_attempts=3,
    )
    runner = JobRunner(session_factory, poll_interval=0.01)
    runner.register("task", noop)

    assert runner.run_once(now=NOW) is True

    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.SUCCEEDED
    assert job.attempts == 2


def test_recent_running_job_is_left_alone(session_factory):
    job_id = add_stuck_job(
        session_factory,
        attempts=1,
        started_at=NOW - timedelta(minutes=5),
        max_attempts=3,
    )
    runner = JobRunner(session_factory, poll_interval=0.01)
    runner.register("task", noop)

    runner.run_once(now=NOW)

    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.RUNNING
    assert job.attempts == 1


def test_stale_job_with_no_attempts_left_fails(session_factory):
    job_id = add_stuck_job(
        session_factory,
        attempts=1,
        started_at=NOW - timedelta(minutes=11),
        max_attempts=1,
    )
    runner = JobRunner(session_factory, poll_interval=0.01)
    runner.register("task", noop)

    runner.run_once(now=NOW)

    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.FAILED
    assert job.last_error == "interrupted"
    assert job.finished_at is not None


def test_recurring_job_resumes_after_stuck_run(session_factory):
    job_id = add_stuck_job(
        session_factory,
        name="monitor",
        attempts=1,
        started_at=NOW - timedelta(minutes=11),
        max_attempts=1,
    )
    runner = JobRunner(session_factory, poll_interval=0.01)
    runner.every("monitor", timedelta(seconds=60), max_attempts=1)
    runner.register("monitor", noop)

    runner.run_once(now=NOW)
    runner.run_once(now=NOW + timedelta(minutes=2))

    stuck = get_job(session_factory, job_id)
    assert stuck.status == JobStatus.FAILED

    with session_factory() as session:
        newer = (
            session.query(Job)
            .filter(Job.name == "monitor")
            .filter(Job.id != job_id)
            .all()
        )
    assert len(newer) == 1
    assert newer[0].status == JobStatus.SUCCEEDED


def test_failure_write_retries_on_a_fresh_session(session_factory):
    flaky = FlakyFactory(session_factory)
    job_id = add_job(session_factory, max_attempts=3)

    def handler(session, payload):
        flaky.armed = True
        flaky.fail_left = 1  # only the failure-write commit fails once
        raise RuntimeError("boom")

    runner = JobRunner(flaky, poll_interval=0.01, status_retry_delays=(0, 0, 0))
    runner.register("task", handler)

    assert runner.run_once(now=NOW) is True

    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.PENDING
    assert job.last_error == "RuntimeError: boom"
    assert job.run_at > NOW


def test_all_status_writes_failing_does_not_raise_and_watchdog_recovers(session_factory):
    flaky = FlakyFactory(session_factory)
    job_id = add_job(session_factory, max_attempts=3)
    calls = {"n": 0}

    def handler(session, payload):
        calls["n"] += 1
        flaky.armed = True
        flaky.fail_left = 100 if calls["n"] == 1 else 0
        raise RuntimeError("boom")

    runner = JobRunner(flaky, poll_interval=0.01, status_retry_delays=(0, 0, 0))
    runner.register("task", handler)

    assert runner.run_once(now=NOW) is True
    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.RUNNING

    # Disarm and run again 11 minutes later: the watchdog requeues the
    # stuck row and the job runs (and this time completes its failure write).
    flaky.armed = False
    flaky.fail_left = 0
    runner.run_once(now=NOW + timedelta(minutes=11))

    job = get_job(session_factory, job_id)
    assert job.status != JobStatus.RUNNING
    assert job.attempts == 2


def test_failed_success_commit_rolls_back_and_retries(session_factory):
    flaky = FlakyFactory(session_factory)
    job_id = add_job(session_factory, max_attempts=3)

    def handler(session, payload):
        enqueue(session, "marker", run_at=NOW + timedelta(days=1))
        flaky.armed = True
        flaky.fail_left = 1  # the success commit fails once
        return None

    runner = JobRunner(flaky, poll_interval=0.01, status_retry_delays=(0, 0, 0))
    runner.register("task", handler)

    assert runner.run_once(now=NOW) is True

    job = get_job(session_factory, job_id)
    assert job.status == JobStatus.PENDING
    assert job.status != JobStatus.SUCCEEDED
    assert job.status != JobStatus.RUNNING
    assert "database is locked" in job.last_error

    with session_factory() as session:
        assert session.query(Job).filter(Job.name == "marker").count() == 0


def test_logs_requeue_warning(session_factory, caplog):
    add_stuck_job(
        session_factory,
        attempts=1,
        started_at=NOW - timedelta(minutes=11),
        max_attempts=3,
    )
    runner = JobRunner(session_factory, poll_interval=0.01)
    runner.register("task", noop)

    caplog.set_level("WARNING")
    runner.run_once(now=NOW)

    assert "Requeued 1 stale running job(s)" in caplog.text
