"""Catalog API routes: search TMDB, add titles, and view history."""

import math
import shutil
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, selectinload

from all_togetharr.catalog.arr_import import (
    ArrImportError,
    Fetcher,
    apply_root_folders,
    default_fetcher,
    fetch_root_folders,
    plan_root_folders,
)
from all_togetharr.catalog.artwork import (
    effective_backdrop_url,
    effective_poster_url,
    get_artwork,
)
from all_togetharr.catalog.availability import available_on, is_available
from all_togetharr.catalog.history import (
    HistoryEvent,
    HistoryEventType,
    list_all_events,
    list_events,
    record_event,
)
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    MinimumAvailability,
    MonitorOption,
    RootFolder,
    Season,
    SeriesType,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.service import (
    AddTitleValidationError,
    RootFolderConflictError,
    RootFolderInUseError,
    RootFolderInvalidError,
    RootFolderNotFoundError,
    SortOrder,
    TitleExistsError,
    TitleSort,
    TitleStatusFilter,
    add_root_folder,
    add_title,
    delete_root_folder,
    get_title_with_episodes,
    library_tmdb_ids,
    list_root_folders,
    list_titles,
)
from all_togetharr.catalog.title_removal import (
    FileOutsideRootError,
    TitleDeletionError,
    TitleNotFoundError,
    build_deletion_plan,
    delete_planned_file,
    delete_title,
    plan_file_deletion,
)
from all_togetharr.downloads.client import DownloadClient, DownloadClientError
from all_togetharr.downloads.episodes import labels_for_downloads
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.downloads.removal import ClientError
from all_togetharr.downloads.service import build_client
from all_togetharr.media_server.servers import item_url
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError, TmdbErrorKind, client_from_settings
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.notifications.events import notify
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.service import load_defaults


