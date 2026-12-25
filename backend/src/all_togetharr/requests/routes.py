"""Media request routes."""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from all_togetharr.catalog.artwork import effective_poster_url
from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import (
    MonitorOption,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.catalog.service import add_title
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError
from all_togetharr.notifications.events import notify, notify_requesters
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.models import MediaRequest, RequestStatus
from all_togetharr.requests.service import defaults_ready, load_defaults


class RequestSettingsBody(BaseModel):
    movie_quality_profile_id: int | None = Field(gt=0, le=2147483647)
    movie_root_folder_id: int | None = Field(gt=0, le=2147483647)
    series_quality_profile_id: int | None = Field(gt=0, le=2147483647)
    series_root_folder_id: int | None = Field(gt=0, le=2147483647)
    series_monitor: MonitorOption


class RequestSettingsResponse(BaseModel):
    movie_quality_profile_id: int | None
    movie_root_folder_id: int | None
    series_quality_profile_id: int | None
    series_root_folder_id: int | None
    series_monitor: str


class RequestCreateBody(BaseModel):
    tmdb_id: int = Field(gt=0, le=2147483647)
    type: TitleType
    seasons: list[int] | None = None


class UserItem(BaseModel):
    id: int
    name: str


class RequestItem(BaseModel):
    id: int
    title_id: int
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    poster_path: str | None
    poster_url: str | None
    seasons: list[int] | None
    status: str
    stage: str
    user: UserItem
    created_at: datetime
    available_at: datetime | None


class RequestCreateResponse(BaseModel):
    request: RequestItem | None
    already_available: bool


class RequestListResponse(BaseModel):
    items: list[RequestItem]
    total: int
    page: int
    page_size: int


def _request_response(req: MediaRequest, title: Title, user: User) -> RequestItem:
    return RequestItem(
        id=req.id,
        title_id=req.title_id,
        tmdb_id=title.tmdb_id,
        type=title.type,
        name=title.name,
        year=title.year,
        poster_path=title.poster_path,
        poster_url=effective_poster_url(title),
        seasons=req.seasons,
        status=req.status,
        stage=title.status,
        user=UserItem(id=user.id, name=user.name),
        created_at=req.created_at,
        available_at=req.available_at,
    )


def _monitor_seasons(
    db: Session, title: Title, season_numbers: list[int]
) -> None:
    """Monitor the requested seasons and their episodes.

    Every number must exist on the title. If one doesn't, roll back (so a
    title added in this request isn't saved) and raise a 422 naming the
    first missing number.
    """
    existing = {s.season_number: s for s in title.seasons}
    missing = [sn for sn in season_numbers if sn not in existing]
    if missing:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Season {missing[0]} doesn't exist",
        )
    for sn in season_numbers:
        season = existing[sn]
        season.monitored = True
        for ep in season.episodes:
            ep.monitored = True


def _queue_search(db: Session, title: Title) -> None:
    """Queue auto_search_title or auto_search_series, checking for busy jobs."""
    job_name = (
        "auto_search_title"
        if title.type is TitleType.MOVIE
        else "auto_search_series"
    )
    busy = (
        db.query(Job)
        .filter(
            Job.name == job_name,
            Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
        )
        .all()
    )
    if not any(j.payload.get("title_id") == title.id for j in busy):
        enqueue(db, job_name, {"title_id": title.id}, max_attempts=3)
        db.commit()


router = APIRouter(
    prefix="/api/v1/requests",
    tags=["requests"],
)


