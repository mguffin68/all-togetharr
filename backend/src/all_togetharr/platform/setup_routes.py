"""Setup state API: leave the guide for the checklist, or finish setup."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import acquire_sqlite_write_lock, get_session
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.platform.setup_state import advance_setup_state


class SetupStateBody(BaseModel):
    model_config = ConfigDict(strict=True)

    state: Literal["checklist", "done"]


class SetupStateResponse(BaseModel):
    state: str


router = APIRouter(prefix="/api/v1/setup", tags=["setup"])


@router.put(
    "",
    response_model=SetupStateResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def put_setup_state(
    body: SetupStateBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    acquire_sqlite_write_lock(db)
    store = SettingsStore(db, request.app.state.secret_box)
    state = advance_setup_state(store, body.state)
    db.commit()
    return SetupStateResponse(state=state)