def get_tmdb_client(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> Iterator[TmdbClient]:
    store = SettingsStore(db, request.app.state.secret_box)
    with client_from_settings(
        store,
        base_url=request.app.state.settings.tmdb_base_url,
        cache=DISCOVER_CACHE,
    ) as client:
        yield client


class SearchItemResponse(BaseModel):
    tmdb_id: int
    type: TitleType
    name: str
    year: int | None
    overview: str
    poster_path: str | None
    in_library: bool
    title_id: int | None


class TitleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: TitleType
    tmdb_id: int
    tvdb_id: int | None
    imdb_id: str | None
    name: str
    year: int | None
    overview: str | None
    poster_path: str | None
    poster_url: str | None
    backdrop_url: str | None
    status: TitleStatus
    monitored: bool
    quality_profile_id: int | None
    root_folder_id: int | None
    runtime_minutes: int | None
    tags: list[str]
    added_at: datetime
    in_cinemas_at: date | None
    digital_release_at: date | None
    physical_release_at: date | None
    minimum_availability: str
    available: bool
    available_on: date | None
    jellyfin_url: str | None = None
    watched_by: list[str] = []
    series_type: str | None = None
    series_status: str | None = None
    origin_country: str | None = None
    episode_count: int | None = None
    episode_file_count: int | None = None


class EpisodeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    season_number: int
    episode_number: int
    name: str | None
    absolute_no: int | None
    air_date: date | None
    monitored: bool
    file_id: int | None
    jellyfin_url: str | None = None
    watched_by: list[str] = []
    download_id: int | None = None


class SeasonResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    season_number: int
    monitored: bool
    size_bytes: int = 0
    episodes: list[EpisodeResponse]


class LatestActivityResponse(BaseModel):
    kind: str
    at: datetime
    progress: float | None = None
    state: str | None = None
    episode_label: str | None = None


class TitleDetailResponse(TitleResponse):
    seasons: list[SeasonResponse]
    jellyfin_item_id: str | None = None
    latest_activity: LatestActivityResponse | None = None


class PatchTitleBody(BaseModel):
    minimum_availability: MinimumAvailability | None = None
    monitored: bool | None = None
    series_type: SeriesType | None = None


class TitleListResponse(BaseModel):
    items: list[TitleResponse]
    total: int
    page: int
    page_size: int


class AddTitleBody(BaseModel):
    tmdb_id: int = Field(gt=0, le=2147483647)
    type: TitleType
    quality_profile_id: int | None = Field(default=None, gt=0, le=2147483647)
    root_folder_id: int | None = Field(default=None, gt=0, le=2147483647)
    minimum_availability: MinimumAvailability = MinimumAvailability.released
    monitor: MonitorOption = MonitorOption.all
    series_type: SeriesType = SeriesType.standard


class RootFolderResponse(BaseModel):
    id: int
    path: str
    accessible: bool
    free_space: int | None
    total_space: int | None


class RootFolderListResponse(BaseModel):
    items: list[RootFolderResponse]


class AddRootFolderBody(BaseModel):
    path: str = Field(min_length=1)
    create: bool = False


def _utc_today() -> date:
    return datetime.now(UTC).date()


def _episode_counts(db: Session, title_ids: list[int], today: date) -> dict[int, tuple[int, int]]:
    """(episode_count, episode_file_count) per series id, in one query."""
    if not title_ids:
        return {}
    has_file = Episode.file_id.is_not(None)
    counted = or_(
        and_(Episode.monitored.is_(True), Episode.air_date.is_not(None), Episode.air_date <= today),
        has_file,
    )
    rows = db.execute(
        select(
            Episode.title_id,
            func.sum(case((counted, 1), else_=0)),
            func.sum(case((has_file, 1), else_=0)),
        )
        .where(Episode.title_id.in_(title_ids))
        .group_by(Episode.title_id)
    ).all()
    return {tid: (int(total or 0), int(files or 0)) for tid, total, files in rows}


def _jellyfin_url(title, media_server) -> str | None:
    if media_server is None or not media_server.enabled:
        return None
    if title.type is TitleType.SERIES:
        return item_url(media_server, title.jellyfin_item_id)
    for file in sorted(title.files, key=lambda f: f.id):
        if file.jellyfin_item_id:
            return item_url(media_server, file.jellyfin_item_id)
    return None


def _season_size_bytes(season, files_by_id: dict[int, int]) -> int:
    """Total size on disk of the season's files. Each file is counted once,
    even if it covers several episodes."""
    seen: set[int] = set()
    total = 0
    for ep in season.episodes:
        if ep.file_id is None or ep.file_id in seen:
            continue
        seen.add(ep.file_id)
        total += files_by_id.get(ep.file_id, 0)
    return total


def _completed_download_links(db, title_id):
    """Batched completed-download links for a title, most recent first.

    Returns (completed, episode_to_download, episode_links):
    - completed: completed downloads ordered by imported_at desc, id desc
    - episode_to_download: episode_id -> most recent completed download id
    - episode_links: download_id -> list of episode_ids
    """
    completed = (
        db.query(Download)
        .filter(Download.title_id == title_id, Download.state == "completed")
        .order_by(Download.imported_at.desc(), Download.id.desc())
        .all()
    )
    download_ids = [d.id for d in completed]
    episode_links: dict[int, list[int]] = {}
    if download_ids:
        for download_id, episode_id in db.execute(
            select(DownloadEpisode.download_id, DownloadEpisode.episode_id)
            .where(DownloadEpisode.download_id.in_(download_ids))
            .order_by(DownloadEpisode.download_id, DownloadEpisode.episode_id)
        ).all():
            episode_links.setdefault(download_id, []).append(episode_id)
    episode_to_download: dict[int, int] = {}
    for download in completed:
        for ep_id in episode_links.get(download.id, []):
            episode_to_download.setdefault(ep_id, download.id)
    return completed, episode_to_download, episode_links


_ACTIVE_DOWNLOAD_STATES = ("queued", "downloading", "paused", "stalled")


def _latest_activity(db: Session, title: Title) -> LatestActivityResponse:
    """Return a sanitized latest-activity summary safe for Role.VIEWER."""
    active = db.scalar(
        select(Download)
        .where(
            Download.title_id == title.id,
            Download.state.in_(_ACTIVE_DOWNLOAD_STATES),
        )
        .order_by(Download.grabbed_at.desc(), Download.id.desc())
        .limit(1)
    )
    if active is not None:
        raw_progress = float(active.progress) if active.progress is not None else 0.0
        progress = (
            max(0.0, min(1.0, raw_progress))
            if math.isfinite(raw_progress)
            else 0.0
        )
        ep_label = labels_for_downloads(db, [active.id]).get(active.id)
        return LatestActivityResponse(
            kind="downloading",
            at=active.updated_at or active.grabbed_at,
            progress=progress,
            state=active.state,
            episode_label=ep_label,
        )

    event = db.scalar(
        select(HistoryEvent)
        .where(HistoryEvent.title_id == title.id)
        .order_by(HistoryEvent.created_at.desc(), HistoryEvent.id.desc())
        .limit(1)
    )
    if event is not None:
        raw_ep_label = (event.payload or {}).get("episode_label")
        ep_label = raw_ep_label if isinstance(raw_ep_label, str) and raw_ep_label else None
        return LatestActivityResponse(
            kind=event.type,
            at=event.created_at,
            episode_label=ep_label,
        )

    return LatestActivityResponse(kind="added", at=title.added_at)


def _title_response(
    title,
    *,
    model=TitleResponse,
    media_server=None,
    db=None,
) -> TitleResponse | TitleDetailResponse:
    data = {}
    for field_name in model.model_fields:
        if hasattr(title, field_name):
            data[field_name] = getattr(title, field_name)
    today = _utc_today()
    data["available"] = is_available(title, today)
    data["available_on"] = available_on(title)
    data["jellyfin_url"] = _jellyfin_url(title, media_server)
    data["poster_url"] = effective_poster_url(title)
    data["backdrop_url"] = effective_backdrop_url(title)
    if model is TitleDetailResponse:
        data["jellyfin_item_id"] = None
        if title.type is TitleType.MOVIE:
            for file in sorted(title.files, key=lambda f: f.id):
                if file.jellyfin_item_id:
                    data["jellyfin_item_id"] = file.jellyfin_item_id
                    break
        files_by_id = {f.id: f.size for f in title.files}
        if db is not None:
            _, episode_to_download, _ = _completed_download_links(db, title.id)
        else:
            episode_to_download = {}
        seasons = []
        for season in title.seasons:
            episode_responses = []
            for ep in season.episodes:
                jellyfin_url = (
                    item_url(media_server, ep.file.jellyfin_item_id)
                    if ep.file is not None
                    else None
                )
                ep_data = {
                    "jellyfin_url": jellyfin_url,
                    "watched_by": ep.watched_by,
                }
                ep_data["download_id"] = episode_to_download.get(ep.id)
                episode_responses.append(
                    EpisodeResponse.model_validate(ep).model_copy(update=ep_data)
                )
            seasons.append(
                SeasonResponse.model_validate(season).model_copy(
                    update={
                        "episodes": episode_responses,
                        "size_bytes": _season_size_bytes(season, files_by_id),
                    }
                )
            )
        data["seasons"] = seasons
        data["latest_activity"] = (
            _latest_activity(db, title)
            if db is not None
            else LatestActivityResponse(kind="added", at=title.added_at)
        )
    return model(**data)


router = APIRouter(prefix="/api/v1", tags=["catalog"])


@router.get(
    "/search/metadata",
    response_model=list[SearchItemResponse],
    dependencies=[Depends(require_role(Role.REQUESTER))],
)
def search_metadata(
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
    query: Annotated[str, Query(min_length=1, max_length=200)],
    type: TitleType | None = None,
):
    types_to_search: list[TitleType]
    if type is not None:
        types_to_search = [type]
    else:
        types_to_search = [TitleType.MOVIE, TitleType.SERIES]

    all_results: list[SearchItemResponse] = []
    for t in types_to_search:
        results = tmdb.search(query, t)
        tmdb_id_list = [r.tmdb_id for r in results]
        in_lib = library_tmdb_ids(db, t, tmdb_id_list)
        for r in results:
            title_id = in_lib.get(r.tmdb_id)
            all_results.append(SearchItemResponse(
                tmdb_id=r.tmdb_id,
                type=r.type,
                name=r.name,
                year=r.year,
                overview=r.overview,
                poster_path=r.poster_path,
                in_library=title_id is not None,
                title_id=title_id,
            ))
    return all_results


@router.post(
    "/titles",
    response_model=TitleResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def add_title_route(
    request: Request,
    body: AddTitleBody,
    tmdb: Annotated[TmdbClient, Depends(get_tmdb_client)],
    db: Annotated[Session, Depends(get_session)],
):
    root_folder_id = body.root_folder_id
    if root_folder_id is None:
        folder_ids = set(db.scalars(select(RootFolder.id)).all())
        if len(folder_ids) > 1:
            defaults = load_defaults(SettingsStore(db, request.app.state.secret_box))
            default_id = (
                defaults.movie_root_folder_id
                if body.type is TitleType.MOVIE
                else defaults.series_root_folder_id
            )
            if default_id not in folder_ids:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="Choose a root folder: more than one exists",
                )
            root_folder_id = default_id

    try:
        title = add_title(
            db, tmdb, body.tmdb_id, body.type,
            quality_profile_id=body.quality_profile_id,
            root_folder_id=root_folder_id,
            status=TitleStatus.APPROVED,
            minimum_availability=body.minimum_availability.value,
            monitor=body.monitor,
            series_type=body.series_type,
        )
    except TitleExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Title already in library",
        ) from None
    except AddTitleValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    if title.type is TitleType.MOVIE and title.monitored:
        enqueue(db, "auto_search_title", {"title_id": title.id}, max_attempts=3)
        db.commit()
    if title.type is TitleType.SERIES and title.monitored:
        enqueue(db, "auto_search_series", {"title_id": title.id}, max_attempts=3)
        db.commit()

    return _title_response(title, media_server=get_media_server_config(db))


