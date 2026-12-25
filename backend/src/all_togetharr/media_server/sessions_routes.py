"""Sessions routes: GET /api/v1/sessions (Task 167b, Gitea #80)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.servers import build_client, server_name
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.media_server.silo_native import SiloNativeClient
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretDecryptError

router = APIRouter(
    prefix="/api/v1/sessions",
    tags=["sessions"],
    dependencies=[Depends(require_role(Role.MANAGER))],
)


def get_jellyfin_factory():
    return JellyfinClient


def get_silo_sessions_factory():
    return SiloNativeClient


def get_silo_client_factory():
    """Return a callable ``(config, token)`` that builds the server's client."""

    def factory(config, token):
        return build_client(config, token)

    return factory


def live_sessions(config, key, jellyfin_factory, silo_factory):
    """Return the active sessions for the configured server kind."""
    if config.kind == "silo":
        if not config.native_url:
            raise JellyfinError("bad_response")
        with silo_factory(config.native_url, key) as client:
            return client.active_sessions()
    with jellyfin_factory(config.base_url, key) as client:
        return client.active_sessions()


class SessionItem(BaseModel):
    id: str
    user: str
    client: str
    device: str
    kind: str
    title: str
    position_seconds: int
    runtime_seconds: int | None
    paused: bool
    play_method: str
    transcode_reasons: list[str]
    video_codec: str | None
    audio_codec: str | None


class SessionsResponse(BaseModel):
    configured: bool
    items: list[SessionItem]


@router.get("", response_model=SessionsResponse)
def get_sessions(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[type[SiloNativeClient], Depends(get_silo_sessions_factory)],
) -> SessionsResponse:
    config = get_media_server_config(db)
    if config is None or not config.enabled:
        return SessionsResponse(configured=False, items=[])
    try:
        key = request.app.state.secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        raise HTTPException(
            status_code=502, detail=f"{server_name(config.kind)}: unauthorized"
        ) from None
    try:
        items = live_sessions(config, key, factory, silo_factory)
    except JellyfinError as exc:
        raise HTTPException(
            status_code=502, detail=f"{server_name(config.kind)}: {exc.kind}"
        ) from exc
    return SessionsResponse(configured=True, items=[SessionItem(**i) for i in items])