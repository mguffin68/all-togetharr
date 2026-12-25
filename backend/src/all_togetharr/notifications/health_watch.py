"""Watch health checks and notify about newly failing ones.

``run_checks`` only returns failing checks.  A periodic job records the
current set of failing check keys, and queues a ``health_issue``
notification for every key that is new compared to the previous run.
"""

import json
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from all_togetharr.notifications.service import queue_event
from all_togetharr.platform.health import HealthCheck, run_checks
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import SettingsStore

SETTING_KEY = "notifications.health_failing"
EVENT = "health_issue"


def check_key(check: HealthCheck) -> str:
    """Stable key for a failing check."""
    return f"{check.source}|{check.message}"


def _previous_keys(store: SettingsStore) -> list[str] | None:
    """Return the saved keys, or ``None`` when there is no baseline yet."""
    raw: Any = store.get(SETTING_KEY)
    if raw is None:
        return None
    try:
        keys = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(keys, list):
        return None
    return [str(key) for key in keys]


def format_body(check: HealthCheck) -> str:
    return (
        f"Source: {check.source}\n"
        f"Level: {check.level}\n"
        f"{check.message}\n"
        f"Fix: {check.fix}"
    )


def watch_health(
    db: Session,
    *,
    secret_box: SecretBox,
    run: Callable[..., list[HealthCheck]] | None = None,
    definition_exists: Callable[[str], bool] | None = None,
    flaresolverr_reachable: Callable[[str], bool] | None = None,
    definitions_updated_at: Callable[[], datetime | None] | None = None,
) -> int:
    """Queue ``health_issue`` events for newly failing checks.

    The first run only records a baseline; nothing is queued.  Returns the
    number of new issues found.  Does NOT commit.

    ``run`` defaults to the module-level ``run_checks`` (looked up at call
    time so tests can monkeypatch it), and the three opt-in callables
    ``definition_exists``, ``flaresolverr_reachable`` and
    ``definitions_updated_at`` are forwarded to it; leaving one ``None``
    keeps that check group off.
    """
    if run is None:
        run = run_checks
    store = SettingsStore(db, secret_box)
    checks = run(
        db,
        definition_exists=definition_exists,
        flaresolverr_reachable=flaresolverr_reachable,
        definitions_updated_at=definitions_updated_at,
    )
    previous = _previous_keys(store)

    new_issues = 0
    if previous is not None:
        seen = set(previous)
        for check in checks:
            key = check_key(check)
            if key in seen:
                continue
            seen.add(key)
            queue_event(
                db,
                EVENT,
                f"Health issue: {check.message}",
                format_body(check),
            )
            new_issues += 1

    store.set(SETTING_KEY, json.dumps([check_key(check) for check in checks]))
    return new_issues
