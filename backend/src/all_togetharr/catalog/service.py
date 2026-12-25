"""Catalog business logic."""

import os
import shutil
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from all_togetharr.catalog.history import HistoryEventType, record_event
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    MonitorOption,
    RootFolder,
    Season,
    SeriesType,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.monitoring import apply_monitor_option
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.decisions.service import get_default_profile_id
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.requests.models import MediaRequest, RequestStatus


class TitleStatusFilter(StrEnum):
    REQUESTED = "requested"
    APPROVED = "approved"
    SEARCHING = "searching"
    DOWNLOADING = "downloading"
    IMPORTING = "importing"
    AVAILABLE = "available"
    MISSING = "missing"


class TitleSort(StrEnum):
    NAME = "name"
    YEAR = "year"
    ADDED_AT = "added_at"


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class TitleExistsError(Exception):
    pass


class RootFolderConflictError(Exception):
    pass


class RootFolderInUseError(Exception):
    pass


class RootFolderNotFoundError(Exception):
    pass


class RootFolderInvalidError(Exception):
    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


class AddTitleValidationError(Exception):
    pass


FOLDER_MISSING_CODE = "folder_missing"
MISSING_INSIDE_DATA_MESSAGE = "This folder doesn't exist yet."
MISSING_OUTSIDE_DATA_MESSAGE = (
    "This folder doesn't exist on the server. Create it there first, then add it here."
)
CREATE_OUTSIDE_DATA_MESSAGE = "Folders can only be created inside the data folder."
CREATE_FAILED_MESSAGE = (
    "Couldn't create the folder. Check the path and that the server allows writing there."
)


def _strictly_inside_data_dir(normalized: str, data_dir: Path | str) -> bool:
    """True only when the real path (links resolved) is below the real data folder."""
    try:
        real_target = Path(normalized).resolve()
        real_data = Path(data_dir).resolve()
    except (OSError, RuntimeError, ValueError):
        return False
    return real_target != real_data and real_target.is_relative_to(real_data)


def add_root_folder(
    session: Session,
    path: str,
    *,
    data_dir: Path | str | None = None,
    create: bool = False,
) -> RootFolder:
    normalized = os.path.normpath(path)
    if not os.path.isabs(normalized):
        raise RootFolderInvalidError("Path must be absolute")

    try:
        exists = os.path.lexists(normalized)
    except (OSError, ValueError):
        exists = False
    inside = data_dir is not None and _strictly_inside_data_dir(normalized, data_dir)

    if create and not inside:
        if data_dir is not None and not exists:
            raise RootFolderInvalidError(MISSING_OUTSIDE_DATA_MESSAGE)
        raise RootFolderInvalidError(CREATE_OUTSIDE_DATA_MESSAGE)

    if not exists:
        if create:
            try:
                os.makedirs(normalized, exist_ok=True)
            except (OSError, ValueError):
                raise RootFolderInvalidError(CREATE_FAILED_MESSAGE) from None
        elif data_dir is not None:
            if inside:
                raise RootFolderInvalidError(
                    MISSING_INSIDE_DATA_MESSAGE, code=FOLDER_MISSING_CODE
                )
            raise RootFolderInvalidError(MISSING_OUTSIDE_DATA_MESSAGE)
        else:
            raise RootFolderInvalidError("Path must be a directory")

    if not os.path.isdir(normalized):
        raise RootFolderInvalidError("Path must be a directory")
    if not os.access(normalized, os.W_OK):
        raise RootFolderInvalidError("Path must be writable")

    folder = RootFolder(path=normalized)
    session.add(folder)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise RootFolderConflictError() from None
    return folder


def list_root_folders(session: Session) -> list[dict]:
    stmt = select(RootFolder).order_by(RootFolder.id.asc())
    folders = session.scalars(stmt).all()
    result = []
    for folder in folders:
        accessible = os.path.isdir(folder.path)
        free_space = None
        total_space = None
        if accessible:
            try:
                usage = shutil.disk_usage(folder.path)
                free_space = usage.free
                total_space = usage.total
            except OSError:
                free_space = None
                total_space = None
        result.append({
            "id": folder.id,
            "path": folder.path,
            "accessible": accessible,
            "free_space": free_space,
            "total_space": total_space,
        })
    return result


def delete_root_folder(session: Session, folder_id: int) -> RootFolder:
    folder = session.get(RootFolder, folder_id)
    if folder is None:
        raise RootFolderNotFoundError()

    has_titles = session.query(Title).filter(
        Title.root_folder_id == folder_id
    ).first()
    if has_titles is not None:
        raise RootFolderInUseError()

    session.delete(folder)
    return folder


def library_tmdb_ids(
    session: Session, title_type: TitleType, tmdb_ids: list[int]
) -> dict[int, int]:
    """Map tmdb_id -> Title.id for library titles of this type."""
    stmt = (
        select(Title.tmdb_id, Title.id)
        .where(Title.type == title_type)
        .where(Title.tmdb_id.in_(tmdb_ids))
    )
    return {tmdb_id: title_id for tmdb_id, title_id in session.execute(stmt).all()}


