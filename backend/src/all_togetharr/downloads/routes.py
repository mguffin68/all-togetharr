"""Download client, remote path mapping and release grab API routes."""

import logging
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path as PathLib
from typing import Annotated, Any, Literal

from fastapi import (
    APIRouter,
    Body,
    Depends,
    HTTPException,
    Path,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Title
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.blocklist import BlocklistEntry
from all_togetharr.downloads.client import (
    DOWNLOAD_ACTIONS,
    DownloadClient,
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.episodes import labels_for_downloads
from all_togetharr.downloads.fetch import ReleaseFetchError, fetch_release
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import Download, RemotePathMapping
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import ACTIVE_STATES
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.removal import (
    ClientError,
    delete_download,
)
from all_togetharr.downloads.seeding import (
    load_rules,
    rule_progress,
)
from all_togetharr.downloads.service import (
    build_client,
    get_client_config,
    record_client_failure,
    record_client_success,
)
from all_togetharr.engine.settings import EngineSettings
from all_togetharr.indexers.factory import get_cardigann_factory
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger("all_togetharr.downloads.routes")
_QUEUE_LIVE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="queue-live")
_QUEUE_LIVE_SLOT = threading.Lock()

# A completed (seeding) torrent is no longer tracked by the monitor as an
# active download, so only the actions that make sense on a seeder are
# allowed. The rest (queue order, recheck, force start) would act on a
# torrent the app has stopped managing.
_SEEDING_ALLOWED_ACTIONS = frozenset({"pause", "resume", "reannounce"})


def get_qbittorrent_factory(request: Request) -> Callable[..., QBittorrentClient]:
    return lambda u, k, p, **kwargs: QBittorrentClient(u, k, p, **kwargs)


def get_embedded_factory(request: Request) -> Callable[..., EmbeddedEngineClient]:
    return lambda u, k, p, **kwargs: EmbeddedEngineClient(u, k, p, **kwargs)


ENGINE_URL = "http://engine:8081"
NO_CONTAINER_TOKEN_MESSAGE = (
    "This container has no ENGINE_TOKEN. Enter the engine token instead."
)
CONTAINER_TOKEN_URL_MESSAGE = (
    "The container's token only works with the built-in engine at http://engine:8081."
)
BOTH_SECRET_MESSAGE = "Send either a password or use_container_token, not both."
SECRET_AGAIN_MESSAGE = (
    "Enter the password or token again after changing the type or address."
)


class DownloadClientBody(BaseModel):
    model_config = ConfigDict(strict=True)

    base_url: str
    kind: Literal["qbittorrent", "embedded"] = "embedded"
    username: str = Field(max_length=200)
    password: str | None = None
    use_container_token: bool = False
    category: str = Field(default="all-togetharr", min_length=1, max_length=100)
    enabled: bool = True

    @field_validator("username", mode="after")
    @classmethod
    def validate_username(cls, v: str, info) -> str:
        kind = info.data.get("kind", "embedded")
        if kind == "qbittorrent" and not v:
            raise ValueError("username is required for qbittorrent")
        return v

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v.rstrip("/")


class DownloadClientResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    base_url: str
    username: str
    has_password: bool = True
    category: str
    enabled: bool


class TestResponse(BaseModel):
    ok: bool
    version: str | None = None
    error_kind: str | None = None
    detail: str | None = None


class EngineTokenResponse(BaseModel):
    available: bool


class MappingBody(BaseModel):
    model_config = ConfigDict(strict=True)

    remote_path: str
    local_path: str

    @field_validator("remote_path")
    @classmethod
    def validate_remote_path(cls, v: str) -> str:
        if not v.startswith("/"):
            raise ValueError("remote_path must start with /")
        if v != "/" and v.endswith("/"):
            v = v.rstrip("/")
        return v

    @field_validator("local_path")
    @classmethod
    def validate_local_path(cls, v: str) -> str:
        if not v.startswith("/"):
            raise ValueError("local_path must start with /")
        if v != "/" and v.endswith("/"):
            v = v.rstrip("/")
        return v


class MappingResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    remote_path: str
    local_path: str


# ---------------------------------------------------------------------------
# Download client router
# ---------------------------------------------------------------------------

client_router = APIRouter(
    prefix="/api/v1/download-client",
    tags=["download-client"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


@client_router.get("", response_model=DownloadClientResponse)
def get_download_client(
    db: Annotated[Session, Depends(get_session)],
):
    config = get_client_config(db)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Download client not configured",
        )
    resp = DownloadClientResponse.model_validate(config)
    return resp


@client_router.get("/engine-token", response_model=EngineTokenResponse)
def get_engine_token(request: Request):
    return EngineTokenResponse(
        available=request.app.state.settings.engine_token is not None
    )


@client_router.put("", response_model=DownloadClientResponse)
def put_download_client(
    body: DownloadClientBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
):
    secret_box: SecretBox = request.app.state.secret_box

    existing = get_client_config(db)

    if body.use_container_token and body.password is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=BOTH_SECRET_MESSAGE,
        )

    if body.use_container_token:
        if body.kind != "embedded" or body.base_url != ENGINE_URL:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=CONTAINER_TOKEN_URL_MESSAGE,
            )
        container_token = request.app.state.settings.engine_token
        if container_token is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=NO_CONTAINER_TOKEN_MESSAGE,
            )
        password_encrypted = secret_box.encrypt(container_token.get_secret_value())
    elif body.password is not None:
        password_encrypted = secret_box.encrypt(body.password)
    else:
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="password must be provided when no config exists",
            )
        if body.kind != existing.kind or (
            existing.kind == "embedded" and body.base_url != existing.base_url
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=SECRET_AGAIN_MESSAGE,
            )
        password_encrypted = existing.password_encrypted

    if existing is not None:
        existing.base_url = body.base_url
        existing.username = body.username
        existing.password_encrypted = password_encrypted
        existing.category = body.category
        existing.enabled = body.enabled
        existing.kind = body.kind
    else:
        existing = DownloadClientModel(
            kind=body.kind,
            base_url=body.base_url,
            username=body.username,
            password_encrypted=password_encrypted,
            category=body.category,
            enabled=body.enabled,
        )
        db.add(existing)

    db.commit()
    clear_cache()
    db.refresh(existing)
    resp = DownloadClientResponse.model_validate(existing)
    return resp


