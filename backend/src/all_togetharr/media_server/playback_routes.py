"""Task 179 (Gitea #81): the embedded player's play routes.

POST /api/v1/play/{item_id}/info   -- playback info + plan for the player.
GET  /api/v1/play/{item_id}/stream -- proxied media stream (Range passthrough).
"""

import re
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import MediaFile, Title
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.playback import plan_playback
from all_togetharr.media_server.servers import (
    item_url,
    linked_token,
    linked_user_id,
    server_name,
)
from all_togetharr.media_server.service import get_media_server_config, reload_user
from all_togetharr.media_server.sessions_routes import (
    get_jellyfin_factory,
    get_silo_client_factory,
)
from all_togetharr.platform.auth.deps import get_current_user
from all_togetharr.platform.auth.models import User
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretDecryptError

router = APIRouter(prefix="/api/v1/play", tags=["play"])

# Jellyfin item ids are 32 lowercase hex characters; anything else is a
# 400 and never reaches Jellyfin.
_ITEM_ID_RE = re.compile(r"[0-9a-f]{32}")

_UPSTREAM_HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")


class PlaybackInfoResponse(BaseModel):
    playable: bool
    reason: str | None
    stream_url: str | None
    fallback_url: str | None
    position_seconds: int
    runtime_seconds: int | None
    play_session_id: str | None
    media_source_id: str | None
    can_report: bool


def _item_id_or_400(item_id: str) -> str:
    if _ITEM_ID_RE.fullmatch(item_id) is None:
        raise HTTPException(status_code=400, detail="Invalid media id")
    return item_id


def _file_and_config(db: Session, item_id: str):
    """Return ``(MediaFile, Title, MediaServer)`` for *item_id*, or raise."""
    media_file = (
        db.query(MediaFile).filter(MediaFile.jellyfin_item_id == item_id).first()
    )
    if media_file is None:
        raise HTTPException(status_code=404, detail="Media file not found")
    title = db.query(Title).filter(Title.id == media_file.title_id).first()
    config = get_media_server_config(db)
    name = server_name(config.kind) if config is not None else "Jellyfin"
    if config is None or not config.enabled:
        raise HTTPException(status_code=503, detail=f"{name} isn't set up.")
    return media_file, title, config


def _server_key(request: Request, config: MediaServer) -> str:
    try:
        return request.app.state.secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        raise HTTPException(
            status_code=502, detail=f"{server_name(config.kind)}: unauthorized"
        ) from None


def _token_for(request: Request, config: MediaServer, user: User) -> tuple[str, bool]:
    """Return ``(api_key, can_report)`` for this request.

    The stored per-user token wins when present. ``can_report`` is True only
    with it, because reporting playback needs the user's own Jellyfin session;
    with the server key the item may still play but never be reported.
    """
    if user.jellyfin_token_encrypted:
        try:
            token = request.app.state.secret_box.decrypt(user.jellyfin_token_encrypted)
        except SecretDecryptError:
            raise HTTPException(
                status_code=409, detail="Reconnect your Jellyfin account."
            ) from None
        return token, True
    return _server_key(request, config), False


def _silo_user_id(user: User) -> str:
    raw = linked_user_id(user, "silo")
    return raw.strip() if isinstance(raw, str) else ""


def _require_silo_token(request: Request, user: User) -> str:
    """Return the person's own Silo token, refusing without a usable link."""
    if not _silo_user_id(user):
        raise HTTPException(
            status_code=409, detail="Link your Silo account to play this."
        )
    encrypted = linked_token(user, "silo")
    if not encrypted:
        raise HTTPException(
            status_code=409, detail="Reconnect your Silo account."
        )
    try:
        return request.app.state.secret_box.decrypt(encrypted)
    except SecretDecryptError:
        raise HTTPException(
            status_code=409, detail="Reconnect your Silo account."
        ) from None


def _map_jellyfin_error(
    exc: JellyfinError, kind: str, linked: bool
) -> HTTPException:
    name = server_name(kind)
    if exc.kind == "unauthorized":
        if linked:
            return HTTPException(
                status_code=409, detail=f"Reconnect your {name} account."
            )
        return HTTPException(status_code=502, detail=f"{name}: unauthorized")
    if exc.kind == "not_found":
        return HTTPException(status_code=404, detail="Media file not found")
    if exc.kind == "unreachable":
        return HTTPException(status_code=502, detail=f"{name}: unreachable")
    return HTTPException(status_code=502, detail=f"{name}: bad_response")


def _first_user_id(client: JellyfinClient) -> str:
    """PlaybackInfo needs a user; an unlinked caller borrows the first one."""
    users = client.list_users()
    if not users:
        raise JellyfinError("bad_response")
    return users[0]["id"]


