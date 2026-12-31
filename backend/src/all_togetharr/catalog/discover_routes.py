"""Discover API routes: trending, popular, upcoming, on-the-air, and genre browsing."""

from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.title_extras import TitleExtras
from all_togetharr.metadata.tmdb import TitlePreview, TmdbClient
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE, EXTRAS_CACHE
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.image_proxy import proxy_image_url
from all_togetharr.requests.models import MediaRequest


class DiscoverRow(StrEnum):
    trending = "trending"
    popular_movies = "popular-movies"
    popular_series = "popular-series"
    upcoming_movies = "upcoming-movies"
    on_the_air = "on-the-air"


class InLibrary(BaseModel):
    title_id: int
    stage: str


class SeasonSummaryResponse(BaseModel):
    season_number: int
    episode_count: int
    name: str


class TitlePreviewResponse(BaseModel):
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    seasons: list[SeasonSummaryResponse]
    in_library: InLibrary | None
    requested: bool
    origin_country: str | None = None
    vote_average: float | None = None


class CertificationResponse(BaseModel):
    rating: str
    country: str


class PersonResponse(BaseModel):
    id: int
    name: str
    roles: list[str]
    photo_path: str | None


class TrailerResponse(BaseModel):
    youtube_id: str
    name: str
    kind: str
    language: str | None
    thumbnail_url: str


class TitleExtrasResponse(BaseModel):
    tagline: str | None
    certification: CertificationResponse | None
    runtime_minutes: int | None
    genres: list[str]
    score: float | None
    people: list[PersonResponse]
    trailers: list[TrailerResponse]


class DiscoverItem(BaseModel):
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    in_library: InLibrary | None
    requested: bool


class DiscoverPageResponse(BaseModel):
    items: list[DiscoverItem]
    page: int
    total_pages: int


class GenreResponse(BaseModel):
    id: int
    name: str


router = APIRouter(
    prefix="/api/v1/discover",
    tags=["discover"],
    dependencies=[Depends(require_role(Role.VIEWER))],
)


def _build_lookups(
    db: Session,
    ids: list[tuple[int, TitleType]],
) -> tuple[
    dict[tuple[int, TitleType], InLibrary],
    dict[int, bool],
]:
    """Return (in_lib_map, requested_map) for the given (tmdb_id, type) pairs."""
    by_type: dict[TitleType, list[int]] = {}
    for tmdb_id, t in ids:
        by_type.setdefault(t, []).append(tmdb_id)

    in_lib_map: dict[tuple[int, TitleType], InLibrary] = {}
    for t, tmdb_ids in by_type.items():
        stmt = (
            select(Title.id, Title.tmdb_id, Title.status)
            .where(Title.type == t)
            .where(Title.tmdb_id.in_(tmdb_ids))
        )
        for row in db.execute(stmt).all():
            tid, tmdb_id, status = row
            in_lib_map[(tmdb_id, t)] = InLibrary(
                title_id=int(tid),
                stage=status.value,
            )

    all_title_ids = list(set(v.title_id for v in in_lib_map.values()))
    requested_map: dict[int, bool] = {}
    if all_title_ids:
        stmt = (
            select(MediaRequest.title_id)
            .where(MediaRequest.title_id.in_(all_title_ids))
        )
        for title_id in db.scalars(stmt).all():
            requested_map[int(title_id)] = True

    return in_lib_map, requested_map


def _build_items(
    db: Session,
    items: list,
) -> list[DiscoverItem]:
    """Build DiscoverItem list with in_library and requested flags."""
    ids = [(item.tmdb_id, item.type) for item in items]
    in_lib_map, requested_map = _build_lookups(db, ids)

    result: list[DiscoverItem] = []
    for item in items:
        il = in_lib_map.get((item.tmdb_id, item.type))
        requested = False
        if il is not None:
            requested = il.title_id in requested_map
        result.append(DiscoverItem(
            tmdb_id=item.tmdb_id,
            type=item.type,
            name=item.name,
            year=item.year,
            overview=item.overview,
            poster_path=item.poster_path,
            in_library=il,
            requested=requested,
        ))
    return result


def _language_key(tmdb: TmdbClient) -> str:
    """The display language the client sends: every Discover page depends on it."""
    return getattr(tmdb, "language", "") or ""


def _filter_key(tmdb: TmdbClient) -> tuple[str, str | None, tuple[str, ...]]:
    """The Discover settings a cached page depends on, hashable for the cache key."""
    region = getattr(tmdb, "discover_region", None)
    languages = tuple(getattr(tmdb, "discover_languages", ()))
    return _language_key(tmdb), region, languages


@router.get("/genres/{type}", response_model=list[GenreResponse])
def discover_genres(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    type: TitleType,
):
    cache_key = ("genres", type.value, _language_key(tmdb))
    cached = DISCOVER_CACHE.get(cache_key)
    if cached is not None:
        return [GenreResponse(id=g.id, name=g.name) for g in cached]
    genres = tmdb.genres(type)
    DISCOVER_CACHE.set(cache_key, genres)
    return [GenreResponse(id=g.id, name=g.name) for g in genres]


