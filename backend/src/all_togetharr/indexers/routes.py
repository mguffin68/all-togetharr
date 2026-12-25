"""Indexer CRUD and test API routes (admin-only)."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.downloads.routes import (
    get_download_client_factory,
    get_release_fetcher,
)
from all_togetharr.indexers.cardigann import (
    CardigannDefinition,
    DefinitionError,
    SettingsField,
)
from all_togetharr.indexers.cardigann.probe import (
    CaptchaStore,
    ProbeResult,
    probe,
)
from all_togetharr.indexers.factory import (
    CardigannFactory,
    definition_loader,
    get_cardigann_factory,
)
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.service import record_failure, record_success
from all_togetharr.indexers.torznab import TorznabClient, TorznabError, TorznabErrorKind
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.logging import redact_tracker_keys
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger("all_togetharr.indexers.routes")


def get_torznab_factory(request: Request) -> Callable[[str, str], TorznabClient]:
    return lambda u, k: TorznabClient(u, k)


DefinitionLoader = Callable[[str], CardigannDefinition]


def get_definition_loader(request: Request) -> DefinitionLoader:
    """Use the app's definition store when wired, else read CONFIG_DIR/definitions."""
    store = getattr(request.app.state, "definition_store", None)
    if store is not None:
        return store.load
    return definition_loader(request.app.state.settings.config_dir)


def get_captcha_store(request: Request) -> CaptchaStore:
    """One pending-captcha store per app process."""
    store = getattr(request.app.state, "captcha_store", None)
    if store is None:
        store = CaptchaStore()
        request.app.state.captcha_store = store
    return store


def get_cardigann_prober(request: Request) -> Callable[..., ProbeResult]:
    """Probe factory wired to the app's Cardigann transports, when available."""
    factory = get_cardigann_factory(request)
    return partial(
        probe,
        transport=factory.transport if factory is not None else None,
        flaresolverr_transport=(
            factory.flaresolverr_transport if factory is not None else None
        ),
    )


def _run_probe(
    prober: Callable[..., ProbeResult],
    definition: CardigannDefinition,
    values: dict[str, str],
    url: str,
    db: Session,
    secret_box: SecretBox,
    captcha_store: CaptchaStore,
    token: str | None,
    code: str | None,
) -> ProbeResult:
    try:
        settings = SettingsStore(db, secret_box)
        kwargs = {
            "site_link": url,
            "captcha_store": captcha_store,
            "proxy": settings.get("indexers.proxy_url"),
            "flaresolverr_url": settings.get("indexers.flaresolverr_url"),
        }
        if token is not None and code is not None:
            kwargs["captcha_answer"] = (token, code)
        return prober(definition, values, **kwargs)
    except Exception as exc:
        # Log only the exception type: its text may contain a password.
        logger.error("Cardigann indexer test failed unexpectedly (%s)", type(exc).__name__)
        return ProbeResult(
            ok=False,
            login_ok=False,
            categories=[],
            modes=[],
            result_count=0,
            sample=[],
            error_kind="bad_response",
            detail="The indexer test failed unexpectedly",
        )


def _probe_response(
    result: ProbeResult, definition: CardigannDefinition
) -> "TestResponse":
    privacy = (
        definition.type
        if definition.type in ("public", "semi-private", "private")
        else None
    )
    return TestResponse(
        ok=result.ok,
        kind="cardigann",
        privacy=privacy,
        categories=result.categories,
        modes=result.modes,
        login_ok=result.login_ok,
        result_count=result.result_count,
        sample=result.sample,
        error_kind=result.error_kind,
        detail=result.detail,
        captcha=result.captcha,
    )


def _split_apikey(url: str) -> tuple[str, str | None]:
    """Return (url without apikey/t query params, the apikey or None)."""
    parts = urlsplit(url)
    key: str | None = None
    kept: list[tuple[str, str]] = []
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        lowered = name.lower()
        if lowered in ("apikey", "t"):
            if lowered == "apikey" and key is None:
                key = value
            continue
        kept.append((name, value))
    query = urlencode(kept)
    cleaned = urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
    return cleaned, key


