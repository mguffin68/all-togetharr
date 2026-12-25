"""Import list API routes (Task 165g, Gitea #79)."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import MinimumAvailability, MonitorOption, RootFolder
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.import_lists.models import IMPORT_LIST_KINDS, ImportList
from all_togetharr.import_lists.sync import run_list
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.service import get_media_server_config
from all_togetharr.metadata.tmdb import TmdbError, client_from_settings
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.requests.service import load_defaults

router = APIRouter(prefix="/api/v1/import-lists", tags=["import-lists"])

ListId = Annotated[int, Path(gt=0, le=2147483647)]

_TMDB_LIST_URL = re.compile(r"/list/([0-9]+)")
_SOURCE_DIGITS = re.compile(r"[0-9]{1,12}")
_JF_HEX32 = re.compile(r"[0-9a-f]{32}")
_JF_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def normalise_source(kind: str, source: str) -> str:
    """Normalise a list source; raises 422 when it does not fit the kind."""
    source = source.strip()
    if kind == "tmdb_list":
        match = _TMDB_LIST_URL.search(source)
        candidate = match.group(1) if match else source
        if not _SOURCE_DIGITS.fullmatch(candidate):
            raise HTTPException(422, detail="Invalid source for tmdb_list")
        return candidate
    if kind == "jellyfin_favorites":
        candidate = source.lower()
        if not (_JF_HEX32.fullmatch(candidate) or _JF_UUID.fullmatch(candidate)):
            raise HTTPException(422, detail="Invalid source for jellyfin_favorites")
        return candidate
    raise HTTPException(422, detail=f"Invalid source for {kind}")


class ImportListResponse(BaseModel):
    id: int
    name: str
    kind: str
    enabled: bool
    source: str
    quality_profile_id: int | None
    movie_root_folder_id: int | None
    series_root_folder_id: int | None
    monitor: str
    minimum_availability: str
    search_on_add: bool
    sync_interval_hours: int
    last_synced_at: str | None
    last_error: str | None
    last_added: int
    created_at: str | None


class ImportListCreate(BaseModel):
    name: str
    kind: str
    source: str
    enabled: bool = True
    quality_profile_id: int | None = None
    movie_root_folder_id: int | None = None
    series_root_folder_id: int | None = None
    monitor: str = "all"
    minimum_availability: str = "released"
    search_on_add: bool = False
    sync_interval_hours: int = 12


class ImportListUpdate(BaseModel):
    name: str | None = None
    source: str | None = None
    enabled: bool | None = None
    quality_profile_id: int | None = None
    movie_root_folder_id: int | None = None
    series_root_folder_id: int | None = None
    monitor: str | None = None
    minimum_availability: str | None = None
    search_on_add: bool | None = None
    sync_interval_hours: int | None = None


def get_jellyfin_factory():
    return JellyfinClient


def get_tmdb_factory(
    request: Request, db: Annotated[Session, Depends(get_session)]
):
    def factory():
        return client_from_settings(
            SettingsStore(db, request.app.state.secret_box),
            base_url=request.app.state.settings.tmdb_base_url,
        )

    return factory


def _response(lst: ImportList) -> ImportListResponse:
    return ImportListResponse(
        id=lst.id,
        name=lst.name,
        kind=lst.kind,
        enabled=lst.enabled,
        source=lst.source,
        quality_profile_id=lst.quality_profile_id,
        movie_root_folder_id=lst.movie_root_folder_id,
        series_root_folder_id=lst.series_root_folder_id,
        monitor=lst.monitor,
        minimum_availability=lst.minimum_availability,
        search_on_add=lst.search_on_add,
        sync_interval_hours=lst.sync_interval_hours,
        last_synced_at=lst.last_synced_at.isoformat() if lst.last_synced_at else None,
        last_error=lst.last_error,
        last_added=lst.last_added,
        created_at=lst.created_at.isoformat() if lst.created_at else None,
    )


def _check_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 100:
        raise HTTPException(422, detail="Name must be 1-100 characters")
    return name


def _check_monitor(monitor: str) -> str:
    if monitor not in [option.value for option in MonitorOption]:
        raise HTTPException(422, detail=f"Invalid monitor: {monitor}")
    return monitor


def _check_availability(value: str) -> str:
    if value not in [option.value for option in MinimumAvailability]:
        raise HTTPException(422, detail=f"Invalid minimum_availability: {value}")
    return value


def _check_interval(hours: int) -> int:
    if not 1 <= hours <= 168:
        raise HTTPException(422, detail="sync_interval_hours must be 1-168")
    return hours


def _check_quality_profile(db: Session, profile_id: int) -> None:
    if db.get(QualityProfile, profile_id) is None:
        raise HTTPException(422, detail=f"Quality profile {profile_id} not found")


def _check_root_folder(db: Session, folder_id: int) -> None:
    if db.get(RootFolder, folder_id) is None:
        raise HTTPException(422, detail=f"Root folder {folder_id} not found")


@router.get(
    "/jellyfin-users",
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def list_jellyfin_users(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    jellyfin_factory: Annotated[Callable[..., object], Depends(get_jellyfin_factory)],
):
    config = get_media_server_config(db)
    if config is None:
        raise HTTPException(409, detail="Jellyfin is not set up")
    if config.kind != "jellyfin":
        raise HTTPException(409, detail="Jellyfin is not the active media server")
    if not config.enabled:
        raise HTTPException(409, detail="Jellyfin is not set up")
    try:
        api_key = request.app.state.secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        raise HTTPException(502, detail="Jellyfin: unauthorized") from None
    try:
        with jellyfin_factory(config.base_url, api_key) as client:
            users = client.list_users()
    except JellyfinError as exc:
        raise HTTPException(502, detail=f"Jellyfin: {exc.kind}") from exc
    return {"items": users}


@router.get(
    "",
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def list_import_lists(db: Annotated[Session, Depends(get_session)]):
    lists = db.scalars(select(ImportList).order_by(ImportList.id)).all()
    return {"items": [_response(lst) for lst in lists]}


@router.post(
    "",
    status_code=201,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def create_import_list(
    body: ImportListCreate, db: Annotated[Session, Depends(get_session)]
):
    name = _check_name(body.name)
    if body.kind not in IMPORT_LIST_KINDS:
        raise HTTPException(422, detail=f"Invalid kind: {body.kind}")
    source = normalise_source(body.kind, body.source)
    if body.quality_profile_id is not None:
        _check_quality_profile(db, body.quality_profile_id)
    if body.movie_root_folder_id is not None:
        _check_root_folder(db, body.movie_root_folder_id)
    if body.series_root_folder_id is not None:
        _check_root_folder(db, body.series_root_folder_id)
    monitor = _check_monitor(body.monitor)
    availability = _check_availability(body.minimum_availability)
    interval = _check_interval(body.sync_interval_hours)
    if db.scalar(select(ImportList.id).where(ImportList.name == name)) is not None:
        raise HTTPException(409, detail="An import list with that name already exists")
    lst = ImportList(
        name=name,
        kind=body.kind,
        source=source,
        enabled=body.enabled,
        quality_profile_id=body.quality_profile_id,
        movie_root_folder_id=body.movie_root_folder_id,
        series_root_folder_id=body.series_root_folder_id,
        monitor=monitor,
        minimum_availability=availability,
        search_on_add=body.search_on_add,
        sync_interval_hours=interval,
    )
    db.add(lst)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409, detail="An import list with that name already exists"
        ) from None
    db.refresh(lst)
    return _response(lst)


@router.put(
    "/{list_id}",
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_import_list(
    list_id: ListId,
    body: ImportListUpdate,
    db: Annotated[Session, Depends(get_session)],
):
    lst = db.get(ImportList, list_id)
    if lst is None:
        raise HTTPException(404, detail="Import list not found")
    if body.name is not None:
        name = _check_name(body.name)
        duplicate = db.scalar(
            select(ImportList.id).where(
                ImportList.name == name, ImportList.id != lst.id
            )
        )
        if duplicate is not None:
            raise HTTPException(
                409, detail="An import list with that name already exists"
            )
        lst.name = name
    if body.source is not None:
        lst.source = normalise_source(lst.kind, body.source)
    if body.enabled is not None:
        lst.enabled = body.enabled
    if "quality_profile_id" in body.model_fields_set:
        if body.quality_profile_id is None:
            lst.quality_profile_id = None
        else:
            _check_quality_profile(db, body.quality_profile_id)
            lst.quality_profile_id = body.quality_profile_id
    if "movie_root_folder_id" in body.model_fields_set:
        if body.movie_root_folder_id is None:
            lst.movie_root_folder_id = None
        else:
            _check_root_folder(db, body.movie_root_folder_id)
            lst.movie_root_folder_id = body.movie_root_folder_id
    if "series_root_folder_id" in body.model_fields_set:
        if body.series_root_folder_id is None:
            lst.series_root_folder_id = None
        else:
            _check_root_folder(db, body.series_root_folder_id)
            lst.series_root_folder_id = body.series_root_folder_id
    if body.monitor is not None:
        lst.monitor = _check_monitor(body.monitor)
    if body.minimum_availability is not None:
        lst.minimum_availability = _check_availability(body.minimum_availability)
    if body.search_on_add is not None:
        lst.search_on_add = body.search_on_add
    if body.sync_interval_hours is not None:
        lst.sync_interval_hours = _check_interval(body.sync_interval_hours)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            409, detail="An import list with that name already exists"
        ) from None
    db.refresh(lst)
    return _response(lst)


@router.delete(
    "/{list_id}",
    status_code=204,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_import_list(
    list_id: ListId, db: Annotated[Session, Depends(get_session)]
):
    lst = db.get(ImportList, list_id)
    if lst is None:
        raise HTTPException(404, detail="Import list not found")
    db.delete(lst)
    db.commit()


@router.post(
    "/{list_id}/sync",
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def sync_import_list(
    list_id: ListId,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    tmdb_factory: Annotated[Callable[[], object], Depends(get_tmdb_factory)],
    jellyfin_factory: Annotated[Callable[..., object], Depends(get_jellyfin_factory)],
):
    lst = db.get(ImportList, list_id)
    if lst is None:
        raise HTTPException(404, detail="Import list not found")
    try:
        tmdb = tmdb_factory()
    except TmdbError as exc:
        lst.last_error = exc.kind.value
        db.commit()
        return _response(lst)
    with tmdb:
        run_list(
            db,
            lst,
            tmdb=tmdb,
            secret_box=request.app.state.secret_box,
            jellyfin_factory=jellyfin_factory,
            defaults=load_defaults(SettingsStore(db, request.app.state.secret_box)),
        )
    db.refresh(lst)
    return _response(lst)