@router.get("/genre/{type}/{genre_id}", response_model=DiscoverPageResponse)
def discover_by_genre_route(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
    type: TitleType,
    genre_id: Annotated[int, Path(gt=0, le=2147483647)],
    page: int = Query(1, ge=1, le=500),
):
    cache_key = ("genre", type.value, genre_id, page, *_filter_key(tmdb))
    cached = DISCOVER_CACHE.get(cache_key)
    if cached is not None:
        return DiscoverPageResponse(
            items=_build_items(db, cached.items),
            page=cached.page,
            total_pages=cached.total_pages,
        )
    page_data = tmdb.discover_by_genre(type, genre_id, page)
    DISCOVER_CACHE.set(cache_key, page_data)
    return DiscoverPageResponse(
        items=_build_items(db, page_data.items),
        page=page_data.page,
        total_pages=page_data.total_pages,
    )


def _preview_response(
    preview: TitlePreview,
    in_library: InLibrary | None,
    requested: bool,
) -> TitlePreviewResponse:
    return TitlePreviewResponse(
        tmdb_id=preview.tmdb_id,
        type=preview.type,
        name=preview.name,
        year=preview.year,
        overview=preview.overview,
        poster_path=preview.poster_path,
        seasons=[
            SeasonSummaryResponse(
                season_number=s.season_number,
                episode_count=s.episode_count,
                name=s.name,
            )
            for s in preview.seasons
        ],
        in_library=in_library,
        requested=requested,
        origin_country=preview.origin_country,
        vote_average=preview.vote_average,
    )


@router.get(
    "/title/{type}/{tmdb_id}",
    response_model=TitlePreviewResponse,
)
def discover_title_preview(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
    type: TitleType,
    tmdb_id: Annotated[int, Path(gt=0, le=2147483647)],
):
    cache_key = ("title", type.value, tmdb_id, _language_key(tmdb))
    cached = DISCOVER_CACHE.get(cache_key)
    if cached is not None:
        in_lib_map, requested_map = _build_lookups(db, [(tmdb_id, type)])
        il = in_lib_map.get((tmdb_id, type))
        requested = il.title_id in requested_map if il is not None else False
        return _preview_response(cached, il, requested)
    preview = tmdb.preview(tmdb_id, type)
    DISCOVER_CACHE.set(cache_key, preview)
    in_lib_map, requested_map = _build_lookups(db, [(tmdb_id, type)])
    il = in_lib_map.get((tmdb_id, type))
    requested = il.title_id in requested_map if il is not None else False
    return _preview_response(preview, il, requested)


def _extras_response(extras: TitleExtras) -> TitleExtrasResponse:
    return TitleExtrasResponse(
        tagline=extras.tagline,
        certification=(
            CertificationResponse(
                rating=extras.certification.rating,
                country=extras.certification.country,
            )
            if extras.certification is not None
            else None
        ),
        runtime_minutes=extras.runtime_minutes,
        genres=list(extras.genres),
        score=extras.score,
        people=[
            PersonResponse(
                id=person.id,
                name=person.name,
                roles=list(person.roles),
                photo_path=person.photo_path,
            )
            for person in extras.people
        ],
        trailers=[
            TrailerResponse(
                youtube_id=trailer.youtube_id,
                name=trailer.name,
                kind=trailer.kind,
                language=trailer.language,
                thumbnail_url=proxy_image_url(
                    f"https://i.ytimg.com/vi/{trailer.youtube_id}/mqdefault.jpg",
                    "preview",
                ) or "",
            )
            for trailer in extras.trailers
        ],
    )


@router.get(
    "/title/{type}/{tmdb_id}/extras",
    response_model=TitleExtrasResponse,
)
def discover_title_extras(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    type: TitleType,
    tmdb_id: Annotated[int, Path(gt=0, le=2147483647)],
):
    cache_key = (
        "extras",
        type.value,
        tmdb_id,
        _language_key(tmdb),
        getattr(tmdb, "discover_region", None),
    )
    cached = EXTRAS_CACHE.get(cache_key)
    if isinstance(cached, TitleExtras):
        return _extras_response(cached)
    extras = tmdb.extras(tmdb_id, type)
    EXTRAS_CACHE.set(cache_key, extras)
    return _extras_response(extras)


@router.get("/{row}", response_model=DiscoverPageResponse)
def discover_row(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
    row: DiscoverRow,
    page: int = Query(1, ge=1, le=500),
):
    cache_key = ("row", row.value, page, *_filter_key(tmdb))
    cached = DISCOVER_CACHE.get(cache_key)
    if cached is not None:
        return DiscoverPageResponse(
            items=_build_items(db, cached.items),
            page=cached.page,
            total_pages=cached.total_pages,
        )

    method_map = {
        DiscoverRow.trending: lambda tmdb, p: tmdb.trending(p),
        DiscoverRow.popular_movies: lambda tmdb, p: tmdb.popular(TitleType.MOVIE, p),
        DiscoverRow.popular_series: lambda tmdb, p: tmdb.popular(TitleType.SERIES, p),
        DiscoverRow.upcoming_movies: lambda tmdb, p: tmdb.upcoming_movies(p),
        DiscoverRow.on_the_air: lambda tmdb, p: tmdb.on_the_air(p),
    }
    fetcher = method_map[row]
    page_data = fetcher(tmdb, page)
    DISCOVER_CACHE.set(cache_key, page_data)
    return DiscoverPageResponse(
        items=_build_items(db, page_data.items),
        page=page_data.page,
        total_pages=page_data.total_pages,
    )
