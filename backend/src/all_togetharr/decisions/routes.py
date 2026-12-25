"""Quality definitions, quality profile and release search API routes."""

from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.decisions.episode_match import SearchScope
from all_togetharr.decisions.search import NoQualityProfileError, search_title
from all_togetharr.decisions.service import (
    CustomFormatExistsError,
    CustomFormatNotFoundError,
    CustomFormatValidationError,
    QualityProfileExistsError,
    QualityProfileNotFoundError,
    QualityProfileValidationError,
    ReleaseProfileExistsError,
    ReleaseProfileNotFoundError,
    ReleaseProfileValidationError,
    create_custom_format,
    create_profile,
    create_release_profile,
    delete_custom_format,
    delete_release_profile,
    get_custom_format,
    get_delay_profile,
    import_trash,
    list_custom_formats,
    list_profiles,
    list_quality_definitions,
    list_release_profiles,
    update_custom_format,
    update_profile,
    update_release_profile,
)
from all_togetharr.decisions.trash import to_trash
from all_togetharr.indexers.factory import CardigannFactory, get_cardigann_factory
from all_togetharr.indexers.routes import get_torznab_factory
from all_togetharr.indexers.torznab import TorznabClient
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretBox


class QualityDefinitionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    name: str
    min_mb_per_min: float
    max_mb_per_min: float | None


class QualityDefinitionListResponse(BaseModel):
    items: list[QualityDefinitionResponse]


class QualityProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    qualities: list[str]
    cutoff: str
    is_default: bool
    format_scores: dict[int, int] = {}
    min_format_score: int = 0
    cutoff_format_score: int = 0


class QualityProfileListResponse(BaseModel):
    items: list[QualityProfileResponse]


class ProfileBody(BaseModel):
    name: str = Field(min_length=1)
    qualities: list[str]
    cutoff: str
    format_scores: dict[int, int] = {}
    min_format_score: int = 0
    cutoff_format_score: int = 0


class CustomFormatResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    include_when_renaming: bool
    specifications: list[dict]
    created_at: datetime
    updated_at: datetime


class CustomFormatListResponse(BaseModel):
    items: list[CustomFormatResponse]


class CustomFormatBody(BaseModel):
    name: str = Field(min_length=1)
    include_when_renaming: bool = False
    specifications: list[dict]


class ReleaseProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    must_contain: list[str]
    must_not_contain: list[str]
    enabled: bool
    created_at: datetime
    updated_at: datetime


class ReleaseProfileListResponse(BaseModel):
    items: list[ReleaseProfileResponse]


class ReleaseProfileBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    must_contain: list[str] = []
    must_not_contain: list[str] = []
    enabled: bool = True


class TrashImportItem(BaseModel):
    id: int
    name: str
    created: bool


class TrashSkippedSpec(BaseModel):
    format: str
    name: str | None
    implementation: str | None


class TrashImportResponse(BaseModel):
    items: list[TrashImportItem]
    skipped: list[TrashSkippedSpec]


router = APIRouter(prefix="/api/v1", tags=["qualities"])


