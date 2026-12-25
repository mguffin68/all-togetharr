"""Seeding rules API routes (ADMIN only)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from all_togetharr.downloads.seeding import (
    RATIO_LIMIT,
    SEEDING_ACTION,
    SEEDING_MATCH,
    TIME_LIMIT_MINUTES,
    SeedingRules,
    load_rules,
    save_rules,
)
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.settings_store import SettingsStore

router = APIRouter(prefix="/api/v1/seeding-rules", tags=["seeding-rules"])


class SeedingRulesBody(BaseModel):
    """PUT body: all five keys are required, extra keys are rejected.

    The field constraints live on the model, so FastAPI produces its own 422
    (``loc`` starting with ``"body"``) instead of hand-rolled error handling.
    """

    model_config = ConfigDict(strict=True, extra="forbid")

    ratio_limit: RATIO_LIMIT | None
    time_limit_minutes: TIME_LIMIT_MINUTES | None
    inactive_time_limit_minutes: TIME_LIMIT_MINUTES | None
    match: SEEDING_MATCH
    action: SEEDING_ACTION


@router.get(
    "",
    response_model=SeedingRules,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def get_seeding_rules(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> SeedingRules:
    store = SettingsStore(db, request.app.state.secret_box)
    return load_rules(store)


@router.put(
    "",
    response_model=SeedingRules,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def put_seeding_rules(
    body: SeedingRulesBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> SeedingRules:
    rules = SeedingRules(
        ratio_limit=body.ratio_limit,
        time_limit_minutes=body.time_limit_minutes,
        inactive_time_limit_minutes=body.inactive_time_limit_minutes,
        match=body.match,
        action=body.action,
    )

    store = SettingsStore(db, request.app.state.secret_box)
    save_rules(store, rules)
    db.commit()
    return rules