SECRET_SETTING_NAMES = {"cookie", "apikey", "passkey", "rsskey"}


def _is_secret(field: SettingsField) -> bool:
    return field.type == "password" or field.name.lower() in SECRET_SETTING_NAMES


def _validate_settings(
    definition: CardigannDefinition, values: dict[str, str]
) -> tuple[dict[str, str], list[str]]:
    fields = [
        f
        for f in (definition.settings or [])
        if not (f.type or "").startswith("info")
    ]
    names = {f.name for f in fields}
    for key in values:
        if key not in names:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"settings.{key}: unknown setting",
            )
    for field in fields:
        value = values.get(field.name)
        if value is None:
            continue
        if field.type == "checkbox" and value not in ("true", "false"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"settings.{field.name}: must be true or false",
            )
        if field.type == "select":
            options = {str(k) for k in (field.options or {})}
            if value not in options:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"settings.{field.name}: not one of the options",
                )
    result: dict[str, str] = {}
    for field in fields:
        value = values.get(field.name)
        if value is not None:
            result[field.name] = value
            continue
        default = field.default
        if isinstance(default, bool):
            result[field.name] = "true" if default else "false"
        elif default is None:
            result[field.name] = ""
        else:
            result[field.name] = str(default)
    secret_names = [f.name for f in fields if _is_secret(f)]
    return result, secret_names


class SettingOut(BaseModel):
    name: str
    secret: bool
    has_value: bool
    value: str | None = None


def _settings_out(indexer: Indexer, box: SecretBox) -> list[SettingOut]:
    if indexer.kind != "cardigann" or not indexer.settings_encrypted:
        return []
    try:
        blob = json.loads(box.decrypt(indexer.settings_encrypted))
    except SecretDecryptError:
        return []
    values = blob.get("values") or {}
    secret_names = set(blob.get("secret") or [])
    out: list[SettingOut] = []
    for name in sorted(values):
        value = values[name]
        if name in secret_names:
            out.append(
                SettingOut(name=name, secret=True, has_value=bool(value), value=None)
            )
        else:
            out.append(
                SettingOut(
                    name=name, secret=False, has_value=bool(value), value=value
                )
            )
    return out


class IndexerBody(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str = Field(min_length=1, max_length=200)
    kind: Literal["torznab", "cardigann"] = "torznab"
    base_url: str | None = None
    api_key: str | None = Field(default=None, min_length=1)
    definition_file: str | None = None
    url: str | None = None
    settings: dict[str, str] | None = None
    categories: list[int] = Field(min_length=1)
    priority: int = Field(ge=1, le=50)
    enabled: bool
    query_limit_per_day: int | None = Field(default=None, ge=1)
    grab_limit_per_day: int | None = Field(default=None, ge=1)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str | None) -> str | None:
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v

    @field_validator("categories")
    @classmethod
    def validate_categories(cls, v: list[int]) -> list[int]:
        if any(c < 1 for c in v):
            raise ValueError("All categories must be positive integers")
        return v

    @model_validator(mode="after")
    def validate_kind_fields(self) -> "IndexerBody":
        if self.kind == "torznab":
            if self.base_url is not None:
                clean, key = _split_apikey(self.base_url)
                if key:
                    if self.api_key is None:
                        self.api_key = key
                    elif self.api_key != key:
                        raise ValueError(
                            "api_key does not match the apikey in base_url"
                        )
                self.base_url = clean
            if not self.base_url or not self.api_key:
                raise ValueError("base_url and api_key are required for torznab")
        else:
            if not self.definition_file or not self.url:
                raise ValueError("definition_file and url are required for cardigann")
            if self.base_url is not None or self.api_key is not None:
                raise ValueError("base_url and api_key must be None for cardigann")
        return self


