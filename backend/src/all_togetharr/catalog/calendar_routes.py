"""Calendar API routes.

Prefix: ``/api/v1/calendar``

Endpoints:

- ``GET /`` – upcoming releases in a date range.
- ``GET /feed.ics`` – iCalendar feed (no session).
- ``GET /feed`` – feed URL (MANAGER).
- ``POST /feed/rotate`` – rotate feed token (ADMIN).
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from all_togetharr.catalog.calendar import calendar_items
from all_togetharr.catalog.calendar_feed import (
    build_ics,
    get_or_create_feed_token,
    rotate_feed_token,
    token_matches,
)
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.settings_store import SettingsStore


def _get_media_server(
    db: Annotated[Session, Depends(get_session)],
) -> MediaServerModel | None:
    return get_media_server_config(db)


router = APIRouter(prefix="/api/v1/calendar", tags=["calendar"])


class CalendarItem(BaseModel):
    type: str
    date: str
    title_id: int
    title_name: str
    year: int | None
    episode_id: int | None
    season_number: int | None
    episode_number: int | None
    label: str | None
    episode_name: str | None
    kind: str | None
    status: str
    jellyfin_url: str | None


class CalendarResponse(BaseModel):
    start: str
    end: str
    items: list[CalendarItem]


@router.get(
    "",
    response_model=CalendarResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def calendar_route(
    start: Annotated[date, Query(description="Start date (inclusive)")],
    end: Annotated[date, Query(description="End date (inclusive)")],
    db: Annotated[Session, Depends(get_session)],
    unmonitored: Annotated[bool, Query(description="Include unmonitored items")] = False,
    media_server: Annotated[MediaServerModel | None, Depends(_get_media_server)] = None,
):
    """Upcoming releases in a date range."""
    if end < start:
        raise HTTPException(422, "end date must not be before start date")

    day_count = (end - start).days + 1
    if day_count > 62:
        raise HTTPException(422, "date range must be at most 62 days")

    today = datetime.now(UTC).date()

    items = calendar_items(
        db, start, end,
        include_unmonitored=unmonitored,
        today=today,
        media_server=media_server,
    )

    return CalendarResponse(
        start=start.isoformat(),
        end=end.isoformat(),
        items=items,
    )


class FeedResponse(BaseModel):
    path: str


@router.get("/feed.ics")
def feed_ics_route(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    token: Annotated[str | None, Query()] = None,
    past_days: Annotated[int, Query(ge=0, le=90, description="Days in the past")] = 14,
    future_days: Annotated[int, Query(ge=1, le=180, description="Days in the future")] = 56,
    unmonitored: Annotated[bool, Query(description="Include unmonitored items")] = False,
):
    """iCalendar feed (no session needed)."""
    store = SettingsStore(db, request.app.state.secret_box)
    if not token_matches(store, token):
        raise HTTPException(401, "Invalid feed token")

    media_server = get_media_server_config(db)

    today = datetime.now(UTC).date()
    start = today - timedelta(days=past_days)
    end = today + timedelta(days=future_days)

    items = calendar_items(
        db, start, end,
        include_unmonitored=unmonitored,
        today=today,
        media_server=media_server,
    )

    now = datetime.now(UTC)
    ics = build_ics(items, now=now)

    return Response(
        content=ics,
        media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/feed",
    response_model=FeedResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def feed_route(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    """Return the feed URL (MANAGER)."""
    store = SettingsStore(db, request.app.state.secret_box)
    token = get_or_create_feed_token(store)
    db.commit()
    return FeedResponse(
        path=f"/api/v1/calendar/feed.ics?token={token}"
    )


@router.post(
    "/feed/rotate",
    response_model=FeedResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def feed_rotate_route(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    """Rotate the feed token (ADMIN)."""
    store = SettingsStore(db, request.app.state.secret_box)
    token = rotate_feed_token(store)
    db.commit()
    return FeedResponse(
        path=f"/api/v1/calendar/feed.ics?token={token}"
    )
