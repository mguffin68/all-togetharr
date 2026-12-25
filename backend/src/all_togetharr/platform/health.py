"""Health checks for the platform."""

import json
import logging
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import RootFolder
from all_togetharr.downloads.models import DownloadClient, RemotePathMapping
from all_togetharr.indexers.models import Indexer
from all_togetharr.media_server.servers import server_name
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.settings_store import Setting

logger = logging.getLogger("all_togetharr.platform.health")

CACHE_TTL_SECONDS = 60
DEFINITIONS_STALE_DAYS = 7


@dataclass(frozen=True)
class HealthCheck:
    source: str
    level: str
    message: str
    fix: str
    todo: bool = False

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "level": self.level,
            "message": self.message,
            "fix": self.fix,
            "todo": self.todo,
        }


@dataclass(frozen=True)
class Skipped:
    status: str
    detail: str


@dataclass(frozen=True)
class CheckStatus:
    source: str
    name: str
    description: str
    status: str
    detail: str | None
    problems: list[HealthCheck]


@dataclass(frozen=True)
class HealthReport:
    problems: list[HealthCheck]
    checks: list[CheckStatus]


CHECK_DEFINITIONS: tuple[tuple[str, str, str], ...] = (
    (
        "indexers",
        "Indexers",
        "Checks that at least one is enabled and that none was paused or failing "
        "at its last contact.",
    ),
    (
        "download_client",
        "Download client",
        "Checks that one is set up and enabled, and that the last contact with it worked.",
    ),
    (
        "root_folders",
        "Root folders",
        "Checks that at least one is set, and that each one exists, can be written to "
        "and has at least 10% free space.",
    ),
    (
        "hardlinks",
        "Hardlinks",
        "Checks that downloads and library folders are on the same filesystem.",
    ),
    (
        "media_server",
        "Media server",
        "Checks that the last contact with the active server worked.",
    ),
    (
        "tmdb",
        "TMDB",
        "Checks that an API key is saved. The key itself isn't tested.",
    ),
    (
        "requests",
        "Requests",
        "Checks that a quality profile and a root folder are chosen for movies and "
        "for series.",
    ),
    (
        "indexer_definitions",
        "Indexer definitions",
        "Checks that each enabled Cardigann indexer has its definition file.",
    ),
    (
        "flaresolverr",
        "FlareSolverr",
        "Checks that it can be reached at its saved address.",
    ),
    (
        "definition_updates",
        "Definition updates",
        "Checks that indexer definitions were downloaded in the last 7 days.",
    ),
)


def _check_indexers(db: Session, now: datetime) -> list[HealthCheck] | Skipped:
    checks: list[HealthCheck] = []
    indexers = db.query(Indexer).all()
    enabled = [i for i in indexers if i.enabled]
    if not enabled:
        checks.append(HealthCheck(
            "indexers",
            "warning",
            "No indexers are enabled.",
            "Add or enable an indexer in Settings > Indexers.",
            todo=True,
        ))
        return checks

    unavailable = 0
    for indexer in enabled:
        du = indexer.disabled_until
        if du is not None:
            if du.tzinfo is None:
                du = du.replace(tzinfo=UTC)
            if du > now:
                checks.append(HealthCheck(
                    "indexers",
                    "warning",
                    f"Indexer {indexer.name} is paused after repeated failures "
                    f"until {du.isoformat()}.",
                    "Check the indexer in Settings > Indexers.",
                ))
                unavailable += 1
                continue
        if indexer.consecutive_failures > 0:
            checks.append(HealthCheck(
                "indexers",
                "warning",
                f"Indexer {indexer.name} is failing ({indexer.last_error_kind}).",
                "Check the indexer in Settings > Indexers.",
            ))
            unavailable += 1

    if unavailable == len(enabled):
        checks.append(HealthCheck(
            "indexers",
            "error",
            "All indexers are unavailable.",
            "Check the indexers in Settings > Indexers.",
        ))
    if checks:
        return checks
    never_contacted = sum(1 for indexer in enabled if indexer.last_success_at is None)
    if never_contacted:
        return Skipped(
            "not_checked",
            f"{never_contacted} of {len(enabled)} enabled indexers haven't been "
            "contacted yet.",
        )
    return []