class IndexerUpdateBody(BaseModel):
    model_config = ConfigDict(strict=True)

    name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = None
    api_key: str | None = Field(default=None, min_length=1)
    url: str | None = None
    settings: dict[str, str] | None = None
    categories: list[int] | None = Field(default=None, min_length=1)
    priority: int | None = Field(default=None, ge=1, le=50)
    enabled: bool | None = None
    query_limit_per_day: int | None = Field(default=None, ge=1)
    grab_limit_per_day: int | None = Field(default=None, ge=1)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str | None) -> str | None:
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v

    @field_validator("categories")
    @classmethod
    def validate_categories(cls, v: list[int] | None) -> list[int] | None:
        if v is not None and any(c < 1 for c in v):
            raise ValueError("All categories must be positive integers")
        return v

    @model_validator(mode="after")
    def split_url_apikey(self) -> "IndexerUpdateBody":
        if self.base_url is not None:
            clean, key = _split_apikey(self.base_url)
            if key:
                if self.api_key is None:
                    self.api_key = key
                elif self.api_key != key:
                    raise ValueError(
                        "api_key does not match the apikey in base_url"
                    )
            self.base_url = clean
        return self


class IndexerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    kind: str
    base_url: str | None = None
    has_api_key: bool
    definition_file: str | None = None
    definition_version: str | None = None
    url: str | None = None
    privacy: str | None = None
    protocol: str
    supports_search: bool
    supports_rss: bool
    request_delay_seconds: float
    categories: list[int]
    priority: int
    enabled: bool
    last_success_at: datetime | None = None
    last_error_kind: str | None = None
    consecutive_failures: int
    query_limit_per_day: int | None = None
    grab_limit_per_day: int | None = None
    disabled_until: datetime | None = None
    settings: list[SettingOut] = []


class TestResponse(BaseModel):
    ok: bool
    movie_search_params: list[str] | None = None
    tv_search_params: list[str] | None = None
    categories: list[int] | None = None
    error_kind: str | None = None
    detail: str | None = None
    kind: str | None = None
    privacy: str | None = None
    modes: list[str] | None = None
    login_ok: bool | None = None
    result_count: int | None = None
    sample: list[str] | None = None
    captcha: dict[str, str] | None = None

    @field_validator("detail")
    @classmethod
    def redact_detail(cls, value: str | None) -> str | None:
        """Never return a tracker secret, whichever branch built the detail."""
        return redact_tracker_keys(value) if value else value


class IndexerTestBody(BaseModel):
    model_config = ConfigDict(strict=True)

    kind: Literal["torznab", "cardigann"]
    base_url: str | None = None
    api_key: str | None = None
    definition_file: str | None = None
    url: str | None = None
    settings: dict[str, str] | None = None
    captcha_token: str | None = None
    captcha_code: str | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str | None) -> str | None:
        if v is not None and not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v

    @model_validator(mode="after")
    def validate_kind_fields(self) -> "IndexerTestBody":
        if self.kind == "torznab":
            if self.base_url is not None:
                clean, key = _split_apikey(self.base_url)
                if key:
                    if self.api_key is None:
                        self.api_key = key
                    elif self.api_key != key:
                        raise ValueError(
                            "api_key does not match the apikey in base_url"
                        )
                self.base_url = clean
            if not self.base_url or not self.api_key:
                raise ValueError("base_url and api_key are required for torznab")
        else:
            if not self.definition_file or not self.url:
                raise ValueError("definition_file and url are required for cardigann")
            if self.base_url is not None or self.api_key is not None:
                raise ValueError("base_url and api_key must be None for cardigann")
        return self


class SavedTestBody(BaseModel):
    model_config = ConfigDict(strict=True)

    captcha_token: str | None = None
    captcha_code: str | None = None


stats_router = APIRouter(
    prefix="/api/v1/indexers",
    tags=["indexers"],
    dependencies=[Depends(require_role(Role.MANAGER))],
)

