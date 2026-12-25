"""POST /api/v1/indexers/import/prowlarr: import indexers from an admin's Prowlarr.

Reads the Prowlarr indexer list through the existing planner and either
reports what it would do (dry run, the default) or creates the rows.
"""

import json
import logging
from collections.abc import Callable
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.prowlarr_import import plan_import
from all_togetharr.indexers.routes import (
    DefinitionLoader,
    _validate_settings,
    get_definition_loader,
)
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.secrets import SecretBox

logger = logging.getLogger("all_togetharr.indexers.import_routes")

MAX_IMPORT_ROWS = 1000

router = APIRouter(
    prefix="/api/v1/indexers/import",
    tags=["indexers"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


class ProwlarrImportRequest(BaseModel):
    model_config = ConfigDict(strict=True)

    base_url: str
    api_key: str = Field(min_length=1)
    dry_run: bool = True

    @field_validator("base_url")
    @classmethod
    def _check_base_url(cls, value: str) -> str:
        if not value.startswith("http://") and not value.startswith("https://"):
            raise ValueError("base_url must start with http:// or https://")
        return value


def get_secret_box(request: Request) -> SecretBox:
    return request.app.state.secret_box


def get_prowlarr_fetcher(request: Request) -> Callable[[str, str], httpx.Response]:
    # The key goes in the HEADER, never in the URL.
    return lambda base, key: httpx.get(
        base.strip().rstrip("/") + "/api/v1/indexer",
        headers={"X-Api-Key": key},
        timeout=15.0,
        # httpx does not strip X-Api-Key on a cross-host redirect, so
        # redirects must never be followed here.
        follow_redirects=False,
    )


def _fetch_rows(fetcher, body: ProwlarrImportRequest) -> list[dict]:
    try:
        response = fetcher(body.base_url, body.api_key)
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as exc:
        raise HTTPException(
            502, f"prowlarr: couldn't connect ({type(exc).__name__})"
        ) from None
    if response.status_code == 401:
        raise HTTPException(422, "api_key: Prowlarr rejected the key")
    if response.status_code != 200:
        raise HTTPException(502, f"prowlarr: HTTP {response.status_code}")
    try:
        rows = response.json()
    except (ValueError, UnicodeError):
        raise HTTPException(502, "prowlarr: unexpected response") from None
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise HTTPException(502, "prowlarr: unexpected response")
    try:
        # A lone surrogate (json.loads accepts "\\ud800") parses fine but
        # cannot be encoded as UTF-8, so it would blow up later; reject it
        # at the door, the same way a real reply would be rejected.
        json.dumps(rows, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise HTTPException(502, "prowlarr: unexpected response") from None
    return rows


def _row_validation_detail(planned) -> str | None:
    """Why a planned row fails IndexerBody's own validation, if it does.

    The planner never bounds names or limits, so a hostile reply could
    carry a 201-character name or a 10**30 daily limit, which the
    database would only reject at commit time.
    """
    if not 1 <= len(planned.name) <= 200:
        return "name too long"
    for limit in (planned.query_limit_per_day, planned.grab_limit_per_day):
        if limit is not None and not 1 <= limit <= 2**31 - 1:
            return "limit out of range"
    return None


def _build_cardigann(box: SecretBox, loader: DefinitionLoader, planned):
    definition = loader(planned.definition_file)
    values, secret_names = _validate_settings(definition, planned.settings)
    blob = box.encrypt(
        json.dumps({"values": values, "secret": secret_names}, sort_keys=True)
    )
    privacy = (
        definition.type
        if definition.type in ("public", "semi-private", "private")
        else None
    )
    return Indexer(
        name=planned.name,
        kind="cardigann",
        definition_file=planned.definition_file,
        definition_version="11",
        url=planned.url,
        privacy=privacy,
        settings_encrypted=blob,
        supports_search="search" in (definition.caps.modes or {}),
        supports_rss=True,
        request_delay_seconds=float(definition.request_delay or 0),
        categories=planned.categories,
        priority=planned.priority,
        enabled=planned.enabled,
        query_limit_per_day=planned.query_limit_per_day,
        grab_limit_per_day=planned.grab_limit_per_day,
    )


def _build_torznab(box: SecretBox, planned):
    return Indexer(
        name=planned.name,
        kind="torznab",
        base_url=planned.base_url,
        api_key_encrypted=box.encrypt(planned.api_key),
        categories=planned.categories,
        priority=planned.priority,
        enabled=planned.enabled,
        query_limit_per_day=planned.query_limit_per_day,
        grab_limit_per_day=planned.grab_limit_per_day,
    )


@router.post("/prowlarr")
def import_prowlarr(
    body: ProwlarrImportRequest,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    loader: Annotated[DefinitionLoader, Depends(get_definition_loader)],
    fetcher: Annotated[
        Callable[[str, str], httpx.Response], Depends(get_prowlarr_fetcher)
    ],
    box: Annotated[SecretBox, Depends(get_secret_box)],
):
    rows = _fetch_rows(fetcher, body)
    if len(rows) > MAX_IMPORT_ROWS:
        raise HTTPException(502, "prowlarr: too many indexers")
    existing = db.query(Indexer).all()
    try:
        plan = plan_import(rows, loader, existing)
    except (KeyError, TypeError, ValueError, AttributeError, ArithmeticError):
        # A malformed Prowlarr reply must not become a 500 traceback;
        # nothing has been written yet. ArithmeticError covers the
        # OverflowError from int(Infinity) in the priority clamp.
        raise HTTPException(502, "prowlarr: unexpected response") from None

    unsupported = [
        {"name": item.name, "reason": item.reason, "detail": item.detail}
        for item in plan.unsupported
    ]

    # Apply IndexerBody's bounds before any row is built, so the dry run
    # reports exactly what the real run would refuse to create.
    create_rows = []
    for planned in plan.create:
        detail = _row_validation_detail(planned)
        if detail is None:
            create_rows.append(planned)
        else:
            unsupported.append(
                {"name": planned.name, "reason": "invalid", "detail": detail}
            )

    created_out = []
    if body.dry_run:
        # A dry run only reports; it writes nothing.
        created_out = [
            {"name": p.name, "kind": p.kind, "definition_file": p.definition_file}
            for p in create_rows
        ]
    else:
        for planned in create_rows:
            try:
                if planned.kind == "cardigann":
                    row = _build_cardigann(box, loader, planned)
                else:
                    row = _build_torznab(box, planned)
            except Exception:
                unsupported.append(
                    {
                        "name": planned.name,
                        "reason": "invalid",
                        "detail": "settings rejected",
                    }
                )
                continue
            db.add(row)
            created_out.append(
                {
                    "name": planned.name,
                    "kind": planned.kind,
                    "definition_file": planned.definition_file,
                }
            )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409, "Import conflicts with an existing indexer"
            ) from None
        except (SQLAlchemyError, OverflowError):
            # A value the database itself rejects (e.g. a limit beyond
            # INT range slipping through); nothing was saved.
            db.rollback()
            raise HTTPException(502, "Import failed; nothing was saved") from None
        clear_cache()

    logger.info(
        "prowlarr import: %d created, %d present, %d unsupported",
        len(created_out),
        len(plan.present),
        len(unsupported),
    )

    return {
        "dry_run": body.dry_run,
        "created": created_out,
        "present": list(plan.present),
        "unsupported": unsupported,
        "dropped": [
            {"indexer": item.indexer, "field": item.field, "reason": item.reason}
            for item in plan.dropped
        ],
    }
