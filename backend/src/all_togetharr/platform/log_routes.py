"""Admin log ring-buffer API."""

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.logging import get_log_buffer

router = APIRouter(prefix="/api/v1/logs", tags=["logs"])

_LEVEL_VALUES = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}


@router.get("", dependencies=[Depends(require_role(Role.ADMIN))])
def get_logs(
    component: Annotated[str | None, Query()] = None,
    level: Annotated[
        str | None,
        Query(pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 200,
):
    """Return the newest in-memory log entries, filtered by component and level."""
    buffer = get_log_buffer()
    min_level = _LEVEL_VALUES.get(level) if level else None

    entries = []
    for entry in reversed(buffer.records()):
        if component is not None and entry["component"] != component:
            continue
        if min_level is not None and _LEVEL_VALUES[entry["level"]] < min_level:
            continue
        entries.append(entry)
        if len(entries) >= limit:
            break

    return {"components": buffer.components, "entries": entries}