router = APIRouter(
    prefix="/api/v1/indexers",
    tags=["indexers"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


def _build_response(indexer: Indexer, box: SecretBox) -> IndexerResponse:
    return IndexerResponse(
        id=indexer.id,
        name=indexer.name,
        kind=indexer.kind,
        base_url=_split_apikey(indexer.base_url)[0] if indexer.base_url else None,
        has_api_key=indexer.api_key_encrypted is not None,
        definition_file=indexer.definition_file,
        definition_version=indexer.definition_version,
        url=indexer.url,
        privacy=indexer.privacy,
        protocol=indexer.protocol,
        supports_search=indexer.supports_search,
        supports_rss=indexer.supports_rss,
        request_delay_seconds=indexer.request_delay_seconds,
        categories=indexer.categories,
        priority=indexer.priority,
        enabled=indexer.enabled,
        last_success_at=indexer.last_success_at,
        last_error_kind=indexer.last_error_kind,
        consecutive_failures=indexer.consecutive_failures,
        query_limit_per_day=indexer.query_limit_per_day,
        grab_limit_per_day=indexer.grab_limit_per_day,
        disabled_until=indexer.disabled_until,
        settings=_settings_out(indexer, box),
    )


def _find_indexer(db: Session, indexer_id: int) -> Indexer:
    indexer = db.get(Indexer, indexer_id)
    if indexer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Indexer not found",
        )
    return indexer


@router.get("", response_model=list[IndexerResponse])
def list_indexers(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
):
    indexers = (
        db.query(Indexer)
        .order_by(Indexer.priority, Indexer.name)
        .all()
    )
    return [_build_response(i, request.app.state.secret_box) for i in indexers]


class StatsItem(BaseModel):
    id: int
    name: str
    kind: str
    definition_file: str | None = None
    url: str | None = None
    privacy: str | None = None
    protocol: str
    category_count: int
    enabled: bool
    status: str
    disabled_until: datetime | None = None
    consecutive_failures: int
    last_error_kind: str | None = None
    last_success_at: datetime | None = None
    queries: int
    query_failures: int
    grabs: int
    grab_failures: int
    failure_rate: float
    avg_response_ms: int | None = None
    queries_last_24h: int
    grabs_last_24h: int
    query_limit_per_day: int | None = None
    grab_limit_per_day: int | None = None


class StatsResponse(BaseModel):
    days: int
    items: list[StatsItem]


class FailureItem(BaseModel):
    id: int
    kind: str
    error_kind: str | None = None
    error_message: str | None = None
    elapsed_ms: int | None = None
    created_at: datetime


class FailuresResponse(BaseModel):
    indexer_id: int
    days: int
    limit: int
    items: list[FailureItem]


@stats_router.get("/stats", response_model=StatsResponse)
def get_indexer_stats(
    db: Annotated[Session, Depends(get_session)],
    days: Annotated[int, Query(ge=1, le=90)] = 7,
):
    """Indexer statistics (MANAGER role)."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)

    twenty_four_h = now - timedelta(hours=24)
    if twenty_four_h.tzinfo is None:
        twenty_four_h = twenty_four_h.replace(tzinfo=UTC)

    indexers = (
        db.query(Indexer)
        .order_by(Indexer.priority, Indexer.name)
        .all()
    )

    items = []
    for idx in indexers:
        # Query+RSS events in window
        query_events = (
            db.query(IndexerEvent)
            .where(
                IndexerEvent.indexer_id == idx.id,
                IndexerEvent.kind.in_(("query", "rss")),
                IndexerEvent.created_at >= cutoff,
            )
            .order_by(IndexerEvent.id)
            .all()
        )
        query_failures = sum(1 for e in query_events if not e.ok)
        queries = len(query_events)

        # Grab events in window
        grab_events = (
            db.query(IndexerEvent)
            .where(
                IndexerEvent.indexer_id == idx.id,
                IndexerEvent.kind == "grab",
                IndexerEvent.created_at >= cutoff,
            )
            .order_by(IndexerEvent.id)
            .all()
        )
        grab_failures = sum(1 for e in grab_events if not e.ok)
        grabs = len(grab_events)

        # Failure rate: failed query+rss / total query+rss
        if queries > 0:
            failure_rate = round(query_failures / queries, 3)
        else:
            failure_rate = 0.0

        # Avg response MS: mean of ok query+rss elapsed_ms
        ok_query_events = [e for e in query_events if e.ok and e.elapsed_ms is not None]
        if ok_query_events:
            avg_response_ms = int(sum(e.elapsed_ms for e in ok_query_events) / len(ok_query_events))
        else:
            avg_response_ms = None

        # Last 24h counts
        queries_last_24h = sum(
            1 for e in query_events if e.created_at >= twenty_four_h
        )
        grabs_last_24h = sum(
            1 for e in grab_events if e.created_at >= twenty_four_h
        )

        # Status: disabled / backoff / failing / ok
        if not idx.enabled:
            status = "disabled"
        elif idx.disabled_until is not None:
            du = idx.disabled_until
            if du.tzinfo is None:
                du = du.replace(tzinfo=UTC)
            if du > now:
                status = "backoff"
            elif idx.consecutive_failures > 0:
                status = "failing"
            else:
                status = "ok"
        elif idx.consecutive_failures > 0:
            status = "failing"
        else:
            status = "ok"

        items.append(StatsItem(
            id=idx.id,
            name=idx.name,
            kind=idx.kind,
            definition_file=idx.definition_file,
            url=idx.url,
            privacy=idx.privacy,
            protocol=idx.protocol,
            category_count=len(idx.categories or []),
            enabled=idx.enabled,
            status=status,
            disabled_until=idx.disabled_until,
            consecutive_failures=idx.consecutive_failures,
            last_error_kind=idx.last_error_kind,
            last_success_at=idx.last_success_at,
            queries=queries,
            query_failures=query_failures,
            grabs=grabs,
            grab_failures=grab_failures,
            failure_rate=failure_rate,
            avg_response_ms=avg_response_ms,
            queries_last_24h=queries_last_24h,
            grabs_last_24h=grabs_last_24h,
            query_limit_per_day=idx.query_limit_per_day,
            grab_limit_per_day=idx.grab_limit_per_day,
        ))

    return StatsResponse(days=days, items=items)


@router.get("/{indexer_id}/failures", response_model=FailuresResponse)
def get_indexer_failures(
    indexer_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    days: Annotated[int, Query(ge=1, le=90)] = 7,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Recent failures for one indexer (ADMIN role)."""
    _find_indexer(db, indexer_id)
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=days)
    if cutoff.tzinfo is None:
        cutoff = cutoff.replace(tzinfo=UTC)

    events = (
        db.query(IndexerEvent)
        .where(
            IndexerEvent.indexer_id == indexer_id,
            IndexerEvent.ok.is_(False),
            IndexerEvent.created_at >= cutoff,
        )
        .order_by(IndexerEvent.created_at.desc(), IndexerEvent.id.desc())
        .limit(limit)
        .all()
    )

    return FailuresResponse(
        indexer_id=indexer_id,
        days=days,
        limit=limit,
        items=[
            FailureItem(
                id=event.id,
                kind=event.kind,
                error_kind=event.error_kind,
                error_message=event.error_message,
                elapsed_ms=event.elapsed_ms,
                created_at=event.created_at,
            )
            for event in events
        ],
    )


