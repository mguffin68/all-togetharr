"""Request defaults, validation helpers, and availability marking."""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    TitleType,
)
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.models import MediaRequest, RequestStatus

if TYPE_CHECKING:
    from all_togetharr.catalog.models import Title


@dataclass
class RequestDefaults:
    movie_quality_profile_id: int | None
    movie_root_folder_id: int | None
    series_quality_profile_id: int | None
    series_root_folder_id: int | None
    series_monitor: str


def load_defaults(store: SettingsStore) -> RequestDefaults:
    return RequestDefaults(
        movie_quality_profile_id=store.get("requests.movie_quality_profile_id"),
        movie_root_folder_id=store.get("requests.movie_root_folder_id"),
        series_quality_profile_id=store.get("requests.series_quality_profile_id"),
        series_root_folder_id=store.get("requests.series_root_folder_id"),
        series_monitor=store.get("requests.series_monitor"),
    )


def defaults_ready(db: Session, defaults: RequestDefaults, type: TitleType) -> bool:
    profile_id = (
        defaults.movie_quality_profile_id
        if type is TitleType.MOVIE
        else defaults.series_quality_profile_id
    )
    folder_id = (
        defaults.movie_root_folder_id
        if type is TitleType.MOVIE
        else defaults.series_root_folder_id
    )
    if profile_id is None or folder_id is None:
        return False
    if db.get(QualityProfile, profile_id) is None:
        return False
    if db.get(RootFolder, folder_id) is None:
        return False
    return True


def mark_available_requests(
    db: Session,
    title: "Title",
    *,
    now: datetime | None = None,
) -> list["MediaRequest"]:
    """Mark MediaRequest rows as ``available`` when the title is complete.

    Returns the list of rows that were changed (flushed but not committed).
    """
    if now is None:
        now = datetime.now(UTC)

    today = now.date()

    # Load all episodes for this title in a single query.
    from all_togetharr.catalog.models import Episode

    episodes_stmt = select(Episode).where(
        Episode.title_id == title.id,
    )
    episodes = list(db.scalars(episodes_stmt).all())

    rows = list(db.scalars(
        select(MediaRequest).where(
            MediaRequest.title_id == title.id,
            MediaRequest.status == RequestStatus.requested,
        )
    ).all())

    if not rows:
        return []

    # Build season -> aired monitored episodes with file_id
    season_airs: dict[int, list[Episode]] = {}
    for ep in episodes:
        if ep.monitored and ep.air_date is not None and ep.air_date <= today:
            sn = ep.season_number
            if sn not in season_airs:
                season_airs[sn] = []
            season_airs[sn].append(ep)

    def is_complete(seasons_list: list[int] | None) -> bool:
        if title.type is TitleType.MOVIE:
            return db.scalar(
                select(exists().select_from(MediaFile).where(
                    MediaFile.title_id == title.id
                ))
            ) is True

        # Series
        if seasons_list is not None:
            # Specific seasons listed
            for sn in seasons_list:
                aired = season_airs.get(sn, [])
                if not aired:
                    return False
                if any(e.file_id is None for e in aired):
                    return False
            return True

        # Whole series (seasons is None)
        # Look at every season with number > 0 that has aired monitored episodes
        relevant_seasons = {sn for sn in season_airs if sn > 0}
        if not relevant_seasons:
            return False
        for sn in relevant_seasons:
            aired = season_airs[sn]
            if any(e.file_id is None for e in aired):
                return False
        return True

    changed: list[MediaRequest] = []
    for row in rows:
        if row.status != RequestStatus.requested:
            continue
        if is_complete(row.seasons):
            row.status = RequestStatus.available
            row.available_at = now
            changed.append(row)

    if changed:
        db.flush()

    return changed
