"""Watching routes: GET /api/v1/watching (Task 168d) and its poster proxy
(Task 170b, Gitea #116)."""

import logging
import re
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.servers import (
    item_url,
    linked_token,
    linked_user_id,
    server_name,
)
from all_togetharr.media_server.service import get_media_server_config, reload_user
from all_togetharr.media_server.sessions_routes import (
    SessionItem,
    get_jellyfin_factory,
    get_silo_client_factory,
    get_silo_sessions_factory,
    live_sessions,
)
from all_togetharr.media_server.silo_native import SiloNativeClient
from all_togetharr.platform.auth.deps import get_current_user
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretDecryptError

logger = logging.getLogger("all_togetharr.media_server.watching_routes")

router = APIRouter(prefix="/api/v1/watching", tags=["watching"])

# Jellyfin item ids are 32 lowercase hex characters; anything else is a 404
# and never reaches Jellyfin.
_ITEM_ID_RE = re.compile(r"[0-9a-f]{32}")


class LiveItem(SessionItem):
    """A live session plus the poster URL the web app should render."""

    poster_url: str | None = None


class ResumeItem(BaseModel):
    id: str
    kind: str
    title: str
    position_seconds: int
    runtime_seconds: int | None
    jellyfin_url: str | None
    poster_url: str | None = None


class WatchingServer(BaseModel):
    kind: str
    name: str


class WatchingResponse(BaseModel):
    configured: bool
    linked: bool
    reconnect: bool = False
    live_unavailable: bool = False
    server: WatchingServer | None = None
    live: list[LiveItem]
    resume: list[ResumeItem]


def _normalise_user_id(user_id: str) -> str:
    return user_id.strip().replace("-", "").lower()


def _poster_url(poster_item_id: object) -> str | None:
    """Public poster URL for a Jellyfin item id, or None.

    The raw item id never leaves the response: only this route path does.
    """
    if isinstance(poster_item_id, str):
        return f"/api/v1/watching/posters/{poster_item_id}"
    return None


def _visible_live(sessions: list[dict], user: User, want: str) -> list[LiveItem]:
    if user.role in (Role.ADMIN, Role.MANAGER):
        return [
            LiveItem(**s, poster_url=_poster_url(s.get("poster_item_id")))
            for s in sessions
        ]
    if not want:
        return []
    return [
        LiveItem(
            **s,
            poster_url=_poster_url(s.get("poster_item_id")),
        )
        for s in sessions
        if _normalise_user_id(s.get("user_id", "")) == want
    ]


@router.get("", response_model=WatchingResponse)
def get_watching(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
    silo_sessions_factory: Annotated[
        type[SiloNativeClient], Depends(get_silo_sessions_factory)
    ],
) -> WatchingResponse:
    config = get_media_server_config(db)
    if config is None:
        return WatchingResponse(
            configured=False,
            linked=False,
            reconnect=False,
            live_unavailable=False,
            server=None,
            live=[],
            resume=[],
        )
    fresh_user = reload_user(db, user)
    if fresh_user is None:
        raise HTTPException(status_code=401, detail="Not authenticated")
    user = fresh_user
    # Normalised caller id: empty (unset, "", "-", whitespace-only)
    # means unlinked, so a blank stored id can never match or fetch.
    kind = config.kind
    raw_id = linked_user_id(user, kind) or ""
    want = _normalise_user_id(raw_id)
    linked = bool(want)
    if not config.enabled:
        return WatchingResponse(
            configured=False,
            linked=linked,
            reconnect=False,
            live_unavailable=False,
            server=None,
            live=[],
            resume=[],
        )
    server = WatchingServer(kind=kind, name=server_name(kind))
    reconnect = False
    live_unavailable = False
    live_items: list[LiveItem] = []
    resume_raw: list[dict] = []
    if kind == "jellyfin":
        try:
            key = request.app.state.secret_box.decrypt(config.api_key_encrypted)
        except SecretDecryptError:
            raise HTTPException(
                status_code=502, detail="Jellyfin: unauthorized"
            ) from None
        try:
            with factory(config.base_url, key) as client:
                sessions = client.active_sessions()
                live_items = _visible_live(sessions, user, want)
                if want:
                    try:
                        resume_raw = client.resume_items(raw_id)
                    except ValueError:
                        resume_raw = []
        except JellyfinError as exc:
            raise HTTPException(
                status_code=502, detail=f"Jellyfin: {exc.kind}"
            ) from exc
    else:
        try:
            key = request.app.state.secret_box.decrypt(config.api_key_encrypted)
        except SecretDecryptError:
            logger.warning("Silo live sessions unavailable: unauthorized")
            live_unavailable = True
        else:
            try:
                sessions = live_sessions(
                    config, key, factory, silo_sessions_factory
                )
            except JellyfinError as exc:
                logger.warning("Silo live sessions unavailable: %s", exc.kind)
                live_unavailable = True
            else:
                live_items = _visible_live(sessions, user, want)
        if want:
            encrypted_token = linked_token(user, kind)
            if not encrypted_token:
                reconnect = True
            else:
                try:
                    token = request.app.state.secret_box.decrypt(
                        encrypted_token
                    )
                except SecretDecryptError:
                    reconnect = True
                else:
                    try:
                        with silo_factory(config, token) as client:
                            resume_raw = client.resume_items(raw_id)
                    except ValueError:
                        resume_raw = []
                    except JellyfinError as exc:
                        if exc.kind == "unauthorized":
                            reconnect = True
                            resume_raw = []
                        else:
                            raise HTTPException(
                                status_code=502,
                                detail=f"{server_name(kind)}: {exc.kind}",
                            ) from exc
    resume = [
        ResumeItem(
            id=item["id"],
            kind=item["kind"],
            title=item["title"],
            position_seconds=item["position_seconds"],
            runtime_seconds=item["runtime_seconds"],
            jellyfin_url=item_url(config, item["id"]),
            poster_url=_poster_url(item.get("poster_item_id")),
        )
        for item in resume_raw
    ]
    return WatchingResponse(
        configured=True,
        linked=linked,
        reconnect=reconnect,
        live_unavailable=live_unavailable,
        server=server,
        live=live_items,
        resume=resume,
    )


@router.get("/posters/{item_id}")
def get_watching_poster(
    item_id: str,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    factory: Annotated[type[JellyfinClient], Depends(get_jellyfin_factory)],
    silo_factory: Annotated[
        Callable[[MediaServer, str], JellyfinClient],
        Depends(get_silo_client_factory),
    ],
) -> Response:
    """Proxy one active-server poster image. Any signed-in user may ask."""
    if _ITEM_ID_RE.fullmatch(item_id) is None:
        raise HTTPException(status_code=404, detail="Not found")
    config = get_media_server_config(db)
    if config is None or not config.enabled:
        raise HTTPException(status_code=404, detail="Not found")
    name = server_name(config.kind)
    try:
        key = request.app.state.secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        raise HTTPException(
            status_code=502, detail=f"{name}: unauthorized"
        ) from None
    try:
        if config.kind == "silo":
            with silo_factory(config, key) as client:
                body, ctype = client.primary_image(item_id)
        else:
            with factory(config.base_url, key) as client:
                body, ctype = client.primary_image(item_id)
    except JellyfinError as exc:
        if exc.kind == "not_found":
            raise HTTPException(status_code=404, detail="Not found") from exc
        raise HTTPException(
            status_code=502, detail=f"{name}: {exc.kind}"
        ) from exc
    except ValueError:
        raise HTTPException(status_code=404, detail="Not found") from None
    return Response(
        content=body,
        media_type=ctype,
        headers={
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        },
    )