@client_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_download_client(
    db: Annotated[Session, Depends(get_session)],
):
    existing = get_client_config(db)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Download client not configured",
        )
    db.delete(existing)
    db.commit()
    clear_cache()


_ENGINE_NOT_CONFIGURED = (
    "The built-in engine is not the configured download client"
)


@contextmanager
def _open_engine_client(
    db: Session,
    request: Request,
    embedded_factory: Callable[[str, str, str], EmbeddedEngineClient],
) -> Iterator[EmbeddedEngineClient]:
    """Kind-check the config and open a client for the engine settings routes.

    Only the built-in engine has settings, so a missing, disabled or
    qBittorrent config is a 409 and no client is built at all.  The decrypt
    failure from :func:`build_client` and any client error are raised as a
    :class:`_DownloadRouteError`, which keeps ``error_kind`` bare
    (``unreachable``, ``unauthorized``, ...) like every sibling route.
    """
    config = get_client_config(db)
    if config is None or not config.enabled or config.kind != "embedded":
        raise _DownloadRouteError(
            status.HTTP_409_CONFLICT, _ENGINE_NOT_CONFIGURED,
        )

    secret_box: SecretBox = request.app.state.secret_box

    try:
        client = build_client(
            db,
            secret_box,
            embedded_factory=embedded_factory,
        )
    except DownloadClientError as exc:
        raise _DownloadRouteError.from_client_error(exc) from None

    if client is None:
        # build_client returns None only for a missing or disabled config,
        # which the check above already rejected.
        raise _DownloadRouteError(
            status.HTTP_409_CONFLICT, _ENGINE_NOT_CONFIGURED,
        )

    try:
        with client:
            yield client
    except DownloadClientError as exc:
        raise _DownloadRouteError.from_client_error(exc) from None


@client_router.get(
    "/engine-settings",
    response_model=dict,
)
def get_engine_settings_route(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
) -> dict | JSONResponse:
    # The settings object itself is unchanged; the restart flag is exposed
    # alongside it so the frontend can show the PeX restart note.  PeX can
    # only be set at session construction time, so a saved pex that differs
    # from the running session's means an engine restart is required.
    try:
        with _open_engine_client(
            db, request, embedded_factory,
        ) as client:
            settings = client.get_engine_settings()
            restart_required = client.get_engine_status()
            return {**settings.model_dump(), "restart_required": restart_required}
    except _DownloadRouteError as exc:
        return exc.response()