@router.post("/{item_id}/info", response_model=PlaybackInfoResponse)
def play_info(
    item_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
) -> PlaybackInfoResponse:
    item_id = _item_id_or_400(item_id)
    _media_file, _title, config = _file_and_config(db, item_id)
    user = reload_user(db, user)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    kind = config.kind
    if kind == "silo":
        token = _require_silo_token(request, user)
        silo_user_id = _silo_user_id(user)
        try:
            with silo_factory(config, token) as client:
                info = client.playback_info(silo_user_id, item_id)
        except JellyfinError as exc:
            raise _map_jellyfin_error(exc, kind, linked=True) from exc
        can_report = True
    else:
        api_key, can_report = _token_for(request, config, user)

        def _fetch(client: JellyfinClient) -> dict:
            user_id = user.jellyfin_user_id or _first_user_id(client)
            return client.playback_info(user_id, item_id)

        try:
            with factory(config.base_url, api_key) as client:
                info = _fetch(client)
        except JellyfinError as exc:
            if exc.kind == "unauthorized" and can_report:
                # The stored user token was rejected; the server key may still
                # play the item, but playback can no longer be reported.
                server_key = _server_key(request, config)
                try:
                    with factory(config.base_url, server_key) as client:
                        info = _fetch(client)
                except JellyfinError as retry_exc:
                    raise _map_jellyfin_error(
                        retry_exc, "jellyfin", linked=False
                    ) from retry_exc
                can_report = False
            else:
                raise _map_jellyfin_error(exc, "jellyfin", linked=can_report) from exc

    plan = plan_playback(info, server_name(kind))
    if not can_report:
        # An unlinked viewer must never inherit the Jellyfin user's position.
        plan = replace(plan, position_seconds=0)

    fallback_url = item_url(config, item_id)
    stream_url = None
    if plan.playable:
        stream_url = f"/api/v1/play/{item_id}/stream"
        if plan.media_source_id:
            stream_url += f"?media_source_id={plan.media_source_id}"

    return PlaybackInfoResponse(
        playable=plan.playable,
        reason=plan.reason,
        stream_url=stream_url,
        fallback_url=fallback_url,
        position_seconds=plan.position_seconds,
        runtime_seconds=plan.runtime_seconds,
        play_session_id=plan.play_session_id,
        media_source_id=plan.media_source_id,
        can_report=can_report,
    )


class PlaybackEventRequest(BaseModel):
    position_seconds: int = Field(ge=0, le=10_000_000)
    is_paused: bool = False
    play_session_id: str | None = Field(default=None, max_length=200)
    media_source_id: str | None = Field(default=None, max_length=200)


def _report_playback(
    event: str,
    item_id: str,
    body: PlaybackEventRequest,
    request: Request,
    db: Session,
    user: User,
    factory: type[JellyfinClient],
    silo_factory: Callable[[MediaServer, str], JellyfinClient],
) -> Response:
    """Report a playback event with the person's own linked server token."""
    item_id = _item_id_or_400(item_id)
    _media_file, _title, config = _file_and_config(db, item_id)
    user = reload_user(db, user)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    kind = config.kind
    if kind == "silo":
        token = _require_silo_token(request, user)
        try:
            with silo_factory(config, token) as client:
                client.report_playback(
                    event,
                    item_id,
                    position_ticks=body.position_seconds * 10_000_000,
                    play_session_id=body.play_session_id,
                    media_source_id=body.media_source_id,
                    is_paused=body.is_paused,
                )
        except JellyfinError as exc:
            raise _map_jellyfin_error(exc, kind, linked=True) from exc
        return Response(status_code=204)

    if not user.jellyfin_token_encrypted:
        raise HTTPException(
            status_code=409,
            detail="Link your Jellyfin account to save playback progress.",
        )
    try:
        token = request.app.state.secret_box.decrypt(user.jellyfin_token_encrypted)
    except SecretDecryptError:
        raise HTTPException(
            status_code=409, detail="Reconnect your Jellyfin account."
        ) from None
    try:
        with factory(config.base_url, token) as client:
            client.report_playback(
                event,
                item_id,
                position_ticks=body.position_seconds * 10_000_000,
                play_session_id=body.play_session_id,
                media_source_id=body.media_source_id,
                is_paused=body.is_paused,
            )
    except JellyfinError as exc:
        raise _map_jellyfin_error(exc, "jellyfin", linked=True) from exc
    return Response(status_code=204)


@router.post("/{item_id}/start", status_code=204)
def play_start(
    item_id: str,
    body: PlaybackEventRequest,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
) -> Response:
    return _report_playback(
        "start", item_id, body, request, db, user, factory, silo_factory
    )


@router.post("/{item_id}/progress", status_code=204)
def play_progress(
    item_id: str,
    body: PlaybackEventRequest,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
) -> Response:
    return _report_playback(
        "progress", item_id, body, request, db, user, factory, silo_factory
    )


@router.post("/{item_id}/stop", status_code=204)
def play_stop(
    item_id: str,
    body: PlaybackEventRequest,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
) -> Response:
    return _report_playback(
        "stop", item_id, body, request, db, user, factory, silo_factory
    )


@router.get("/{item_id}/stream")
def play_stream(
    item_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
    media_source_id: Annotated[str | None, Query(max_length=200)] = None,
):
    item_id = _item_id_or_400(item_id)
    _media_file, _title, config = _file_and_config(db, item_id)
    user = reload_user(db, user)
    if user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    kind = config.kind
    if kind == "silo":
        api_key = _require_silo_token(request, user)
        linked = True
    else:
        api_key, _can_report = _token_for(request, config, user)
        linked = bool(user.jellyfin_token_encrypted)

    stack = ExitStack()
    try:
        if kind == "silo":
            client = stack.enter_context(silo_factory(config, api_key))
        else:
            client = stack.enter_context(factory(config.base_url, api_key))
        try:
            upstream = stack.enter_context(
                client.stream(item_id, media_source_id, request.headers.get("range"))
            )
        except JellyfinError as exc:
            raise _map_jellyfin_error(exc, kind, linked=linked) from exc

        headers = {
            name: upstream.headers[name]
            for name in _UPSTREAM_HEADERS
            if name in upstream.headers
        }
        headers["Cache-Control"] = "no-store"
        headers["X-Content-Type-Options"] = "nosniff"

        def body():
            try:
                yield from upstream.iter_bytes()
            finally:
                stack.close()

        return StreamingResponse(
            body(),
            status_code=upstream.status_code,
            headers=headers,
        )
    except BaseException:
        stack.close()
        raise