def _check_download_client(db: Session) -> list[HealthCheck] | Skipped:
    config = db.query(DownloadClient).first()
    if config is None or not config.enabled:
        return [HealthCheck(
            "download_client",
            "warning",
            "No download client is configured.",
            "Add or enable a download client in Settings > Download client.",
            todo=True,
        )]
    if config.consecutive_failures > 0:
        return [HealthCheck(
            "download_client",
            "error",
            f"The download client is unreachable ({config.last_error_kind}).",
            "Check that the download client is running and that the "
            "URL/credentials in Settings > Download client are correct.",
        )]
    if config.last_success_at is None:
        return Skipped("not_checked", "There has been no contact with it yet.")
    return []


def _check_root_folders(
    db: Session,
    *,
    isdir: Callable[[str], bool],
    access: Callable[[str, int], bool],
    disk_usage: Callable[[str], Any],
) -> list[HealthCheck]:
    checks: list[HealthCheck] = []
    folders = db.query(RootFolder).order_by(RootFolder.id.asc()).all()
    if not folders:
        checks.append(HealthCheck(
            "root_folders",
            "warning",
            "No root folder is set.",
            "Add a root folder in Settings > Media > Root folders.",
            todo=True,
        ))
        return checks

    for folder in folders:
        if not isdir(folder.path):
            checks.append(HealthCheck(
                "root_folders",
                "error",
                f"Root folder {folder.path} is missing.",
                "Create the folder on disk or remove it in Settings > Media > Root folders.",
            ))
            continue
        if not access(folder.path, os.W_OK):
            checks.append(HealthCheck(
                "root_folders",
                "error",
                f"Root folder {folder.path} is not writable.",
                "Make the folder writable or choose another root folder.",
            ))
            continue
        usage = disk_usage(folder.path)
        if usage.free < 0.10 * usage.total:
            checks.append(HealthCheck(
                "root_folders",
                "warning",
                f"Root folder {folder.path} has less than 10% free space.",
                "Free up space on the disk or add another root folder.",
            ))
    return checks


def _check_hardlinks(
    db: Session,
    *,
    stat: Callable[[str], Any],
    isdir: Callable[[str], bool],
) -> list[HealthCheck] | Skipped:
    mappings = db.query(RemotePathMapping).all()
    if not mappings:
        return Skipped("not_needed", "No path mapping is set.")

    folders = db.query(RootFolder).order_by(RootFolder.id.asc()).all()
    if not folders:
        return Skipped("not_set_up", "No root folder is set.")

    checks: list[HealthCheck] = []
    skipped = False
    for mapping in mappings:
        if not isdir(mapping.local_path):
            skipped = True
            continue
        for folder in folders:
            if not isdir(folder.path):
                skipped = True
                continue
            try:
                local_dev = stat(mapping.local_path).st_dev
                root_dev = stat(folder.path).st_dev
            except OSError:
                skipped = True
                continue
            if local_dev != root_dev:
                checks.append(HealthCheck(
                    "hardlinks",
                    "warning",
                    f"{mapping.local_path} and {folder.path} are on different "
                    "filesystems, so imports will be copied instead of hardlinked.",
                    "Put downloads and the library on the same filesystem/volume.",
                ))
    if checks:
        return checks
    if skipped:
        return Skipped(
            "not_checked",
            "Some folders couldn't be read, so they weren't compared.",
        )
    return []


