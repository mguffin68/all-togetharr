"""Wanted episodes API routes.

Prefix: ``/api/v1/wanted``

Endpoints:

- ``GET /episodes`` – list missing episodes across all series.
- ``POST /search`` – bulk-search missing movies and episodes.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from all_togetharr.decisions.auto import SEARCH_SPACING
from all_togetharr.decisions.search import NoQualityProfileError
from all_togetharr.decisions.wanted import (
    cutoff_unmet_items,
    list_cutoff_unmet,
    list_wanted_episodes,
    queue_episode_searches,
    queue_movie_searches,
    queue_upgrade_searches,
)
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session

router = APIRouter(prefix="/api/v1/wanted", tags=["wanted"])


class WantedEpisodeItem(BaseModel):
    episode_id: int
    title_id: int
    series_name: str
    season_number: int
    episode_number: int
    label: str | None
    name: str | None
    air_date: str | None
    downloading: bool


class WantedEpisodePage(BaseModel):
    items: list[WantedEpisodeItem]
    total: int
    page: int
    page_size: int


class WantedSearchBody(BaseModel):
    movie_ids: list[int] = Field(default_factory=list)
    episode_ids: list[int] = Field(default_factory=list)
    all_missing: bool = False
    upgrade: bool = False
    all_cutoff_unmet: bool = False


class WantedSearchResponse(BaseModel):
    queued: int


class CutoffUnmetMovieItem(BaseModel):
    title_id: int
    name: str
    year: int | None
    quality: str
    format_score: int
    cutoff: str
    downloading: bool


class CutoffUnmetEpisodeItem(BaseModel):
    episode_id: int
    title_id: int
    series_name: str
    season_number: int
    episode_number: int
    label: str | None
    name: str | None
    air_date: str | None
    downloading: bool
    quality: str
    format_score: int
    cutoff: str


class CutoffUnmetPage(BaseModel):
    items: list[CutoffUnmetMovieItem | CutoffUnmetEpisodeItem]
    total: int
    page: int
    page_size: int


@router.get(
    "/episodes",
    response_model=WantedEpisodePage,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_wanted_episodes_route(
    db: Annotated[Session, Depends(get_session)],
    page: int = Query(ge=1, default=1),
    page_size: int = Query(ge=1, le=200, default=50),
):
    """Missing episodes across all monitored series."""
    now = datetime.now(UTC)
    items, total = list_wanted_episodes(db, page, page_size, now=now)
    return WantedEpisodePage(
        items=items, total=total, page=page, page_size=page_size
    )


@router.get(
    "/cutoff",
    response_model=CutoffUnmetPage,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_cutoff_unmet_route(
    db: Annotated[Session, Depends(get_session)],
    type: Literal["movie", "episode"] = Query(...),
    page: int = Query(ge=1, default=1),
    page_size: int = Query(ge=1, le=200, default=50),
):
    """Titles/episodes whose existing files do not meet quality-profile cutoff."""
    now = datetime.now(UTC)
    try:
        items, total = list_cutoff_unmet(db, type, page, page_size, now=now)
    except NoQualityProfileError:
        items, total = [], 0

    return CutoffUnmetPage(
        items=items, total=total, page=page, page_size=page_size
    )


@router.post(
    "/search",
    response_model=WantedSearchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def bulk_search_route(
    body: WantedSearchBody,
    db: Annotated[Session, Depends(get_session)],
):
    """Bulk-search missing movies and episodes.

    Commits once at the end.  Returns the total number of jobs queued.
    """
    from all_togetharr.decisions.auto import queue_missing_searches

    now = datetime.now(UTC)

    # all_missing: queue missing searches for all eligible titles.
    if body.all_missing:
        count = queue_missing_searches(db, now=now, spacing=SEARCH_SPACING)
        db.commit()
        return WantedSearchResponse(queued=count)

    # all_cutoff_unmet: queue upgrade jobs for every cutoff-unmet movie and episode.
    if body.all_cutoff_unmet:
        queued = 0

        # Cutoff-unmet movies: skip downloading ones.
        movies_unmet = cutoff_unmet_items(db, "movie", now=now)
        movie_ids = [m["title_id"] for m in movies_unmet if not m["downloading"]]
        movies_queued = queue_movie_searches(
            db, movie_ids, now=now, start=0, upgrade=True
        )
        queued += movies_queued

        # Cutoff-unmet episodes: skip downloading ones.
        eps_unmet = cutoff_unmet_items(db, "episode", now=now)
        ep_ids = [e["episode_id"] for e in eps_unmet if not e["downloading"]]
        ep_queued = queue_upgrade_searches(
            db, ep_ids, now=now, start=queued
        )
        queued += ep_queued

        db.commit()
        return WantedSearchResponse(queued=queued)

    queued = 0

    # Movies first: queue upgrade or missing searches.
    movies_queued = queue_movie_searches(
        db, body.movie_ids, now=now, start=0, upgrade=body.upgrade
    )
    queued += movies_queued

    # Episodes: group by series, queue episode searches.
    if body.upgrade:
        ep_queued = queue_upgrade_searches(
            db, body.episode_ids, now=now, start=queued
        )
    else:
        ep_queued = queue_episode_searches(
            db, body.episode_ids, now=now, start=queued
        )
    queued += ep_queued

    db.commit()
    return WantedSearchResponse(queued=queued)