def add_title(
    session: Session,
    tmdb: TmdbClient,
    tmdb_id: int,
    title_type: TitleType,
    *,
    quality_profile_id: int | None = None,
    root_folder_id: int | None = None,
    status: TitleStatus = TitleStatus.REQUESTED,
    minimum_availability: str = "released",
    monitor: MonitorOption = MonitorOption.all,
    series_type: SeriesType = SeriesType.standard,
) -> Title:
    exists_stmt = select(Title).where(
        Title.tmdb_id == tmdb_id, Title.type == title_type
    )
    if session.scalar(exists_stmt) is not None:
        raise TitleExistsError()

    if quality_profile_id is not None:
        if session.get(QualityProfile, quality_profile_id) is None:
            raise AddTitleValidationError("Quality profile not found")
    else:
        quality_profile_id = get_default_profile_id(session)

    if root_folder_id is not None:
        if session.get(RootFolder, root_folder_id) is None:
            raise AddTitleValidationError("Root folder not found")
    else:
        ids = session.scalars(select(RootFolder.id).limit(2)).all()
        if len(ids) == 1:
            root_folder_id = ids[0]

    details = tmdb.details(tmdb_id, title_type)

    rd = details.release_dates
    in_cinemas_at = rd.in_cinemas if rd else None
    digital_release_at = rd.digital if rd else None
    physical_release_at = rd.physical if rd else None

    title = Title(
        type=title_type,
        tmdb_id=details.tmdb_id,
        tvdb_id=details.tvdb_id,
        imdb_id=details.imdb_id,
        name=details.name,
        year=details.year,
        overview=details.overview,
        poster_path=details.poster_path,
        backdrop_path=details.backdrop_path,
        runtime_minutes=details.runtime_minutes,
        origin_country=details.origin_country,
        quality_profile_id=quality_profile_id,
        root_folder_id=root_folder_id,
        status=status,
        in_cinemas_at=in_cinemas_at,
        digital_release_at=digital_release_at,
        physical_release_at=physical_release_at,
        minimum_availability=minimum_availability,
    )

    for season_data in details.seasons:
        season = Season(season_number=season_data.season_number)
        for ep_data in season_data.episodes:
            ep = Episode(
                episode_number=ep_data.episode_number,
                name=ep_data.name,
                air_date=ep_data.air_date,
            )
            season.episodes.append(ep)
        title.seasons.append(season)

    if title_type is TitleType.SERIES:
        title.series_status = details.series_status
        title.series_type = series_type.value
        apply_monitor_option(title, monitor, datetime.now(UTC).date())

    session.add(title)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        if session.scalar(exists_stmt) is not None:
            raise TitleExistsError() from None
        raise

    record_event(session, title.id, HistoryEventType.ADDED, {
        "tmdb_id": details.tmdb_id,
        "name": details.name,
    })

    return title


def list_titles(
    session: Session,
    *,
    page: int,
    page_size: int,
    title_type: TitleType | None = None,
    status: TitleStatus | TitleStatusFilter | None = None,
    q: str | None = None,
    sort: TitleSort = TitleSort.NAME,
    order: SortOrder = SortOrder.ASC,
) -> tuple[list[Title], int]:
    filters = []
    if title_type is not None:
        filters.append(Title.type == title_type)
    if status == TitleStatusFilter.MISSING:
        today = datetime.now(UTC).date()
        has_movie_file = exists(select(1).where(MediaFile.title_id == Title.id))
        has_missing_ep = exists(
            select(1).where(
                Episode.title_id == Title.id,
                Episode.monitored.is_(True),
                Episode.air_date.is_not(None),
                Episode.air_date <= today,
                Episode.file_id.is_(None),
            )
        )
        filters.append(
            or_(
                and_(Title.type == TitleType.MOVIE, ~has_movie_file),
                and_(Title.type == TitleType.SERIES, has_missing_ep),
            )
        )
    elif status == TitleStatusFilter.REQUESTED:
        has_open_request = exists(
            select(1).where(
                MediaRequest.title_id == Title.id,
                MediaRequest.status != RequestStatus.available,
            )
        )
        filters.append(
            or_(
                Title.status == TitleStatus.REQUESTED,
                and_(Title.status != TitleStatus.AVAILABLE, has_open_request),
            )
        )
    elif status is not None:
        filters.append(Title.status == TitleStatus(status.value))
    if q is not None:
        filters.append(Title.name.icontains(q, autoescape=True))

    count = session.scalar(select(func.count()).select_from(Title).where(*filters))

    column = {
        TitleSort.NAME: func.lower(Title.name),
        TitleSort.YEAR: Title.year,
        TitleSort.ADDED_AT: Title.added_at,
    }[sort]
    direction = column.desc() if order == SortOrder.DESC else column.asc()

    stmt = (
        select(Title)
        .where(*filters)
        .options(selectinload(Title.files))
        .order_by(direction.nulls_last(), Title.id)
    )
    if page_size > 0:
        stmt = stmt.limit(page_size).offset((page - 1) * page_size)

    return list(session.scalars(stmt).all()), count


def get_title_with_episodes(session: Session, title_id: int) -> Title | None:
    stmt = (
        select(Title)
        .where(Title.id == title_id)
        .options(
            selectinload(Title.seasons).selectinload(Season.episodes),
            selectinload(Title.files),
        )
    )
    return session.scalar(stmt)