def _check_media_server(db: Session) -> list[HealthCheck] | Skipped:
    config = get_media_server_config(db)
    if config is None or not config.enabled:
        return Skipped("not_set_up", "No media server is turned on.")
    if config.consecutive_failures > 0:
        name = server_name(config.kind)
        return [HealthCheck(
            "media_server",
            "warning",
            f"{name} is unreachable ({config.last_error_kind}).",
            f"Check that {name} is running and that the URL/API key in "
            "Settings > Media Server are correct.",
        )]
    if config.last_success_at is None:
        return Skipped("not_checked", "There has been no contact with it yet.")
    return []


def _check_tmdb(db: Session) -> list[HealthCheck]:
    row = db.get(Setting, "tmdb.api_key")
    if row is None:
        return [HealthCheck(
            "tmdb",
            "error",
            "No TMDB API key is set, so adding and matching movies won't work.",
            "Add your TMDB API key in Settings > Media > TMDB.",
            todo=True,
        )]
    return []


def _check_requests(db: Session) -> list[HealthCheck] | Skipped:
    from all_togetharr.decisions.models import QualityProfile
    from all_togetharr.platform.auth.models import User

    requester = db.scalar(
        select(User.id).where(User.role == Role.REQUESTER).limit(1)
    )
    if requester is None:
        return Skipped("not_needed", "Nobody has the Requester role.")

    def _setting_id(key: str) -> int | None:
        row = db.get(Setting, key)
        return json.loads(row.value) if row is not None else None

    def _ready(kind: str) -> bool:
        profile_id = _setting_id(f"requests.{kind}_quality_profile_id")
        folder_id = _setting_id(f"requests.{kind}_root_folder_id")
        return (
            profile_id is not None
            and folder_id is not None
            and db.get(QualityProfile, profile_id) is not None
            and db.get(RootFolder, folder_id) is not None
        )

    if not _ready("movie") or not _ready("series"):
        return [HealthCheck(
            "requests",
            "warning",
            "Requests aren't set up, so requesters can't request titles.",
            "Choose the request defaults in Settings > Requests.",
            todo=True,
        )]
    return []


def definition_file_exists(config_dir: Path) -> Callable[[str], bool]:
    """Build a predicate for Cardigann definition files under ``config_dir``."""

    def exists(file: str) -> bool:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", file):
            return False
        for folder in ("custom", "11"):
            if (config_dir / "definitions" / folder / f"{file}.yml").is_file():
                return True
        return False

    return exists


def flaresolverr_ping(url: str, *, timeout: float = 3.0) -> bool:
    """Any HTTP response means the URL is reachable; transport errors do not."""
    try:
        httpx.get(url, timeout=timeout)
    except httpx.HTTPError:
        return False
    return True


def _check_cardigann(
    db: Session,
    *,
    definition_exists: Callable[[str], bool],
) -> list[HealthCheck] | Skipped:
    checks: list[HealthCheck] = []
    enabled = [
        indexer
        for indexer in db.query(Indexer).all()
        if indexer.kind == "cardigann" and indexer.enabled
    ]
    if not enabled:
        return Skipped("not_needed", "No enabled indexer uses a definition file.")
    for indexer in enabled:
        file = indexer.definition_file or ""
        if definition_exists(file):
            continue
        checks.append(HealthCheck(
            "indexer_definitions",
            "warning",
            f"Indexer {indexer.name} uses definition {file}, which is missing.",
            "Pick the definition again or remove the indexer in Settings > Indexers.",
        ))
    return checks


def _check_flaresolverr(
    db: Session,
    *,
    reachable: Callable[[str], bool],
) -> list[HealthCheck] | Skipped:
    missing = Skipped("not_set_up", "No FlareSolverr address is saved.")
    row = db.get(Setting, "indexers.flaresolverr_url")
    if row is None or not row.value:
        return missing
    url = json.loads(row.value)
    if not isinstance(url, str) or not url.strip():
        return missing
    if reachable(url):
        return []
    return [HealthCheck(
        "flaresolverr",
        "warning",
        "FlareSolverr can't be reached.",
        "Check that FlareSolverr is running and that its URL in "
        "Settings > Indexers is correct.",
    )]