@router.post("", response_model=IndexerResponse, status_code=status.HTTP_201_CREATED)
def create_indexer(
    body: IndexerBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    loader: Annotated[DefinitionLoader, Depends(get_definition_loader)],
):
    secret_box: SecretBox = request.app.state.secret_box

    existing = (
        db.query(Indexer)
        .filter(Indexer.name == body.name)
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Indexer name already exists",
        )

    if body.kind == "torznab":
        encrypted_key = secret_box.encrypt(body.api_key)
        indexer = Indexer(
            name=body.name,
            kind="torznab",
            base_url=body.base_url,
            api_key_encrypted=encrypted_key,
            categories=body.categories,
            priority=body.priority,
            enabled=body.enabled,
            query_limit_per_day=body.query_limit_per_day,
            grab_limit_per_day=body.grab_limit_per_day,
        )
    else:
        try:
            definition = loader(body.definition_file)
        except (LookupError, DefinitionError):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="definition_file: unknown definition",
            ) from None
        url = body.url if body.url.endswith("/") else body.url + "/"
        if url not in definition.links:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="url: not one of the definition's links",
            )
        values, secret_names = _validate_settings(definition, body.settings or {})
        existing = (
            db.query(Indexer)
            .filter(
                Indexer.kind == "cardigann",
                Indexer.definition_file == body.definition_file,
                Indexer.url == url,
            )
            .first()
        )
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Indexer for this definition and url already exists",
            )
        blob = secret_box.encrypt(
            json.dumps({"values": values, "secret": secret_names}, sort_keys=True)
        )
        indexer = Indexer(
            name=body.name,
            kind="cardigann",
            definition_file=body.definition_file,
            definition_version="11",
            url=url,
            privacy=definition.type
            if definition.type in ("public", "semi-private", "private")
            else None,
            settings_encrypted=blob,
            supports_search="search" in (definition.caps.modes or {}),
            supports_rss=True,
            request_delay_seconds=float(definition.request_delay or 0),
            categories=body.categories,
            priority=body.priority,
            enabled=body.enabled,
            query_limit_per_day=body.query_limit_per_day,
            grab_limit_per_day=body.grab_limit_per_day,
        )

    db.add(indexer)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Indexer conflicts with an existing one",
        ) from None
    clear_cache()
    db.refresh(indexer)
    return _build_response(indexer, secret_box)