@router.get(
    "/qualities",
    response_model=QualityDefinitionListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_qualities(
    db: Annotated[Session, Depends(get_session)],
):
    definitions = list_quality_definitions(db)
    return QualityDefinitionListResponse(
        items=[QualityDefinitionResponse.model_validate(d) for d in definitions],
    )


@router.get(
    "/quality-profiles",
    response_model=QualityProfileListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_quality_profiles(
    db: Annotated[Session, Depends(get_session)],
):
    profiles = list_profiles(db)
    return QualityProfileListResponse(
        items=[QualityProfileResponse.model_validate(p) for p in profiles],
    )


@router.post(
    "/quality-profiles",
    response_model=QualityProfileResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def create_quality_profile(
    body: ProfileBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        profile = create_profile(
            db,
            name=body.name,
            qualities=body.qualities,
            cutoff=body.cutoff,
            format_scores=body.format_scores,
            min_format_score=body.min_format_score,
            cutoff_format_score=body.cutoff_format_score,
        )
    except QualityProfileExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Profile name already exists",
        ) from None
    except QualityProfileValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(profile)
    return QualityProfileResponse.model_validate(profile)


@router.put(
    "/quality-profiles/{profile_id}",
    response_model=QualityProfileResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_quality_profile(
    profile_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: ProfileBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        profile = update_profile(
            db,
            profile_id,
            name=body.name,
            qualities=body.qualities,
            cutoff=body.cutoff,
            format_scores=body.format_scores,
            min_format_score=body.min_format_score,
            cutoff_format_score=body.cutoff_format_score,
        )
    except QualityProfileExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Profile name already exists",
        ) from None
    except QualityProfileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quality profile not found",
        ) from None
    except QualityProfileValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(profile)
    return QualityProfileResponse.model_validate(profile)


# ------------------------------------------------------------------
# Custom formats
# ------------------------------------------------------------------


@router.get(
    "/custom-formats",
    response_model=CustomFormatListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_custom_formats_route(
    db: Annotated[Session, Depends(get_session)],
):
    formats = list_custom_formats(db)
    return CustomFormatListResponse(
        items=[CustomFormatResponse.model_validate(f) for f in formats],
    )


@router.post(
    "/custom-formats",
    response_model=CustomFormatResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def create_custom_format_route(
    body: CustomFormatBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        fmt = create_custom_format(
            db,
            name=body.name,
            include_when_renaming=body.include_when_renaming,
            specifications=body.specifications,
        )
    except CustomFormatExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Format name already exists",
        ) from None
    except CustomFormatValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(fmt)
    return CustomFormatResponse.model_validate(fmt)


@router.put(
    "/custom-formats/{format_id}",
    response_model=CustomFormatResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_custom_format_route(
    format_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: CustomFormatBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        fmt = update_custom_format(
            db,
            format_id,
            name=body.name,
            include_when_renaming=body.include_when_renaming,
            specifications=body.specifications,
        )
    except CustomFormatExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Format name already exists",
        ) from None
    except CustomFormatNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Custom format not found",
        ) from None
    except CustomFormatValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(fmt)
    return CustomFormatResponse.model_validate(fmt)


@router.delete(
    "/custom-formats/{format_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_custom_format_route(
    format_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    try:
        delete_custom_format(db, format_id)
    except CustomFormatNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Custom format not found",
        ) from None
    db.commit()
    return None


@router.post(
    "/custom-formats/import",
    response_model=TrashImportResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def import_trash_route(
    body: dict | list[dict],
    db: Annotated[Session, Depends(get_session)],
):
    objects = [body] if isinstance(body, dict) else body
    try:
        items, skipped = import_trash(db, objects)
    except (ValueError, CustomFormatValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    return TrashImportResponse(items=items, skipped=skipped)


@router.get(
    "/custom-formats/{format_id}/export",
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def export_custom_format_route(
    format_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    fmt = get_custom_format(db, format_id)
    if fmt is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Custom format not found",
        )
    return to_trash(fmt.name, fmt.include_when_renaming, fmt.specifications)


# ------------------------------------------------------------------
# Release profiles
# ------------------------------------------------------------------


@router.get(
    "/release-profiles",
    response_model=ReleaseProfileListResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def list_release_profiles_route(
    db: Annotated[Session, Depends(get_session)],
):
    profiles = list_release_profiles(db)
    return ReleaseProfileListResponse(
        items=[
            ReleaseProfileResponse.model_validate(p) for p in profiles
        ],
    )


@router.post(
    "/release-profiles",
    response_model=ReleaseProfileResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def create_release_profile_route(
    body: ReleaseProfileBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        profile = create_release_profile(
            db,
            name=body.name,
            must_contain=body.must_contain,
            must_not_contain=body.must_not_contain,
            enabled=body.enabled,
        )
    except ReleaseProfileExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Profile name already exists",
        ) from None
    except ReleaseProfileValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(profile)
    return ReleaseProfileResponse.model_validate(profile)


@router.put(
    "/release-profiles/{profile_id}",
    response_model=ReleaseProfileResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_release_profile_route(
    profile_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: ReleaseProfileBody,
    db: Annotated[Session, Depends(get_session)],
):
    try:
        profile = update_release_profile(
            db,
            profile_id,
            name=body.name,
            must_contain=body.must_contain,
            must_not_contain=body.must_not_contain,
            enabled=body.enabled,
        )
    except ReleaseProfileExistsError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Profile name already exists",
        ) from None
    except ReleaseProfileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Release profile not found",
        ) from None
    except ReleaseProfileValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    db.commit()
    db.refresh(profile)
    return ReleaseProfileResponse.model_validate(profile)


@router.delete(
    "/release-profiles/{profile_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_release_profile_route(
    profile_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    try:
        delete_release_profile(db, profile_id)
    except ReleaseProfileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Release profile not found",
        ) from None
    db.commit()
    return None


# ------------------------------------------------------------------
# Release search
# ------------------------------------------------------------------


class ReleaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    indexer_id: int
    indexer_name: str
    guid: str
    name: str
    size_bytes: int
    seeders: int | None = None
    peers: int | None = None
    quality: str | None = None
    published_at: datetime | None = None
    flags: list[str]
    info_url: str | None = None
    has_magnet: bool
    accepted: bool
    score: int
    format_score: int
    matched_formats: list[str]
    rejections: list[dict]
    search_season: int | None = None
    search_episode: int | None = None
    episode_ids: list[int] | None = None
    season_pack: bool | None = None


class IndexerHealthResponse(BaseModel):
    id: int
    name: str
    ok: bool
    error_kind: str | None = None
    result_count: int


class SearchResponse(BaseModel):
    title_id: int
    searched_at: datetime | None = None
    cached: bool
    indexers: list[IndexerHealthResponse]
    releases: list[ReleaseResponse]


@router.get(
    "/titles/{title_id}/releases",
    response_model=SearchResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def search_releases(
    title_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    torznab_factory: Annotated[
        Callable[[str, str], TorznabClient],
        Depends(get_torznab_factory),
    ],
    cardigann_factory: Annotated[
        CardigannFactory | None,
        Depends(get_cardigann_factory),
    ],
    refresh: Annotated[bool, Query()] = False,
    season: Annotated[int | None, Query(ge=0, le=1000)] = None,
    episode: Annotated[int | None, Query(ge=0, le=10000)] = None,
):
    title = db.get(Title, title_id)
    if title is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Title not found",
        )
    if title.type == TitleType.SERIES:
        if season is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="season is required for series",
            )
        if episode is not None and season is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="season is required for series",
            )
        scope = SearchScope(season=season, episode=episode)
    else:
        if season is not None or episode is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="season and episode only apply to series",
            )
        scope = None

    secret_box: SecretBox = request.app.state.secret_box

    try:
        result = search_title(
            db, title,
            secret_box=secret_box,
            torznab_factory=torznab_factory,
            cardigann_factory=cardigann_factory,
            refresh=refresh,
            scope=scope,
        )
    except NoQualityProfileError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No quality profile available",
        ) from None
    db.commit()

    return SearchResponse(
        title_id=result["title_id"],
        searched_at=result["searched_at"],
        cached=result["cached"],
        indexers=[
            IndexerHealthResponse.model_validate(i) for i in result["indexers"]
        ],
        releases=[
            ReleaseResponse.model_validate(r) for r in result["releases"]
        ],
    )


# ------------------------------------------------------------------
# Delay profile
# ------------------------------------------------------------------


class DelayProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    delay_minutes: int
    bypass_if_highest_quality: bool
    updated_at: datetime


class DelayProfileBody(BaseModel):
    delay_minutes: int = Field(ge=0, le=10080)
    bypass_if_highest_quality: bool = False


@router.get(
    "/delay-profile",
    response_model=DelayProfileResponse,
    dependencies=[Depends(require_role(Role.MANAGER))],
)
def get_delay_profile_route(
    db: Annotated[Session, Depends(get_session)],
):
    profile = get_delay_profile(db)
    return DelayProfileResponse(
        delay_minutes=profile.delay_minutes,
        bypass_if_highest_quality=profile.bypass_if_highest_quality,
        updated_at=profile.updated_at,
    )


@router.put(
    "/delay-profile",
    response_model=DelayProfileResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_delay_profile_route(
    body: DelayProfileBody,
    db: Annotated[Session, Depends(get_session)],
):
    profile = get_delay_profile(db)
    profile.delay_minutes = body.delay_minutes
    profile.bypass_if_highest_quality = body.bypass_if_highest_quality
    db.commit()
    db.refresh(profile)
    return DelayProfileResponse(
        delay_minutes=profile.delay_minutes,
        bypass_if_highest_quality=profile.bypass_if_highest_quality,
        updated_at=profile.updated_at,
    )