def _check_definition_updates(
    now: datetime,
    *,
    updated_at: Callable[[], datetime | None],
) -> list[HealthCheck]:
    fix = (
        "Check that the server can reach indexers.prowlarr.com, then refresh "
        "the definitions in Settings > Indexers."
    )
    last = updated_at()
    if last is None:
        return [HealthCheck(
            "definition_updates",
            "warning",
            "Indexer definitions have never been downloaded.",
            fix,
        )]
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    age = now - last
    if age > timedelta(days=DEFINITIONS_STALE_DAYS):
        return [HealthCheck(
            "definition_updates",
            "warning",
            f"Indexer definitions were last updated {age.days} days ago.",
            fix,
        )]
    return []


def _level_rank(check: HealthCheck) -> int:
    return 0 if check.level == "error" else 1


def _check_result_status(result: list[HealthCheck] | Skipped) -> tuple[str, str | None]:
    if isinstance(result, Skipped):
        return result.status, result.detail
    if not result:
        return "passed", None
    status = "error" if any(check.level == "error" for check in result) else "warning"
    return status, None


def _status_rank(status: str) -> int:
    if status == "error":
        return 0
    if status == "warning":
        return 1
    if status == "passed":
        return 2
    return 3


def run_report(
    db: Session,
    *,
    now: datetime | None = None,
    stat: Callable[[str], Any] = os.stat,
    disk_usage: Callable[[str], Any] = shutil.disk_usage,
    access: Callable[[str, int], bool] = os.access,
    isdir: Callable[[str], bool] = os.path.isdir,
    definition_exists: Callable[[str], bool] | None = None,
    flaresolverr_reachable: Callable[[str], bool] | None = None,
    definitions_updated_at: Callable[[], datetime | None] | None = None,
) -> HealthReport:
    now = now or datetime.now(UTC)
    groups: dict[str, Callable[[], list[HealthCheck] | Skipped]] = {
        "indexers": lambda: _check_indexers(db, now),
        "download_client": lambda: _check_download_client(db),
        "root_folders": lambda: _check_root_folders(
            db, isdir=isdir, access=access, disk_usage=disk_usage,
        ),
        "hardlinks": lambda: _check_hardlinks(db, stat=stat, isdir=isdir),
        "media_server": lambda: _check_media_server(db),
        "tmdb": lambda: _check_tmdb(db),
        "requests": lambda: _check_requests(db),
        "indexer_definitions": (
            (lambda: Skipped("not_checked", "This check wasn't run."))
            if definition_exists is None
            else (lambda: _check_cardigann(db, definition_exists=definition_exists))
        ),
        "flaresolverr": (
            (lambda: Skipped("not_checked", "This check wasn't run."))
            if flaresolverr_reachable is None
            else (lambda: _check_flaresolverr(db, reachable=flaresolverr_reachable))
        ),
        "definition_updates": (
            (lambda: Skipped("not_needed", "Downloading definitions is turned off."))
            if definitions_updated_at is None
            else (lambda: _check_definition_updates(
                now, updated_at=definitions_updated_at
            ))
        ),
    }
    problems: list[HealthCheck] = []
    outcomes: dict[str, tuple[str, str | None]] = {}
    for source, _name, _description in CHECK_DEFINITIONS:
        try:
            result = groups[source]()
        except Exception as exc:
            logger.exception("Health check group %s failed", source)
            problem = HealthCheck(
                source,
                "error",
                f"Health check failed: {type(exc).__name__}",
                "See the logs.",
            )
            problems.append(problem)
            outcomes[source] = ("error", None)
            continue
        if isinstance(result, list):
            problems.extend(result)
        outcomes[source] = _check_result_status(result)

    problems.sort(key=lambda c: (_level_rank(c), c.source, c.message))
    order = {source: index for index, (source, _name, _description) in enumerate(CHECK_DEFINITIONS)}
    checks = [
        CheckStatus(
            source=source,
            name=name,
            description=description,
            status=outcomes[source][0],
            detail=outcomes[source][1],
            problems=[problem for problem in problems if problem.source == source],
        )
        for source, name, description in CHECK_DEFINITIONS
    ]
    checks.sort(key=lambda check: (_status_rank(check.status), order[check.source]))
    return HealthReport(problems=problems, checks=checks)