@router.get("/{indexer_id}", response_model=IndexerResponse)
def get_indexer(
    indexer_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
):
    return _build_response(
        _find_indexer(db, indexer_id), request.app.state.secret_box
    )


@router.put("/{indexer_id}", response_model=IndexerResponse)
def update_indexer(
    indexer_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: IndexerUpdateBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    loader: Annotated[DefinitionLoader, Depends(get_definition_loader)],
    cardigann_factory: Annotated[
        CardigannFactory | None,
        Depends(get_cardigann_factory),
    ],
):
    secret_box: SecretBox = request.app.state.secret_box
    indexer = _find_indexer(db, indexer_id)

    if indexer.kind == "cardigann":
        if body.base_url is not None or body.api_key is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="base_url and api_key are not allowed for cardigann indexers",
            )
        reset_session = False
        if body.url is not None or body.settings is not None:
            try:
                definition = loader(indexer.definition_file)
            except (LookupError, DefinitionError):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="definition_file: unknown definition",
                ) from None
            if body.url is not None:
                url = body.url if body.url.endswith("/") else body.url + "/"
                if url not in definition.links:
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="url: not one of the definition's links",
                    )
                previous_url = indexer.url
                if url != previous_url:
                    dup = (
                        db.query(Indexer)
                        .filter(
                            Indexer.kind == "cardigann",
                            Indexer.definition_file == indexer.definition_file,
                            Indexer.url == url,
                            Indexer.id != indexer_id,
                        )
                        .first()
                    )
                    if dup is not None:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail="Indexer for this definition and url already exists",
                        )
                    reset_session = True
                indexer.url = url
            if body.settings is not None:
                try:
                    blob = json.loads(secret_box.decrypt(indexer.settings_encrypted))
                except SecretDecryptError:
                    blob = {}
                stored_values = blob.get("values") or {}
                merged = dict(stored_values)
                merged.update(body.settings)
                values, secret_names = _validate_settings(definition, merged)
                if values != stored_values:
                    reset_session = True
                indexer.settings_encrypted = secret_box.encrypt(
                    json.dumps({"values": values, "secret": secret_names}, sort_keys=True)
                )
        if reset_session:
            indexer.session_encrypted = None
            if cardigann_factory is not None:
                cardigann_factory.sessions.pop(indexer.id, None)
    else:
        if body.url is not None or body.settings is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="url and settings are not allowed for torznab indexers",
            )

    if body.name is not None and body.name != indexer.name:
        dup = (
            db.query(Indexer)
            .filter(Indexer.name == body.name, Indexer.id != indexer_id)
            .first()
        )
        if dup is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Indexer name already exists",
            )

    if body.name is not None:
        indexer.name = body.name
    if body.base_url is not None:
        indexer.base_url = body.base_url
    if body.api_key is not None:
        indexer.api_key_encrypted = secret_box.encrypt(body.api_key)
    if body.categories is not None:
        indexer.categories = body.categories
    if body.priority is not None:
        indexer.priority = body.priority
    if body.enabled is not None:
        indexer.enabled = body.enabled
    if "query_limit_per_day" in body.model_fields_set:
        indexer.query_limit_per_day = body.query_limit_per_day
    if "grab_limit_per_day" in body.model_fields_set:
        indexer.grab_limit_per_day = body.grab_limit_per_day

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Indexer conflicts with an existing one",
        ) from None
    clear_cache()
    db.refresh(indexer)
    return _build_response(indexer, secret_box)