@router.get(
    "/titles",
    response_model=TitleListResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def list_titles_route(
    db: Annotated[Session, Depends(get_session)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=0, le=200)] = 50,
    type: TitleType | None = None,
    status_param: Annotated[TitleStatusFilter | None, Query(alias="status")] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    sort: TitleSort = TitleSort.NAME,
    order: SortOrder = SortOrder.ASC,
):
    titles, total = list_titles(
        db, page=page, page_size=page_size,
        title_type=type, status=status_param, q=q,
        sort=sort, order=order,
    )
    media_server = get_media_server_config(db)
    counts = _episode_counts(db, [t.id for t in titles if t.type is TitleType.SERIES], _utc_today())
    items = []
    for t in titles:
        item = _title_response(t, media_server=media_server)
        if t.type is TitleType.SERIES:
            total_eps, file_eps = counts.get(t.id, (0, 0))
            item = item.model_copy(
                update={"episode_count": total_eps, "episode_file_count": file_eps}
            )
        items.append(item)
    return TitleListResponse(
        items=items, total=total, page=page, page_size=page_size or len(items) or 1
    )


@router.get(
    "/titles/{title_id}",
    response_model=TitleDetailResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def get_title_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    title = get_title_with_episodes(db, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    return _title_response(
        title,
        model=TitleDetailResponse,
        media_server=get_media_server_config(db),
        db=db,
    )


class ArtworkImageResponse(BaseModel):
    source: str
    url: str
    thumb_url: str
    proxy_thumb_url: str | None = None
    proxy_url: str | None = None
    lang: str | None
    likes: int
    width: int | None
    height: int | None


class ArtworkCurrentResponse(BaseModel):
    poster_url: str | None
    backdrop_url: str | None
    poster_overridden: bool
    backdrop_overridden: bool


class ArtworkResponse(BaseModel):
    posters: list[ArtworkImageResponse]
    backgrounds: list[ArtworkImageResponse]
    current: ArtworkCurrentResponse


class ArtworkOverrideBody(BaseModel):
    poster_url: str | None = None
    backdrop_url: str | None = None


def _artwork_current(title: Title) -> ArtworkCurrentResponse:
    return ArtworkCurrentResponse(
        poster_url=effective_poster_url(title),
        backdrop_url=effective_backdrop_url(title),
        poster_overridden=bool(title.poster_override_url),
        backdrop_overridden=bool(title.backdrop_override_url),
    )


def _artwork_response(title: Title, data: dict) -> ArtworkResponse:
    return ArtworkResponse(
        posters=data["posters"],
        backgrounds=data["backgrounds"],
        current=_artwork_current(title),
    )


@router.get(
    "/titles/{title_id}/artwork",
    response_model=ArtworkResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def get_title_artwork_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    refresh: Annotated[bool, Query()] = False,
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    data = get_artwork(
        db,
        title,
        request.app.state.settings,
        store=SettingsStore(db, request.app.state.secret_box),
        refresh=refresh,
    )
    return _artwork_response(title, data)


@router.put(
    "/titles/{title_id}/artwork",
    response_model=ArtworkResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def put_title_artwork_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: ArtworkOverrideBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    data = get_artwork(
        db,
        title,
        request.app.state.settings,
        store=SettingsStore(db, request.app.state.secret_box),
    )

    if "poster_url" in body.model_fields_set:
        if body.poster_url is None:
            title.poster_override_url = None
        else:
            if body.poster_url not in {p["url"] for p in data["posters"]}:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="That image is not in this title's artwork list.",
                )
            title.poster_override_url = body.poster_url
    if "backdrop_url" in body.model_fields_set:
        if body.backdrop_url is None:
            title.backdrop_override_url = None
        else:
            if body.backdrop_url not in {b["url"] for b in data["backgrounds"]}:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="That image is not in this title's artwork list.",
                )
            title.backdrop_override_url = body.backdrop_url

    db.commit()
    return _artwork_response(title, data)


@router.patch(
    "/titles/{title_id}",
    response_model=TitleResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def patch_title_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: PatchTitleBody,
    db: Annotated[Session, Depends(get_session)],
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")

    today = _utc_today()
    was_available = is_available(title, today)
    was_monitored = title.monitored

    if body.minimum_availability is not None:
        title.minimum_availability = body.minimum_availability.value

    if body.monitored is not None:
        title.monitored = body.monitored

    if body.series_type is not None:
        if title.type is not TitleType.SERIES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="series_type only applies to series",
            )
        title.series_type = body.series_type.value

    db.commit()

    # Enqueue a search when the title is now available and eligible, and the
    # patch is what made it so (it became available, or became monitored).
    from all_togetharr.decisions.auto import _is_eligible

    if (
        is_available(title, today)
        and _is_eligible(db, title, today)
        and (not was_available or not was_monitored)
    ):
        busy = (
            db.query(Job)
            .filter(
                Job.name == "auto_search_title",
                Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
            )
            .all()
        )
        if not any(j.payload.get("title_id") == title_id for j in busy):
            enqueue(db, "auto_search_title", {"title_id": title.id}, max_attempts=3)
            db.commit()

    return _title_response(title, media_server=get_media_server_config(db))


class SeasonMonitorBody(BaseModel):
    monitored: bool


class EpisodeMonitorBody(BaseModel):
    monitored: bool


@router.patch(
    "/titles/{title_id}/seasons/{season_number}",
    response_model=SeasonResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def patch_season_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    season_number: Annotated[int, Path(ge=0, le=2147483647)],
    body: SeasonMonitorBody,
    db: Annotated[Session, Depends(get_session)],
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    season = db.scalar(
        select(Season).where(
            Season.title_id == title_id,
            Season.season_number == season_number,
        )
    )
    if season is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Season not found")

    season.monitored = body.monitored
    for episode in season.episodes:
        episode.monitored = body.monitored

    db.commit()
    files_by_id = {
        f.id: f.size
        for f in db.scalars(select(MediaFile).where(MediaFile.title_id == title_id)).all()
    }
    return SeasonResponse.model_validate(season).model_copy(
        update={"size_bytes": _season_size_bytes(season, files_by_id)}
    )


@router.patch(
    "/titles/{title_id}/episodes/{episode_id}",
    response_model=EpisodeResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def patch_episode_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    episode_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: EpisodeMonitorBody,
    db: Annotated[Session, Depends(get_session)],
):
    episode = db.get(Episode, episode_id)
    if episode is None or episode.title_id != title_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Episode not found")

    episode.monitored = body.monitored
    if episode.monitored:
        season = db.scalar(
            select(Season).where(
                Season.title_id == title_id,
                Season.season_number == episode.season_number,
            )
        )
        if season is not None:
            season.monitored = True

    db.commit()
    return EpisodeResponse.model_validate(episode)


class HistoryItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title_id: int
    type: str
    payload: dict
    created_at: datetime


class HistoryListResponse(BaseModel):
    items: list[HistoryItemResponse]
    total: int
    page: int
    page_size: int


@router.get(
    "/titles/{title_id}/history",
    response_model=HistoryListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_history_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    title = get_title_with_episodes(db, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")

    events, total = list_events(db, title_id, page=page, page_size=page_size)
    return HistoryListResponse(
        items=[HistoryItemResponse.model_validate(e) for e in events],
        total=total, page=page, page_size=page_size,
    )


class AllHistoryItemResponse(BaseModel):
    id: int
    title_id: int
    title_name: str | None
    type: str
    payload: dict
    created_at: datetime


class AllHistoryListResponse(BaseModel):
    items: list[AllHistoryItemResponse]
    total: int
    page: int
    page_size: int


@router.get(
    "/history",
    response_model=AllHistoryListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_all_history_route(
    db: Annotated[Session, Depends(get_session)],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
    type: HistoryEventType | None = None,
):
    events, total = list_all_events(
        db, page=page, page_size=page_size,
        type=type.value if type is not None else None,
    )
    title_ids = {event.title_id for event in events}
    names: dict[int, str] = {}
    if title_ids:
        rows = db.execute(
            select(Title.id, Title.name).where(Title.id.in_(title_ids))
        ).all()
        names = {title_id: name for title_id, name in rows}
    return AllHistoryListResponse(
        items=[
            AllHistoryItemResponse(
                id=event.id,
                title_id=event.title_id,
                title_name=names.get(event.title_id),
                type=event.type,
                payload=event.payload,
                created_at=event.created_at,
            )
            for event in events
        ],
        total=total, page=page, page_size=page_size,
    )


class TitleDownloadResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    release_name: str
    indexer_name: str
    quality: str | None
    size_bytes: int
    state: str
    progress: float
    error_kind: str | None
    manual_override: bool
    grabbed_at: datetime
    imported_at: datetime | None
    episode_label: str | None
    episode_ids: list[int]


class TitleDownloadListResponse(BaseModel):
    items: list[TitleDownloadResponse]


class TitleFileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    path: str
    size: int
    quality: str | None
    video_codec: str | None
    resolution: str | None
    hdr: str | None
    audio: list | None
    subtitle_languages: list | None
    download_id: int | None = None


class TitleFileListResponse(BaseModel):
    items: list[TitleFileResponse]


class WantedListResponse(BaseModel):
    items: list[TitleResponse]
    total: int
    page: int
    page_size: int


class AutoSearchResponse(BaseModel):
    queued: bool


@router.get(
    "/titles/{title_id}/downloads",
    response_model=TitleDownloadListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_title_downloads_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")

    downloads = (
        db.query(Download)
        .filter(Download.title_id == title_id)
        .order_by(Download.grabbed_at.desc(), Download.id.desc())
        .all()
    )
    download_ids = [d.id for d in downloads]
    label_map = labels_for_downloads(db, download_ids)
    episode_ids_map: dict[int, list[int]] = {}
    if download_ids:
        # One query for the episode links of every download on the page.
        for download_id, episode_id in db.execute(
            select(DownloadEpisode.download_id, DownloadEpisode.episode_id)
            .where(DownloadEpisode.download_id.in_(download_ids))
            .order_by(DownloadEpisode.download_id, DownloadEpisode.episode_id)
        ).all():
            episode_ids_map.setdefault(download_id, []).append(episode_id)
    return TitleDownloadListResponse(
        items=[TitleDownloadResponse(
            id=d.id,
            release_name=d.release_name,
            indexer_name=d.indexer_name,
            quality=d.quality,
            size_bytes=d.size_bytes,
            state=d.state,
            progress=d.progress,
            error_kind=d.error_kind,
            manual_override=d.manual_override,
            grabbed_at=d.grabbed_at,
            imported_at=d.imported_at,
            episode_label=label_map.get(d.id),
            episode_ids=episode_ids_map.get(d.id, []),
        ) for d in downloads],
    )


@router.get(
    "/titles/{title_id}/files",
    response_model=TitleFileListResponse,
    dependencies=[Depends(require_role(Role.VIEWER))],
)
def list_title_files_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")

    files = (
        db.query(MediaFile)
        .filter(MediaFile.title_id == title_id)
        .order_by(MediaFile.id)
        .all()
    )
    completed, _, episode_links = _completed_download_links(db, title_id)
    if title.type is TitleType.MOVIE:
        download_id = completed[0].id if completed else None
        file_download_ids = {f.id: download_id for f in files}
    else:
        episode_file = {}
        for ep_id, file_id in db.query(Episode.id, Episode.file_id).filter(
            Episode.title_id == title_id
        ).all():
            if file_id is not None:
                episode_file[ep_id] = file_id
        file_to_download = {}
        for download in completed:
            for ep_id in episode_links.get(download.id, []):
                file_id = episode_file.get(ep_id)
                if file_id is not None and file_id not in file_to_download:
                    file_to_download[file_id] = download.id
        file_download_ids = {f.id: file_to_download.get(f.id) for f in files}
    return TitleFileListResponse(
        items=[
            TitleFileResponse.model_validate(f).model_copy(
                update={"download_id": file_download_ids[f.id]}
            )
            for f in files
        ],
    )


class DeleteFileResponse(BaseModel):
    deleted: str | None
    title_status: TitleStatus


@router.delete(
    "/titles/{title_id}/files/{file_id}",
    response_model=DeleteFileResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_title_file_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    file_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    """Delete one media file of a title from disk and remove its row.

    Admin only.  The file is planned with the same root-containment rules
    as title deletion (:func:`plan_file_deletion`): a file outside every
    configured root answers 409 and nothing is touched.  A file already
    missing on disk is a success (``deleted`` is null) — the row is
    removed and the rest still happens.

    After the disk step succeeds the row is removed, a movie with no
    files left goes back to APPROVED so the decision engine searches
    again (series statuses are left alone), a ``deleted`` history event
    is recorded, a ``deleted`` notification is queued, and a
    ``jellyfin_refresh`` job is queued when a media server is configured
    and enabled.
    """
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Title not found"
        )

    file = db.get(MediaFile, file_id)
    if file is None or file.title_id != title_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="File not found"
        )

    # Plan first: an outside-root file aborts here with nothing touched.
    try:
        placement = plan_file_deletion(db, file)
    except FileOutsideRootError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None

    # Disk step: a missing file is a success (None); an OSError becomes a
    # readable 500 and the row is kept.
    try:
        deleted = delete_planned_file(placement)
    except TitleDeletionError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=exc.detail,
        ) from None

    # Only after the disk step succeeded: remove the row and update state.
    file_path = file.path
    file_size = file.size
    file_quality = file.quality
    remaining = [f for f in title.files if f.id != file.id]
    db.delete(file)
    if (
        title.type is TitleType.MOVIE
        and not remaining
        and title.status is TitleStatus.AVAILABLE
    ):
        title.status = TitleStatus.APPROVED
    elif title.type is TitleType.SERIES and not remaining:
        title.jellyfin_item_id = None
    record_event(
        db,
        title.id,
        HistoryEventType.DELETED,
        {"path": file_path, "size": file_size, "quality": file_quality},
    )
    # The detail always carries the file path, so two different files of one
    # title that share a quality produce distinct payloads and exact-duplicate
    # suppression cannot collapse them. A null quality omits its line.
    detail_lines = []
    if file_quality:
        detail_lines.append(f"Quality: {file_quality}")
    detail_lines.append(f"File: {file_path}")
    notify(db, "deleted", title, detail="\n".join(detail_lines))
    media_server = get_media_server_config(db)
    if media_server is not None and media_server.enabled:
        enqueue(
            db, "jellyfin_refresh", payload={"path": file_path}, max_attempts=3
        )
    title_status = title.status
    db.commit()
    return DeleteFileResponse(deleted=deleted, title_status=title_status)


@router.get(
    "/root-folders",
    response_model=RootFolderListResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def list_root_folders_route(
    db: Annotated[Session, Depends(get_session)],
):
    items = list_root_folders(db)
    return RootFolderListResponse(items=[RootFolderResponse(**i) for i in items])


@router.post(
    "/root-folders",
    response_model=RootFolderResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def add_root_folder_route(
    body: AddRootFolderBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        folder = add_root_folder(
            db,
            body.path,
            data_dir=request.app.state.settings.data_dir,
            create=body.create,
        )
    except RootFolderInvalidError as exc:
        content: dict[str, object] = {"detail": str(exc)}
        if exc.code is not None:
            content["code"] = exc.code
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=content,
        )
    except RootFolderConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Path already registered",
        ) from None
    db.commit()
    clear_cache()
    db.refresh(folder)
    usage = shutil.disk_usage(folder.path)
    return RootFolderResponse(
        id=folder.id,
        path=folder.path,
        accessible=True,
        free_space=usage.free,
        total_space=usage.total,
    )


class ArrAppBody(BaseModel):
    model_config = ConfigDict(strict=True)

    kind: Literal["radarr", "sonarr"]
    base_url: str = Field(min_length=1, max_length=2000)
    api_key: str = Field(min_length=1, max_length=200)

    @field_validator("base_url")
    @classmethod
    def base_url_scheme(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return value


class ArrImportBody(BaseModel):
    model_config = ConfigDict(strict=True)

    apps: list[ArrAppBody] = Field(min_length=1, max_length=2)
    dry_run: bool = True

    @field_validator("apps")
    @classmethod
    def apps_unique(cls, value: list[ArrAppBody]) -> list[ArrAppBody]:
        kinds = [app.kind for app in value]
        if len(kinds) != len(set(kinds)):
            raise ValueError("each app at most once")
        return value


class ArrImportRowOut(BaseModel):
    path: str
    sources: list[str]
    status: str


class ArrImportErrorOut(BaseModel):
    app: str
    kind: str


class ArrImportResponse(BaseModel):
    rows: list[ArrImportRowOut]
    added: list[str]
    errors: list[ArrImportErrorOut]


def get_arr_fetcher() -> Fetcher:
    return default_fetcher


@router.post(
    "/root-folders/import/arr",
    response_model=ArrImportResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def import_arr_root_folders(
    body: ArrImportBody,
    db: Annotated[Session, Depends(get_session)],
    fetcher: Annotated[Fetcher, Depends(get_arr_fetcher)],
):
    found: dict[str, list[str]] = {}
    errors: list[ArrImportErrorOut] = []
    for app in body.apps:
        try:
            found[app.kind] = fetch_root_folders(
                app.kind, app.base_url, app.api_key, fetcher=fetcher
            )
        except ArrImportError as exc:
            errors.append(ArrImportErrorOut(app=exc.app, kind=exc.kind))
    rows = plan_root_folders(db, found)
    if body.dry_run:
        added: list[str] = []
    else:
        added = [row.path for row in apply_root_folders(db, rows)]
        db.commit()
        clear_cache()
    return ArrImportResponse(
        rows=[
            ArrImportRowOut(path=row.path, sources=list(row.sources), status=row.status)
            for row in rows
        ],
        added=added,
        errors=errors,
    )


@router.delete(
    "/root-folders/{folder_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_root_folder_route(
    folder_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    try:
        delete_root_folder(db, folder_id)
    except RootFolderNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Root folder not found",
        ) from None
    except RootFolderInUseError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Root folder is in use by a title",
        ) from None
    db.commit()
    clear_cache()


@router.get(
    "/wanted",
    response_model=WantedListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_wanted_route(
    db: Annotated[Session, Depends(get_session)],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Monitored movies with no MediaFile, ordered by name then id."""
    subq = (
        select(MediaFile.id)
        .where(MediaFile.title_id == Title.id)
        .limit(1)
    )
    stmt = (
        select(Title)
        .where(
            Title.type == TitleType.MOVIE,
            Title.monitored.is_(True),
                ~exists(subq),
        )
        .options(selectinload(Title.files))
        .order_by(func.lower(Title.name), Title.id)
    )
    count_stmt = select(func.count()).select_from(Title).where(
        Title.type == TitleType.MOVIE,
        Title.monitored.is_(True),
        ~exists(subq),
    )
    total = db.scalar(count_stmt) or 0
    stmt = stmt.limit(page_size).offset((page - 1) * page_size)
    titles = db.scalars(stmt).all()
    media_server = get_media_server_config(db)
    items = [_title_response(t, media_server=media_server) for t in titles]
    return WantedListResponse(items=items, total=total, page=page, page_size=page_size)


@router.post(
    "/titles/{title_id}/auto-search",
    response_model=AutoSearchResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def auto_search_title_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    """Enqueue an auto-search job for a title.

    Returns 404 when the title is missing.  For movies the job is
    enqueued with ``max_attempts=3`` unless a PENDING or RUNNING job
    already exists for that title.  For series, ``queue_series_searches``
    is called and ``queued`` reflects whether at least one episode job
    was enqueued.

    The job itself skips unavailable titles, so availability checking
    is intentionally deferred to the background job.
    """
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Title not found")
    if title.type is TitleType.MOVIE:
        busy = (
            db.query(Job)
            .filter(
                Job.name == "auto_search_title",
                Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]),
            )
            .all()
        )
        if any(j.payload.get("title_id") == title_id for j in busy):
            return AutoSearchResponse(queued=False)
        enqueue(db, "auto_search_title", {"title_id": title.id}, max_attempts=3)
        db.commit()
        return AutoSearchResponse(queued=True)
    else:
        from all_togetharr.decisions.auto_series import queue_series_searches

        queued_count = queue_series_searches(db, title)
        db.commit()
        return AutoSearchResponse(queued=queued_count > 0)


# ---------------------------------------------------------------------------
# Delete title routes (Issue #24 part B, Task 95a)
# ---------------------------------------------------------------------------


class DeletePreviewResponse(BaseModel):
    name: str
    type: TitleType
    file_count: int
    size_bytes: int
    folder: str | None
    active_downloads: int


class DeleteTitleResponse(BaseModel):
    deleted: list[str]
    leftovers: list[str]
    warning: str | None


def _build_client_for_title(
    request: Request,
    db: Session,
) -> DownloadClient | None:
    """Build the download client for title deletion.

    Returns None when no client is configured.  Raises
    DownloadClientError when the client config exists but building
    fails (bad password, etc.).
    """
    secret_box: SecretBox = request.app.state.secret_box
    return build_client(db, secret_box)


def _client_error_response(
    code: int, detail: str, error_kind: str | None = None
) -> JSONResponse:
    """A flat error body matching the download routes' contract.

    The frontend reads ``detail`` and ``error_kind`` from the top level,
    exactly like ``_do_delete_download`` returns them.
    """
    content: dict[str, object] = {"detail": detail}
    if error_kind is not None:
        content["error_kind"] = error_kind
    return JSONResponse(status_code=code, content=content)


@router.get(
    "/titles/{title_id}/delete-preview",
    response_model=DeletePreviewResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_preview_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    """Preview what would be deleted for a title.

    Returns file count, total size, the title folder that DELETE with
    ``delete_files=true`` would remove (null for files-only or when a
    file is outside every root), and the number of active downloads.

    The folder comes from the SAME plan function the delete route runs,
    so the preview always matches what DELETE would do.
    """
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        )

    file_count = len(title.files)
    size_bytes = sum(f.size for f in title.files)

    # Same code path as the delete route (rule H).
    try:
        plan = build_deletion_plan(db, title)
        folder = plan.folder
    except FileOutsideRootError:
        # DELETE would answer 409 and delete nothing.
        folder = None

    # Count active downloads (those with a client_hash).
    active_downloads = db.query(Download).filter(
        Download.title_id == title_id,
        Download.client_hash.isnot(None),
    ).count()

    return DeletePreviewResponse(
        name=title.name,
        type=title.type,
        file_count=file_count,
        size_bytes=size_bytes,
        folder=folder,
        active_downloads=active_downloads,
    )


@router.delete(
    "/titles/{title_id}",
    response_model=DeleteTitleResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_title_route(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    delete_files: Annotated[bool, Query(ge=0, le=1)] = False,
):
    """Delete a title completely.

    Admin only – managers and requesters receive 403.

    If ``delete_files=true`` the title's files are deleted from disk
    through the safe plan in :mod:`all_togetharr.catalog.title_removal`.
    On success returns 200 JSON ``{"deleted": [...], "leftovers": [...],
    "warning": str | null}`` — ``warning`` is set when files could not be
    removed (e.g. a sidecar owned by another app).  Error bodies are flat:
    ``{"detail": "..."}``, plus ``error_kind`` (``client_<kind>``) on 502,
    matching the download-delete contract.
    """
    try:
        client = _build_client_for_title(request, db)
    except DownloadClientError as exc:
        return _client_error_response(
            status.HTTP_502_BAD_GATEWAY,
            exc.detail or str(exc),
            f"client_{exc.kind}",
        )

    try:
        if client is not None:
            with client:
                result = delete_title(db, title_id, client, delete_files=delete_files)
        else:
            result = delete_title(db, title_id, client, delete_files=delete_files)
    except TitleNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        ) from None
    except ClientError as exc:
        # kind already carries the "client_" prefix (set in removal.py).
        db.rollback()
        return _client_error_response(
            status.HTTP_502_BAD_GATEWAY, exc.detail, exc.kind,
        )
    except FileOutsideRootError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except TitleDeletionError as exc:
        # delete_title already rolled the DB back and logged the paths
        # deleted before the failure; surface a readable 500.
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=exc.detail,
        ) from None
    return DeleteTitleResponse(
        deleted=result["deleted"],
        leftovers=result["leftovers"],
        warning=result["warning"],
    )


def tmdb_error_handler(request: Request, exc: TmdbError) -> JSONResponse:
    status_map = {
        TmdbErrorKind.NOT_FOUND: status.HTTP_404_NOT_FOUND,
        TmdbErrorKind.NOT_CONFIGURED: status.HTTP_503_SERVICE_UNAVAILABLE,
        TmdbErrorKind.RATE_LIMITED: status.HTTP_503_SERVICE_UNAVAILABLE,
        TmdbErrorKind.UNAUTHORIZED: status.HTTP_502_BAD_GATEWAY,
        TmdbErrorKind.NETWORK: status.HTTP_502_BAD_GATEWAY,
        TmdbErrorKind.BAD_RESPONSE: status.HTTP_502_BAD_GATEWAY,
    }
    http_status = status_map[exc.kind]
    body = {"detail": str(exc), "code": exc.kind}
    response = JSONResponse(status_code=http_status, content=body)
    if exc.retry_after is not None:
        response.headers["retry-after"] = str(exc.retry_after)
    return response