@client_router.put(
    "/engine-settings",
    response_model=dict,
)
def put_engine_settings_route(
    body: EngineSettings,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
) -> dict | JSONResponse:
    # An engine 422 (REJECTED, e.g. a settings file the engine refuses) comes
    # back as a 502 like any other engine failure: the contract only promises
    # 422 for a body the app itself rejects, and after app-side validation a
    # 422 from the engine is a gateway-side failure.
    try:
        with _open_engine_client(
            db, request, embedded_factory,
        ) as client:
            settings = client.put_engine_settings(body)
            restart_required = client.get_engine_status()
            return {**settings.model_dump(), "restart_required": restart_required}
    except _DownloadRouteError as exc:
        return exc.response()


@client_router.post("/test", response_model=TestResponse)
def test_download_client(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    qbittorrent_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
):
    config = get_client_config(db)
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Download client not configured",
        )

    secret_box: SecretBox = request.app.state.secret_box

    try:
        password = secret_box.decrypt(config.password_encrypted)
    except SecretDecryptError:
        record_client_failure(db, config, DownloadClientErrorKind.UNAUTHORIZED)
        db.commit()
        return TestResponse(
            ok=False,
            error_kind="unauthorized",
            detail="The saved password can't be decrypted; enter it again.",
        )

    try:
        if config.kind == "embedded":
            client = embedded_factory(
                config.base_url, config.username, password,
            )
        else:
            client = qbittorrent_factory(
                config.base_url, config.username, password,
            )
        with client as c:
            version = c.version()
        record_client_success(db, config)
        db.commit()
        return TestResponse(ok=True, version=version)
    except DownloadClientError as exc:
        record_client_failure(db, config, exc.kind)
        db.commit()
        return TestResponse(ok=False, error_kind=exc.kind, detail=exc.detail)


# ---------------------------------------------------------------------------
# Remote path mapping router
# ---------------------------------------------------------------------------

mapping_router = APIRouter(
    prefix="/api/v1/remote-path-mappings",
    tags=["remote-path-mappings"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


@mapping_router.get("", response_model=list[MappingResponse])
def list_mappings(
    db: Annotated[Session, Depends(get_session)],
):
    mappings = (
        db.query(RemotePathMapping)
        .order_by(RemotePathMapping.remote_path)
        .all()
    )
    return [MappingResponse.model_validate(m) for m in mappings]


@mapping_router.post("", response_model=MappingResponse, status_code=status.HTTP_201_CREATED)
def create_mapping(
    body: MappingBody,
    db: Annotated[Session, Depends(get_session)],
):
    # Validate local_path exists and is a directory
    local = PathLib(body.local_path)
    if not local.exists() or not local.is_dir():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="local_path must exist and be a directory",
        )

    # Check for duplicate remote_path
    existing = (
        db.query(RemotePathMapping)
        .filter(RemotePathMapping.remote_path == body.remote_path)
        .first()
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="remote_path already exists",
        )

    mapping = RemotePathMapping(
        remote_path=body.remote_path,
        local_path=body.local_path,
    )
    db.add(mapping)
    db.commit()
    clear_cache()
    db.refresh(mapping)
    return MappingResponse.model_validate(mapping)


@mapping_router.delete("/{mapping_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mapping(
    mapping_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
):
    mapping = db.get(RemotePathMapping, mapping_id)
    if mapping is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Mapping not found",
        )
    db.delete(mapping)
    db.commit()
    clear_cache()


# ---------------------------------------------------------------------------
# Release grab router
# ---------------------------------------------------------------------------


class GrabBody(BaseModel):
    model_config = ConfigDict(strict=True)

    override: bool = False


class GrabResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title_id: int
    release_name: str
    quality: str | None = None
    state: str
    manual_override: bool
    grabbed_at: datetime


def get_download_client_factory() -> Callable:
    return lambda u, k, p: QBittorrentClient(u, k, p)


def get_release_fetcher() -> Callable:
    return fetch_release


grab_router = APIRouter(
    prefix="/api/v1/releases",
    tags=["releases"],
)