@router.delete("/{indexer_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_indexer(
    indexer_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    cardigann_factory: Annotated[
        CardigannFactory | None,
        Depends(get_cardigann_factory),
    ],
):
    indexer = _find_indexer(db, indexer_id)
    if cardigann_factory is not None:
        cardigann_factory.sessions.pop(indexer.id, None)
    db.delete(indexer)
    db.commit()
    clear_cache()


def get_flaresolverr_http(request: Request) -> Callable[[str], httpx.Response]:
    return lambda url: httpx.get(url, timeout=5.0)


class FlareSolverrTestBody(BaseModel):
    model_config = ConfigDict(strict=True)
    url: str | None = None


class FlareSolverrTestResponse(BaseModel):
    ok: bool
    version: str | None = None
    detail: str | None = None


@router.post("/flaresolverr/test", response_model=FlareSolverrTestResponse)
def test_flaresolverr(
    body: FlareSolverrTestBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    http: Annotated[Callable[[str], httpx.Response], Depends(get_flaresolverr_http)],
):
    """Check that a FlareSolverr URL really is FlareSolverr before saving it."""
    url = (body.url or "").strip()
    if not url:
        saved = SettingsStore(db, request.app.state.secret_box).get("indexers.flaresolverr_url")
        url = saved.strip() if isinstance(saved, str) else ""
    if not url:
        raise HTTPException(status_code=422, detail="url: FlareSolverr URL is not set")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(status_code=422, detail="url: must start with http:// or https://")
    try:
        resp = http(url)
    except httpx.HTTPError as exc:
        return FlareSolverrTestResponse(ok=False, detail=f"Can't reach {url}: {type(exc).__name__}")
    if resp.status_code == 200:
        try:
            obj = resp.json()
        except ValueError:
            obj = None
        if isinstance(obj, dict) and "FlareSolverr" in str(obj.get("msg", "")):
            version = obj.get("version")
            return FlareSolverrTestResponse(
                ok=True, version=str(version) if version is not None else None
            )
    return FlareSolverrTestResponse(
        ok=False, detail=f"{url} answered, but it is not FlareSolverr (HTTP {resp.status_code})."
    )


@router.post("/test", response_model=TestResponse)
def test_draft_indexer(
    body: IndexerTestBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    torznab_factory: Annotated[
        Callable[[str, str], TorznabClient],
        Depends(get_torznab_factory),
    ],
    loader: Annotated[DefinitionLoader, Depends(get_definition_loader)],
    prober: Annotated[Callable[..., ProbeResult], Depends(get_cardigann_prober)],
    captcha_store: Annotated[CaptchaStore, Depends(get_captcha_store)],
):
    """Test a draft indexer without creating a row or writing to the DB."""
    if body.kind == "torznab":
        try:
            with torznab_factory(body.base_url, body.api_key) as client:
                caps = client.caps()
        except TorznabError as exc:
            return TestResponse(ok=False, error_kind=exc.kind, detail=exc.detail)
        return TestResponse(
            ok=True,
            movie_search_params=sorted(caps.movie_search_params),
            tv_search_params=sorted(caps.tv_search_params),
            categories=caps.categories,
        )

    try:
        definition = loader(body.definition_file)
    except (LookupError, DefinitionError):
        return TestResponse(
            ok=False,
            kind="cardigann",
            error_kind="definition",
            detail="definition_file: unknown definition",
        )
    url = body.url if body.url.endswith("/") else body.url + "/"
    if url not in definition.links:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="url: not one of the definition's links",
        )
    values, _ = _validate_settings(definition, body.settings or {})
    result = _run_probe(
        prober, definition, values, url, db, request.app.state.secret_box,
        captcha_store, body.captcha_token, body.captcha_code,
    )
    return _probe_response(result, definition)


