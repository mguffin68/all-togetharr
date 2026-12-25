"""Library import API routes — adopt an existing movie library in place."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import MonitorOption, RootFolder, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.importer.library import (
    adopt,
    loose_file_count,
    scan_root,
    scan_series_root,
    suggest_matches,
)
from all_togetharr.importer.library_series import adopt_series
from all_togetharr.importer.probe import probe_file
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session


def get_prober() -> Callable[[Path], object]:
    """Return the default file prober so tests can override it."""
    return probe_file


class ScanItemResponse(BaseModel):
    folder: str
    name: str
    parsed_title: str
    parsed_year: int | None
    tmdb_id: int | None
    tvdb_id: int | None = None
    imdb_id: str | None
    video_path: str | None = None
    size: int
    quality: str | None = None
    video_count: int | None = None
    status: str


class ScanResponse(BaseModel):
    items: list[ScanItemResponse]
    loose_files: int


class MatchItemBody(BaseModel):
    folder: str
    title: str
    year: int | None = None
    tmdb_id: int | None = None


class MatchBody(BaseModel):
    items: list[MatchItemBody] = Field(min_length=1, max_length=25)
    type: Literal["movie", "series"] = "movie"


class MatchCandidateResponse(BaseModel):
    tmdb_id: int
    name: str
    year: int | None
    poster_path: str | None


class MatchItemResponse(BaseModel):
    folder: str
    candidates: list[MatchCandidateResponse]
    confident: bool
    error: str | None = None


class MatchResponse(BaseModel):
    items: list[MatchItemResponse]


class AdoptItemBody(BaseModel):
    folder: str
    tmdb_id: int


class AdoptBody(BaseModel):
    items: list[AdoptItemBody] = Field(min_length=1, max_length=100)
    type: Literal["movie", "series"] = "movie"
    monitored: bool = False
    monitor: MonitorOption = MonitorOption.none
    quality_profile_id: int | None = Field(default=None, gt=0, le=2147483647)


class AdoptItemResponse(BaseModel):
    folder: str
    ok: bool
    title_id: int | None = None
    error: str | None = None
    matched: int | None = None
    unmatched: list[str] | None = None
    duplicates: list[str] | None = None


class AdoptResponse(BaseModel):
    items: list[AdoptItemResponse]
    imported: int
    failed: int


router = APIRouter(
    prefix="/api/v1/library-import",
    tags=["library-import"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


@router.get("/scan", response_model=ScanResponse)
def scan_library(
    root_folder_id: Annotated[int, Query(...)],
    db: Annotated[Session, Depends(get_session)],
    type: Literal["movie", "series"] = "movie",
):
    root = db.get(RootFolder, root_folder_id)
    if root is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Root folder not found",
        )
    if not Path(root.path).exists():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Root folder path does not exist",
        )
    if type == "series":
        items = scan_series_root(db, root)
    else:
        items = scan_root(db, root)
    return ScanResponse(items=items, loose_files=loose_file_count(root.path))


@router.post("/match", response_model=MatchResponse)
def match_library(
    body: MatchBody,
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
):
    items = [
        {
            "folder": item.folder,
            "title": item.title,
            "year": item.year,
            "tmdb_id": item.tmdb_id,
        }
        for item in body.items
    ]
    title_type = TitleType.SERIES if body.type == "series" else TitleType.MOVIE
    return MatchResponse(items=suggest_matches(tmdb, items, title_type=title_type))


@router.post("", response_model=AdoptResponse)
def import_library(
    body: AdoptBody,
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
    prober: Annotated[Callable[[Path], object], Depends(get_prober)],
):
    items = [{"folder": item.folder, "tmdb_id": item.tmdb_id} for item in body.items]

    if body.type == "series":
        results = adopt_series(
            db,
            tmdb,
            items,
            monitor=body.monitor,
            quality_profile_id=body.quality_profile_id,
            prober=prober,
        )
    else:
        results = adopt(
            db,
            tmdb,
            items,
            monitored=body.monitored,
            quality_profile_id=body.quality_profile_id,
            prober=prober,
        )
    imported = sum(1 for r in results if r["ok"])
    return AdoptResponse(
        items=results,
        imported=imported,
        failed=len(results) - imported,
    )