@grab_router.post(
    "/{release_id}/grab",
    response_model=GrabResponse,
    status_code=status.HTTP_201_CREATED,
)
def grab_release_route(
    release_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable,
        Depends(get_download_client_factory),
    ],
    release_fetcher: Annotated[
        Callable,
        Depends(get_release_fetcher),
    ],
    cardigann_factory: Annotated[Callable | None, Depends(get_cardigann_factory)],
    user: Annotated[User, Depends(require_role(Role.MANAGER))],
    body: Annotated[GrabBody | None, Body()] = None,
):
    secret_box: SecretBox = request.app.state.secret_box

    override = body.override if body else False
    release = db.get(Release, release_id)
    if release is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Release not found",
        )

    try:
        download = grab_release(
            db,
            release,
            user=user,
            override=override,
            secret_box=secret_box,
            client_factory=download_client_factory,
            fetcher=release_fetcher,
            cardigann_factory=cardigann_factory,
        )
    except GrabConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=exc.message,
        ) from None
    except DownloadClientError as exc:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": str(exc), "error_kind": f"client_{exc.kind}"},
        )
    except ReleaseFetchError as exc:
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={"detail": str(exc), "error_kind": f"indexer_{exc.kind}"},
        )

    db.commit()
    db.refresh(download)
    resp = GrabResponse.model_validate(download)
    return resp


# ---------------------------------------------------------------------------
# Downloads list router (queue page)
# ---------------------------------------------------------------------------

# States shown on the queue page's "active" list. This is deliberately wider
# than monitor.ACTIVE_STATES: an errored download is still worth showing there
# so the user can blocklist or re-grab it. The action route uses the narrower
# monitor.ACTIVE_STATES instead, because an errored download is terminal for
# the monitor: it is no longer polled, so pausing or queueing its torrent would
# act on something the app no longer tracks.
ACTIVE_DOWNLOAD_STATES = ("queued", "downloading", "paused", "stalled", "error")


class DownloadQueueItem(BaseModel):
    id: int
    title_id: int
    title_name: str
    title_year: int | None
    release_name: str
    indexer_name: str
    quality: str | None
    size_bytes: int
    state: str
    progress: float
    error_kind: str | None
    grabbed_at: datetime
    speed_bps: int | None
    eta_seconds: int | None
    episode_label: str | None
    ratio: float | None = None
    seeding_seconds: int | None = None
    inactive_seconds: int | None = None
    uploaded_bytes: int | None = None
    upload_bps: int | None = None
    num_peers: int | None = None
    paused: bool = False
    client_kind: str | None = None
    rule: dict | None = None


class DownloadQueueListResponse(BaseModel):
    items: list[DownloadQueueItem]
    client_kind: str | None = None


downloads_router = APIRouter(
    prefix="/api/v1/downloads",
    tags=["downloads"],
    dependencies=[Depends(require_role(Role.MANAGER))],
)


def _apply_live_status(
    db: Session,
    request: Request,
    pairs: list[tuple[Download, Title]],
    label_map: dict[int, str | None],
    download_client_factory: Callable[[str, str, str], QBittorrentClient],
    embedded_factory: Callable[[str, str, str], EmbeddedEngineClient],
    live_map: dict[int, dict[str, Any]],
) -> None:
    """Overlay live status read-only, admitting at most one lookup at a time.

    The worker constructs and closes its client, and receives only copied
    values; it never accesses the SQLAlchemy session. Results are all-or-nothing
    per request, so any failure or timeout leaves every row at DB values.
    """
    slot_acquired = False
    try:
        config = get_client_config(db)
        if config is None or not config.enabled:
            return

        configured_kind = config.kind
        rows = [
            (download.id, download.client_tag, download.client_kind)
            for download, _title in pairs[:50]
            if download.client_kind == configured_kind
        ]
        if not rows or not _QUEUE_LIVE_SLOT.acquire(blocking=False):
            return
        slot_acquired = True

        # Copy/decrypt all request-bound values before submitting: the worker
        # must not read the ORM config or touch the SQLAlchemy session.
        base_url = config.base_url
        username = config.username
        password = request.app.state.secret_box.decrypt(config.password_encrypted)
        factory = embedded_factory if configured_kind == "embedded" else download_client_factory

        def lookup_live_status() -> dict[int, dict[str, Any]]:
            try:
                results: dict[int, dict[str, Any]] = {}
                client = factory(base_url, username, password, timeout=2.0)
                with client:
                    for download_id, client_tag, _client_kind in rows:
                        status = client.get_by_tag(client_tag)
                        if status is not None:
                            results[download_id] = {
                                "state": status.state,
                                "progress": status.progress,
                                "speed_bps": status.speed_bps,
                                "eta_seconds": status.eta_seconds,
                            }
                return results
            finally:
                _QUEUE_LIVE_SLOT.release()

        try:
            future = _QUEUE_LIVE_EXECUTOR.submit(lookup_live_status)
        except Exception as exc:
            logger.debug("Unable to start live download lookup (%s)", type(exc).__name__)
            return
        slot_acquired = False  # ownership transferred to the worker

        try:
            live_map.update(future.result(timeout=2.0))
        except TimeoutError:
            logger.debug("Live download status lookup exceeded 2 seconds")
        except Exception as exc:
            logger.debug("Live download status lookup failed (%s)", type(exc).__name__)
    except Exception as exc:
        logger.debug("Unable to prepare live download lookup (%s)", type(exc).__name__)
    finally:
        if slot_acquired:
            _QUEUE_LIVE_SLOT.release()