@router.post("/{indexer_id}/test", response_model=TestResponse)
def test_indexer(
    indexer_id: Annotated[int, Path(gt=0, le=2147483647)],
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
    loader: Annotated[DefinitionLoader, Depends(get_definition_loader)],
    prober: Annotated[Callable[..., ProbeResult], Depends(get_cardigann_prober)],
    captcha_store: Annotated[CaptchaStore, Depends(get_captcha_store)],
    body: SavedTestBody | None = None,
):
    indexer = _find_indexer(db, indexer_id)
    secret_box: SecretBox = request.app.state.secret_box
    if indexer.kind == "cardigann":
        definition_loader_to_use = (
            cardigann_factory.loader if cardigann_factory is not None else loader
        )
        try:
            definition = definition_loader_to_use(indexer.definition_file or "")
        except (LookupError, DefinitionError):
            record_failure(
                db, indexer, "definition",
                error_message="Stored definition could not be loaded",
            )
            db.commit()
            clear_cache()
            return TestResponse(
                ok=False,
                kind="cardigann",
                error_kind="definition",
                detail="Stored definition could not be loaded",
            )
        try:
            blob = json.loads(secret_box.decrypt(indexer.settings_encrypted or ""))
            values = blob["values"]
        except (SecretDecryptError, ValueError, KeyError, TypeError):
            record_failure(
                db, indexer, "unauthorized",
                error_message="Stored settings could not be decrypted",
            )
            db.commit()
            clear_cache()
            return TestResponse(
                ok=False,
                kind="cardigann",
                error_kind="unauthorized",
                detail="Stored settings could not be decrypted",
            )
        token = body.captcha_token if body is not None else None
        code = body.captcha_code if body is not None else None
        result = _run_probe(
            prober, definition, values, indexer.url or "", db, secret_box,
            captcha_store, token, code,
        )
        response = _probe_response(result, definition)
        if result.ok:
            record_success(db, indexer)
            if result.session is not None:
                indexer.session_encrypted = secret_box.encrypt(result.session.to_json())
                if cardigann_factory is not None:
                    cardigann_factory.sessions[indexer.id] = result.session
        elif result.error_kind != "captcha_required":
            record_failure(
                db, indexer, result.error_kind, error_message=result.detail
            )
        db.commit()
        clear_cache()
        return response
    try:
        plain_key = secret_box.decrypt(indexer.api_key_encrypted)
    except SecretDecryptError:
        record_failure(
            db, indexer, TorznabErrorKind.UNAUTHORIZED,
            error_message="Stored API key could not be decrypted",
        )
        db.commit()
        return TestResponse(
            ok=False,
            error_kind=TorznabErrorKind.UNAUTHORIZED,
            detail="Stored API key could not be decrypted",
        )

    try:
        with torznab_factory(indexer.base_url, plain_key) as client:
            caps = client.caps()
        record_success(db, indexer)
        db.commit()
        return TestResponse(
            ok=True,
            movie_search_params=sorted(caps.movie_search_params),
            tv_search_params=sorted(caps.tv_search_params),
            categories=caps.categories,
        )
    except TorznabError as exc:
        record_failure(
            db, indexer, exc.kind, error_message=exc.detail or str(exc)
        )
        db.commit()
        return TestResponse(
            ok=False,
            error_kind=exc.kind,
            detail=exc.detail,
        )


class RssSyncResponse(BaseModel):
    indexers: int
    failed: int
    items: int
    matched: int
    grabbed: int


@router.post("/rss-sync", response_model=RssSyncResponse)
def rss_sync_endpoint(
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
    download_client_factory: Annotated[
        Callable,
        Depends(get_download_client_factory),
    ],
    release_fetcher: Annotated[
        Callable,
        Depends(get_release_fetcher),
    ],
):
    """Run RSS sync immediately (ignoring the interval)."""
    secret_box: SecretBox = request.app.state.secret_box

    from all_togetharr.decisions.rss import rss_sync

    result = rss_sync(
        db,
        secret_box=secret_box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        client_factory=download_client_factory,
        fetcher=release_fetcher,
    )
    db.commit()
    return RssSyncResponse(**result)