@router.get(
    "/settings",
    response_model=RequestSettingsResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def get_request_settings(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    store = SettingsStore(db, request.app.state.secret_box)
    defaults = load_defaults(store)
    return RequestSettingsResponse(
        movie_quality_profile_id=defaults.movie_quality_profile_id,
        movie_root_folder_id=defaults.movie_root_folder_id,
        series_quality_profile_id=defaults.series_quality_profile_id,
        series_root_folder_id=defaults.series_root_folder_id,
        series_monitor=defaults.series_monitor,
    )


@router.put(
    "/settings",
    response_model=RequestSettingsResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def put_request_settings(
    body: RequestSettingsBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    store = SettingsStore(db, request.app.state.secret_box)

    if body.movie_quality_profile_id is not None:
        if db.get(QualityProfile, body.movie_quality_profile_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Quality profile not found",
            )
    if body.movie_root_folder_id is not None:
        if db.get(RootFolder, body.movie_root_folder_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Root folder not found",
            )
    if body.series_quality_profile_id is not None:
        if db.get(QualityProfile, body.series_quality_profile_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Quality profile not found",
            )
    if body.series_root_folder_id is not None:
        if db.get(RootFolder, body.series_root_folder_id) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Root folder not found",
            )

    if body.movie_quality_profile_id is None:
        store.delete("requests.movie_quality_profile_id")
    else:
        store.set("requests.movie_quality_profile_id", body.movie_quality_profile_id)

    if body.movie_root_folder_id is None:
        store.delete("requests.movie_root_folder_id")
    else:
        store.set("requests.movie_root_folder_id", body.movie_root_folder_id)

    if body.series_quality_profile_id is None:
        store.delete("requests.series_quality_profile_id")
    else:
        store.set("requests.series_quality_profile_id", body.series_quality_profile_id)

    if body.series_root_folder_id is None:
        store.delete("requests.series_root_folder_id")
    else:
        store.set("requests.series_root_folder_id", body.series_root_folder_id)

    store.set("requests.series_monitor", body.series_monitor.value)

    db.commit()
    clear_cache()

    defaults = load_defaults(store)
    return RequestSettingsResponse(
        movie_quality_profile_id=defaults.movie_quality_profile_id,
        movie_root_folder_id=defaults.movie_root_folder_id,
        series_quality_profile_id=defaults.series_quality_profile_id,
        series_root_folder_id=defaults.series_root_folder_id,
        series_monitor=defaults.series_monitor,
    )


@router.post(
    "",
    response_model=RequestCreateResponse,
)
def post_request(
    body: RequestCreateBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    response: Response,
    user: Annotated[User, Depends(require_role(Role.REQUESTER))],
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
):

    # Validation
    if body.type is TitleType.MOVIE and body.seasons is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="seasons is not allowed for movies",
        )
    if body.seasons is not None and len(body.seasons) == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="seasons must not be empty",
        )
    if body.seasons is not None:
        for sn in body.seasons:
            if sn < 1:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=f"Season number must be >= 1, got {sn}",
                )

    # Dedupe and sort
    seasons = sorted(set(body.seasons)) if body.seasons is not None else None

    # Check defaults
    store = SettingsStore(db, request.app.state.secret_box)
    defaults = load_defaults(store)
    if not defaults_ready(db, defaults, body.type):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Requests aren't set up yet. Ask an admin.",
        )

    # Find title
    title = db.scalar(
        select(Title).where(
            Title.tmdb_id == body.tmdb_id, Title.type == body.type
        )
    )

    if title is None:
        # Title missing: add it
        is_movie = body.type is TitleType.MOVIE
        profile_id = (
            defaults.movie_quality_profile_id
            if is_movie
            else defaults.series_quality_profile_id
        )
        folder_id = (
            defaults.movie_root_folder_id
            if is_movie
            else defaults.series_root_folder_id
        )
        extra = {}
        if not is_movie:
            extra["monitor"] = (
                MonitorOption(defaults.series_monitor)
                if seasons is None
                else MonitorOption.none
            )

        try:
            title = add_title(
                db, tmdb, body.tmdb_id, body.type,
                quality_profile_id=profile_id,
                root_folder_id=folder_id,
                status=TitleStatus.APPROVED,
                **extra,
            )
        except TmdbError as exc:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="TMDB request failed",
            ) from exc

        if seasons is not None:
            _monitor_seasons(db, title, seasons)
    else:
        # Title exists
        if body.type is TitleType.MOVIE and title.files:
            # Movie already has a file: change nothing, create no row.
            row = db.scalar(
                select(MediaRequest).where(
                    MediaRequest.user_id == user.id,
                    MediaRequest.title_id == title.id,
                )
            )
            response.status_code = status.HTTP_200_OK
            return RequestCreateResponse(
                request=_request_response(row, title, user) if row else None,
                already_available=True,
            )

        if title.status is TitleStatus.REQUESTED:
            title.status = TitleStatus.APPROVED
        title.monitored = True
        if body.type is TitleType.SERIES:
            seasons_to_monitor = seasons if seasons is not None else [
                s.season_number for s in title.seasons if s.season_number > 0
            ]
            _monitor_seasons(db, title, seasons_to_monitor)

    # Request row logic
    row = db.scalar(
        select(MediaRequest).where(
            MediaRequest.user_id == user.id,
            MediaRequest.title_id == title.id,
        )
    )

    created = False
    extended = False

    if row is None:
        row = MediaRequest(
            user_id=user.id,
            title_id=title.id,
            seasons=seasons,
            status=RequestStatus.requested,
        )
        db.add(row)
        created = True
    elif row.seasons is not None:
        if seasons is None:
            row.seasons = None
            extended = True
        elif set(seasons) - set(row.seasons):
            row.seasons = sorted(set(row.seasons) | set(seasons))
            extended = True

    if extended:
        row.status = RequestStatus.requested
        row.available_at = None

    if created or extended:
        record_event(db, title.id, HistoryEventType.REQUESTED, {
            "user": user.name,
            "seasons": row.seasons,
        })

        # Notification
        seasons = row.seasons
        if title.type == TitleType.SERIES and seasons:
            season_label = f"Seasons {', '.join(str(s) for s in seasons)}"
        else:
            season_label = None
        notify(
            db, "requested", title,
            user_name=user.name,
            label=season_label,
        )

    # Mark request available if the title is already complete.
    from all_togetharr.requests.service import mark_available_requests
    changed = mark_available_requests(db, title)
    if changed:
        user_names = ", ".join(r.user.name for r in changed if r.user.name)
        notify(db, "available", title, user_name=user_names)
        notify_requesters(
            db, "available", title,
            [r.user for r in changed if r.user is not None],
        )

    db.commit()

    # Queue search
    _queue_search(db, title)

    response.status_code = (
        status.HTTP_201_CREATED if created else status.HTTP_200_OK
    )
    return RequestCreateResponse(
        request=_request_response(row, title, user),
        already_available=False,
    )


@router.get(
    "",
    response_model=RequestListResponse,
)
def get_requests(
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.REQUESTER))],
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=100),
):
    sees_all = user.role in (Role.MANAGER, Role.ADMIN)

    count_stmt = select(func.count()).select_from(MediaRequest)
    if not sees_all:
        count_stmt = count_stmt.where(MediaRequest.user_id == user.id)
    total = db.scalar(count_stmt)

    stmt = select(MediaRequest).options(
        joinedload(MediaRequest.title), joinedload(MediaRequest.user)
    )
    if not sees_all:
        stmt = stmt.where(MediaRequest.user_id == user.id)
    stmt = (
        stmt
        .order_by(MediaRequest.created_at.desc(), MediaRequest.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )

    rows = db.scalars(stmt).all()
    items = [_request_response(req, req.title, req.user) for req in rows]

    return RequestListResponse(
        items=items,
        total=total or 0,
        page=page,
        page_size=page_size,
    )


@router.delete(
    "/{request_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def delete_request(
    request_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    row = db.get(MediaRequest, request_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Request not found",
        )
    db.delete(row)
    db.commit()