@downloads_router.get("", response_model=DownloadQueueListResponse)
def list_downloads_route(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
    state: Annotated[Literal["active", "all", "seeding"], Query()] = "active",
):
    config = get_client_config(db)
    configured_kind = config.kind if config is not None and config.enabled else None

    rules = None
    if state == "seeding":
        pairs: list[tuple[Download, Title]] = []
        if configured_kind is not None:
            pairs = (
                db.query(Download, Title)
                .join(Title, Download.title_id == Title.id)
                .filter(
                    Download.state == "completed",
                    Download.imported_at.isnot(None),
                    Download.seeding_done_at.is_(None),
                    Download.client_hash.isnot(None),
                    Download.client_kind == configured_kind,
                )
                .order_by(Download.grabbed_at.asc(), Download.id.asc())
                .all()
            )
        rules = load_rules(SettingsStore(db, request.app.state.secret_box))
    else:
        query = db.query(Download, Title).join(Title, Download.title_id == Title.id)
        if state == "active":
            query = query.filter(Download.state.in_(ACTIVE_DOWNLOAD_STATES))
            query = query.order_by(Download.grabbed_at.asc(), Download.id.asc())
        else:
            query = query.order_by(Download.grabbed_at.desc(), Download.id.desc())
        pairs = query.all()

    label_map = labels_for_downloads(db, [d.id for d, _ in pairs])

    # Live overlay: only when state == "active" and there are rows.
    live_map: dict[int, dict[str, Any]] = {}
    if state == "active" and pairs:
        _apply_live_status(
            db, request, pairs, label_map,
            download_client_factory, embedded_factory,
            live_map,
        )

    items = [
        DownloadQueueItem(
            id=download.id,
            title_id=download.title_id,
            title_name=title.name,
            title_year=title.year,
            release_name=download.release_name,
            indexer_name=download.indexer_name,
            quality=download.quality,
            size_bytes=download.size_bytes,
            state=live_map.get(download.id, {}).get("state", download.state),
            progress=live_map.get(download.id, {}).get("progress", download.progress),
            error_kind=download.error_kind,
            grabbed_at=download.grabbed_at,
            speed_bps=live_map.get(download.id, {}).get("speed_bps", download.speed_bps),
            eta_seconds=live_map.get(download.id, {}).get("eta_seconds", download.eta_seconds),
            episode_label=label_map.get(download.id),
            ratio=download.ratio,
            seeding_seconds=download.seeding_seconds,
            inactive_seconds=download.inactive_seconds,
            uploaded_bytes=download.uploaded_bytes,
            upload_bps=download.upload_bps,
            num_peers=download.num_peers,
            paused=download.paused,
            client_kind=download.client_kind,
            rule=(
                None
                if rules is None
                else {
                    **rule_progress(
                        rules,
                        download.ratio,
                        download.seeding_seconds,
                        download.inactive_seconds,
                    ),
                    "action": rules.action,
                    "ratio_limit": rules.ratio_limit,
                    "time_limit_minutes": rules.time_limit_minutes,
                    "inactive_time_limit_minutes": rules.inactive_time_limit_minutes,
                }
            ),
        )
        for download, title in pairs
    ]
    return DownloadQueueListResponse(items=items, client_kind=configured_kind)


