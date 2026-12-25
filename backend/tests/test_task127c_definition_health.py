"""Task 127c: stale indexer definition health check."""

from datetime import UTC, datetime, timedelta

import pytest

from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import clear_cache, run_checks

PASSWORD = "correct horse battery"
HEALTH_URL = "/api/v1/health/checks"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
NEVER_MESSAGE = "Indexer definitions have never been downloaded."
FIX = (
    "Check that the server can reach indexers.prowlarr.com, then refresh "
    "the definitions in Settings > Indexers."
)


@pytest.fixture(autouse=True)
def _clear_health_cache():
    clear_cache()
    yield
    clear_cache()


def login_as(client, role, name="Viewer"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def for_source(checks, source):
    return [c for c in checks if c.source == source]


def checks_for(session, updated_at):
    return for_source(
        run_checks(session, now=NOW, definitions_updated_at=updated_at),
        "definition_updates",
    )


def test_never_downloaded_warns_with_exact_text(session):
    checks = checks_for(session, lambda: None)

    assert len(checks) == 1
    assert checks[0].level == "warning"
    assert checks[0].message == NEVER_MESSAGE
    assert checks[0].fix == FIX


def test_eight_days_old_warns(session):
    checks = checks_for(session, lambda: NOW - timedelta(days=8))

    assert len(checks) == 1
    assert checks[0].message == "Indexer definitions were last updated 8 days ago."
    assert checks[0].fix == FIX


def test_seven_day_boundary_is_strict(session):
    assert checks_for(session, lambda: NOW - timedelta(days=7)) == []

    checks = checks_for(session, lambda: NOW - timedelta(days=7, seconds=1))

    assert len(checks) == 1
    assert checks[0].message == "Indexer definitions were last updated 7 days ago."


def test_naive_datetime_is_treated_as_utc(session):
    naive = (NOW - timedelta(days=10)).replace(tzinfo=None)

    checks = checks_for(session, lambda: naive)

    assert len(checks) == 1
    assert checks[0].message == "Indexer definitions were last updated 10 days ago."


def test_group_is_absent_without_the_callable(session):
    assert for_source(run_checks(session, now=NOW), "definition_updates") == []


def test_updated_at_failure_becomes_error_check(session):
    def updated_at():
        raise OSError("disk gone")

    checks = checks_for(session, updated_at)

    assert len(checks) == 1
    assert checks[0].source == "definition_updates"
    assert checks[0].level == "error"
    assert checks[0].message == "Health check failed: OSError"