def run_checks(
    db: Session,
    *,
    now: datetime | None = None,
    stat: Callable[[str], Any] = os.stat,
    disk_usage: Callable[[str], Any] = shutil.disk_usage,
    access: Callable[[str, int], bool] = os.access,
    isdir: Callable[[str], bool] = os.path.isdir,
    definition_exists: Callable[[str], bool] | None = None,
    flaresolverr_reachable: Callable[[str], bool] | None = None,
    definitions_updated_at: Callable[[], datetime | None] | None = None,
) -> list[HealthCheck]:
    return run_report(
        db,
        now=now,
        stat=stat,
        disk_usage=disk_usage,
        access=access,
        isdir=isdir,
        definition_exists=definition_exists,
        flaresolverr_reachable=flaresolverr_reachable,
        definitions_updated_at=definitions_updated_at,
    ).problems


_cache: dict[str, Any] = {"monotonic": None, "iso": None, "checks": None}


def get_report(
    db: Session,
    *,
    now: datetime | None = None,
    **kwargs: Any,
) -> HealthReport:
    ts = time.monotonic()
    if _cache["monotonic"] is not None and ts - _cache["monotonic"] < CACHE_TTL_SECONDS:
        return _cache["checks"]
    now = now or datetime.now(UTC)
    report = run_report(db, now=now, **kwargs)
    _cache["monotonic"] = ts
    _cache["iso"] = now.isoformat()
    _cache["checks"] = report
    return report


def last_checked_at() -> str | None:
    return _cache["iso"]


def clear_cache() -> None:
    _cache["monotonic"] = None
    _cache["iso"] = None
    _cache["checks"] = None


HealthCheckStatus = Literal[
    "error", "warning", "passed", "not_set_up", "not_needed", "not_checked",
]


class HealthCheckItem(BaseModel):
    source: str
    level: str
    message: str
    fix: str
    todo: bool = False


class HealthCheckEntry(BaseModel):
    source: str
    name: str
    description: str
    status: HealthCheckStatus
    detail: str | None
    problems: list[HealthCheckItem]


class HealthChecksResponse(BaseModel):
    items: list[HealthCheckItem]
    checks: list[HealthCheckEntry]
    checked_at: str


router = APIRouter(prefix="/api/v1/health", tags=["health"])


@router.get(
    "/checks",
    response_model=HealthChecksResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def get_health_checks(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    refresh: bool = False,
):
    if refresh:
        clear_cache()
    store = getattr(request.app.state, "definition_store", None)
    if store is not None:
        definition_exists = store.exists
    else:
        definition_exists = definition_file_exists(request.app.state.settings.config_dir)
    updated_at = (
        store.last_success_at
        if store is not None and request.app.state.settings.definitions_base_url
        else None
    )
    report = get_report(
        db,
        definition_exists=definition_exists,
        flaresolverr_reachable=flaresolverr_ping,
        definitions_updated_at=updated_at,
    )
    return HealthChecksResponse(
        items=[HealthCheckItem(**c.to_dict()) for c in report.problems],
        checks=[
            HealthCheckEntry(
                source=check.source,
                name=check.name,
                description=check.description,
                status=check.status,
                detail=check.detail,
                problems=[
                    HealthCheckItem(**problem.to_dict()) for problem in check.problems
                ],
            )
            for check in report.checks
        ],
        checked_at=last_checked_at() or datetime.now(UTC).isoformat(),
    )