class ActionBody(BaseModel):
    model_config = ConfigDict(strict=True)

    action: Literal[tuple(DOWNLOAD_ACTIONS)]


@downloads_router.post(
    "/{download_id}/actions",
    status_code=status.HTTP_204_NO_CONTENT,
)
def action_download_route(
    download_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
    body: ActionBody,
) -> None:
    try:
        with _open_download_client(
            db, request, download_id,
            download_client_factory, embedded_factory,
            allow_seeding=True,
        ) as (download, client, infohash):
            if download.state == "completed":
                # A seeding candidate: only the actions a seeder supports are
                # allowed, so the mutating queue-order / recheck / force-start
                # actions stay a conflict here.
                if body.action not in _SEEDING_ALLOWED_ACTIONS:
                    raise _DownloadRouteError(
                        status.HTTP_409_CONFLICT,
                        "This download is seeding and only supports pause, "
                        "resume and reannounce",
                    )
            client.action(infohash, body.action)
            if body.action in ("pause", "resume"):
                # Keep the DB snapshot in step so the seeding list, which has
                # no live overlay, shows the new state without waiting for the
                # next monitor poll.
                download.paused = body.action == "pause"
                db.commit()
    except _DownloadRouteError as exc:
        return exc.response()


# ---------------------------------------------------------------------------
# Shared resolution helper for the action, detail and file-priority routes
# ---------------------------------------------------------------------------


class _DownloadRouteError(Exception):
    """A failed rule check inside a download route.

    Carries the HTTP status and the response body the route should return, so
    the shared helper can fail without building the response itself.  A 502
    carries ``error_kind`` as well, so the frontend can tell a bad password
    from an unreachable host.
    """

    def __init__(
        self, status_code: int, detail: str, *, error_kind: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.error_kind = error_kind

    @classmethod
    def from_client_error(cls, exc: DownloadClientError) -> "_DownloadRouteError":
        """A 502 that keeps the client error's own detail and kind.

        A secret that will not decrypt is an auth problem, not a connection
        problem, so the error's own detail wins over a generic message.
        """
        return cls(
            status.HTTP_502_BAD_GATEWAY,
            exc.detail or str(exc),
            error_kind=exc.kind,
        )

    def response(self) -> JSONResponse:
        content: dict[str, Any] = {"detail": self.detail}
        if self.error_kind is not None:
            content["error_kind"] = self.error_kind
        return JSONResponse(status_code=self.status_code, content=content)


@contextmanager
def _open_download_client(
    db: Session,
    request: Request,
    download_id: int,
    download_client_factory: Callable[[str, str, str], QBittorrentClient],
    embedded_factory: Callable[[str, str, str], EmbeddedEngineClient],
    allow_seeding: bool = False,
) -> Iterator[tuple[Download, DownloadClient, str]]:
    """Resolve a download id to an open client and its infohash.

    Loads the download, checks its state, kind-checks the client, builds it
    and fills in a missing infohash from the grab tag.  Yields ``(download,
    client, infohash)`` with the client open for the caller's single client
    call.  A non-active row is a conflict unless the caller opts in with
    ``allow_seeding`` and the row still matches the seeding candidate
    predicate, so the mutating routes keep seeing a conflict for a seeding row.
    Every failure is raised as a :class:`_DownloadRouteError`, which the route
    converts to its response.
    """
    download = db.get(Download, download_id)
    if download is None:
        raise _DownloadRouteError(
            status.HTTP_404_NOT_FOUND, "Download not found",
        )

    # 404 is only for a missing download. A download the monitor has already
    # finished with is a conflict with the current state, not a missing id.
    # A completed seeding row is only admitted when the caller opts in (the
    # detail route) and the row still matches the seeding candidate predicate;
    # every other route keeps the default and sees a conflict.
    if download.state not in ACTIVE_STATES:
        is_seeding_candidate = (
            download.state == "completed"
            and download.imported_at is not None
            and download.seeding_done_at is None
            and download.client_hash is not None
        )
        if not (allow_seeding and is_seeding_candidate):
            raise _DownloadRouteError(
                status.HTTP_409_CONFLICT,
                "This download is no longer in the download client",
            )

    secret_box: SecretBox = request.app.state.secret_box
    config = get_client_config(db)

    try:
        client = build_client(
            db,
            secret_box,
            factory=download_client_factory,
            embedded_factory=embedded_factory,
        )
    except DownloadClientError as exc:
        raise _DownloadRouteError.from_client_error(exc) from None

    if client is None:
        raise _DownloadRouteError(
            status.HTTP_409_CONFLICT, "No download client is configured",
        )

    if config is not None and config.kind != download.client_kind:
        raise _DownloadRouteError(
            status.HTTP_409_CONFLICT,
            "This download belongs to a different download client",
        )

    try:
        with client:
            infohash = download.client_hash
            if not infohash:
                # The grab does not know the infohash yet; the monitor fills it
                # in on its first poll. Until then, look the torrent up by the
                # tag we grabbed it with instead of refusing the request.
                found = client.get_by_tag(download.client_tag)
                if found is None:
                    raise _DownloadRouteError(
                        status.HTTP_409_CONFLICT,
                        "This download is no longer in the download client",
                    )
                infohash = found.hash
                download.client_hash = infohash
                db.commit()
            yield download, client, infohash
    except DownloadClientError as exc:
        raise _DownloadRouteError.from_client_error(exc) from None


# ---------------------------------------------------------------------------
# Detail routes (GET /detail, PUT /files/{index})
# ---------------------------------------------------------------------------


class FilePriorityBody(BaseModel):
    model_config = ConfigDict(strict=True)

    priority: int = Field(ge=0, le=7)

    @field_validator("priority", mode="before")
    @classmethod
    def reject_bools(cls, v):
        # Pydantic coerces bools to int (True→1, False→0) in non-strict
        # mode.  With strict=True the field validator still receives a bool
        # before coercion, so we reject it explicitly.
        if isinstance(v, bool):
            raise ValueError("priority must be an integer, not a boolean")
        return v


@downloads_router.get("/{download_id}/detail", response_model=dict)
def detail_download_route(
    download_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
) -> dict | JSONResponse:
    try:
        with _open_download_client(
            db, request, download_id,
            download_client_factory, embedded_factory,
            allow_seeding=True,
        ) as (_download, client, infohash):
            detail = client.detail(infohash)
    except _DownloadRouteError as exc:
        return exc.response()

    return {
        "trackers": [
            {"url": t.url, "tier": t.tier, "status": t.status, "message": t.message}
            for t in detail.trackers
        ],
        "peers": [
            {
                "ip": p.ip,
                "country": request.app.state.peer_countries.country(p.ip),
                "client": p.client,
                "progress": p.progress,
                "down_bps": p.down_bps,
                "up_bps": p.up_bps,
            }
            for p in detail.peers
        ],
        "files": [
            {
                "index": f.index,
                "path": f.path,
                "size": f.size,
                "progress": f.progress,
                "priority": f.priority,
            }
            for f in detail.files
        ],
    }


@downloads_router.put(
    "/{download_id}/files/{file_index}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def set_file_priority_route(
    download_id: Annotated[int, Path(gt=0, le=2147483647)],
    file_index: Annotated[int, Path(ge=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
    body: FilePriorityBody,
) -> Response:
    """Set file priority (0-7).  A REJECTED from the client returns 409
    with the engine's detail message if available, otherwise 502.

    We choose 409 for REJECTED because the contract says the same error
    codes as the actions route (404/409/502), and a rejection like
    "No metadata yet" is a client-state conflict, not a gateway error.
    """
    try:
        with _open_download_client(
            db, request, download_id,
            download_client_factory, embedded_factory,
        ) as (_download, client, infohash):
            try:
                client.set_file_priority(infohash, file_index, body.priority)
            except DownloadClientError as exc:
                if exc.kind != DownloadClientErrorKind.REJECTED:
                    raise
                raise _DownloadRouteError(
                    status.HTTP_409_CONFLICT,
                    exc.detail or "Download client rejected the request",
                ) from None
    except _DownloadRouteError as exc:
        return exc.response()


# ---------------------------------------------------------------------------
# Delete download (admin only)
# ---------------------------------------------------------------------------


@downloads_router.delete(
    "/{download_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_download_route(
    download_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    download_client_factory: Annotated[
        Callable[[str, str, str], QBittorrentClient],
        Depends(get_qbittorrent_factory),
    ],
    embedded_factory: Annotated[
        Callable[[str, str, str], EmbeddedEngineClient],
        Depends(get_embedded_factory),
    ],
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
    delete_files: Annotated[bool, Query(ge=0, le=1)] = False,
    blocklist: Annotated[bool, Query(ge=0, le=1)] = False,
) -> None:
    """Delete a download row, optionally removing it from the client.

    Admin only – managers and requesters receive 403.
    """
    try:
        _do_delete_download(
            db, request, download_id,
            download_client_factory, embedded_factory,
            user, delete_files, blocklist,
        )
    except _DownloadRouteError as exc:
        return exc.response()


def _do_delete_download(
    db: Session,
    request: Request,
    download_id: int,
    download_client_factory: Callable[[str, str, str], QBittorrentClient],
    embedded_factory: Callable[[str, str, str], EmbeddedEngineClient],
    user: User,
    delete_files: bool,
    blocklist: bool,
) -> None:
    """Core logic for deleting a download (called inside try/except)."""
    download = db.get(Download, download_id)
    if download is None:
        raise _DownloadRouteError(
            status.HTTP_404_NOT_FOUND, "Download not found",
        )

    # Build the client (may be None if no client is configured).
    secret_box: SecretBox = request.app.state.secret_box
    try:
        client = build_client(
            db,
            secret_box,
            factory=download_client_factory,
            embedded_factory=embedded_factory,
        )
    except DownloadClientError as exc:
        # Every 502 from this route carries the "client_<kind>" error kind,
        # matching the contract and the removal path below.
        raise _DownloadRouteError(
            status.HTTP_502_BAD_GATEWAY,
            exc.detail or str(exc),
            error_kind=f"client_{exc.kind}",
        ) from None

    try:
        if client is None:
            delete_download(
                db, download, None,
                delete_files=delete_files, blocklist=blocklist, user_id=user.id,
            )
        else:
            # build_client opens an httpx session; close it like every other
            # route here does, on success and on failure alike.
            with client:
                delete_download(
                    db, download, client,
                    delete_files=delete_files, blocklist=blocklist,
                    user_id=user.id,
                )
        db.commit()
    except ClientError as exc:
        db.rollback()
        raise _DownloadRouteError(
            status.HTTP_502_BAD_GATEWAY,
            exc.detail,
            error_kind=exc.kind,
        ) from None


# ---------------------------------------------------------------------------
# Blocklist router
# ---------------------------------------------------------------------------


class BlocklistItemResponse(BaseModel):
    id: int
    title_id: int
    title_name: str
    indexer_id: int
    release_name: str
    release_guid: str | None
    reason: str
    download_id: int | None
    created_at: datetime


class BlocklistListResponse(BaseModel):
    items: list[BlocklistItemResponse]
    total: int
    page: int
    page_size: int


blocklist_router = APIRouter(
    prefix="/api/v1/blocklist",
    tags=["blocklist"],
)


@blocklist_router.get("", response_model=BlocklistListResponse)
def list_blocklist(
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.MANAGER))],
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
):
    subq = (
        db.query(BlocklistEntry.id)
        .order_by(BlocklistEntry.created_at.desc(), BlocklistEntry.id.desc())
    )
    total = subq.count()
    offset = (page - 1) * page_size
    entries = (
        db.query(BlocklistEntry, Title.name.label("title_name"))
        .join(Title, BlocklistEntry.title_id == Title.id)
        .order_by(BlocklistEntry.created_at.desc(), BlocklistEntry.id.desc())
        .offset(offset)
        .limit(page_size)
        .all()
    )
    items = [
        BlocklistItemResponse(
            id=e.id,
            title_id=e.title_id,
            title_name=title_name,
            indexer_id=e.indexer_id,
            release_name=e.release_name,
            release_guid=e.release_guid,
            reason=e.reason,
            download_id=e.download_id,
            created_at=e.created_at,
        )
        for e, title_name in entries
    ]
    return BlocklistListResponse(
        items=items, total=total, page=page, page_size=page_size,
    )


@blocklist_router.delete("/{entry_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_blocklist_entry(
    entry_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.MANAGER))],
):
    entry = db.get(BlocklistEntry, entry_id)
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Blocklist entry not found",
        )
    db.delete(entry)
    db.commit()


@blocklist_router.delete("", status_code=status.HTTP_200_OK)
def delete_all_blocklist(
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(require_role(Role.ADMIN))],
):
    n = db.query(BlocklistEntry).count()
    db.query(BlocklistEntry).delete()
    db.commit()
    return {"deleted": n}
