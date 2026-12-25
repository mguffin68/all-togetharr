"""Media server (Jellyfin or Silo) settings API routes."""

import logging
from collections.abc import Callable
from typing import Annotated, Literal
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, field_validator
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.servers import build_client, server_name
from all_togetharr.media_server.service import (
    NO_ADMIN_PASSWORD_MESSAGE,
    LockedOutAccountsChangedError,
    MediaServerNotSavedError,
    NoAdminLeftError,
    NoAdminPasswordError,
    accounts_locked_out,
    activate,
    clear_server_item_data,
    get_live_server,
    get_media_server_config,
    list_media_servers,
    record_server_failure,
    record_server_success,
    require_admin_with_password,
)
from all_togetharr.media_server.service import (
    get_media_server as get_saved_server,
)
from all_togetharr.media_server.sync import sync_media_server
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.db import acquire_sqlite_write_lock, get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

logger = logging.getLogger("all_togetharr.media_server.routes")

Kind = Literal["jellyfin", "silo"]

SERVER_DISABLED_CODE = "server_disabled"
SERVER_CHANGED_CODE = "server_changed"
NO_ADMIN_LEFT_CODE = "no_admin_left"
NO_ADMIN_PASSWORD_CODE = "no_admin_password"
ACCOUNTS_CHANGED_CODE = "locked_out_accounts_changed"


def get_jellyfin_factory(
    request: Request,
) -> Callable[[str, str], JellyfinClient]:
    return lambda u, k: JellyfinClient(u, k)


class PathMapping(BaseModel):
    model_config = ConfigDict(strict=True)

    app_path: str
    jellyfin_path: str

    @field_validator("app_path", "jellyfin_path")
    @classmethod
    def validate_path(cls, v: str) -> str:
        if not isinstance(v, str):
            raise ValueError("path must be a string")
        v = v.strip().rstrip("/")
        if not v:
            raise ValueError("path must not be empty")
        if not v.startswith("/"):
            raise ValueError("path must start with /")
        return v


class MediaServerBody(BaseModel):
    model_config = ConfigDict(strict=True)

    base_url: str
    api_key: str | None = None
    enabled: bool = True
    path_mappings: list[PathMapping] | None = None
    public_url: str | None = None
    native_url: str | None = None

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, v: str) -> str:
        if not v.startswith(("http://", "https://")):
            raise ValueError("base_url must start with http:// or https://")
        return v.rstrip("/")

    @field_validator("public_url")
    @classmethod
    def validate_public_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not v.startswith(("http://", "https://")):
            raise ValueError("public_url must start with http:// or https://")
        return v.rstrip("/")

    @field_validator("native_url")
    @classmethod
    def validate_native_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not v.startswith(("http://", "https://")):
            raise ValueError("native_url must start with http:// or https://")
        return v.rstrip("/")


class MediaServerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    kind: str
    base_url: str
    has_api_key: bool = True
    enabled: bool
    path_mappings: list[PathMapping] = []
    public_url: str | None = None
    is_active: bool
    native_url: str | None = None


class SyncResponse(BaseModel):
    skipped: bool = False
    matched: int = 0
    unmatched: int = 0
    users: int = 0
    episodes: int = 0


class TestResponse(BaseModel):
    ok: bool
    version: str | None = None
    error_kind: str | None = None


class AffectedAccount(BaseModel):
    id: int
    name: str


class AffectedAccountsResponse(BaseModel):
    accounts: list[AffectedAccount]
    admin_can_sign_in: bool


class ActivateBody(BaseModel):
    model_config = ConfigDict(strict=True)

    confirmed_account_ids: list[int]


def _not_configured() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Media server not configured",
    )


def _server_for_request(db: Session, kind: Kind | None) -> MediaServerModel:
    if kind is None:
        config = get_media_server_config(db)
    else:
        config = get_saved_server(db, kind)
    if config is None:
        raise _not_configured()
    return config


def _origin(url: str) -> tuple[str, str, int]:
    """Return the normalized (scheme, host, port) origin of ``url``."""
    try:
        parts = urlsplit(url.strip())
        scheme = parts.scheme.lower()
        port = parts.port
    except ValueError:
        return ("invalid", url.strip().lower(), 0)
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, (parts.hostname or "").lower(), port


def _sign_in_address(url: str) -> str:
    """Read the address the way sign-in's HTTP client does, for comparison."""
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL:
        return url
    raw_path = parsed.raw_path
    if not raw_path.endswith(b"/"):
        raw_path += b"/"
    return str(parsed.copy_with(raw_path=raw_path + b"Users/AuthenticateByName"))


def _conflict(code: str, detail: str, **extra) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": detail, "code": code, **extra},
    )


def _bad_gateway(kind: str) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_502_BAD_GATEWAY,
        content={"detail": kind, "error_kind": kind},
    )


def _clear_silo_tokens(db: Session) -> None:
    db.execute(
        update(User)
        .where(User.silo_token_encrypted.is_not(None))
        .values(silo_token_encrypted=None)
    )


def _server_snapshot(server: MediaServerModel) -> tuple:
    mappings = tuple(
        sorted(
            (str(m.get("app_path")), str(m.get("jellyfin_path")))
            for m in (server.path_mappings or [])
            if isinstance(m, dict)
        )
    )
    return (
        server.id,
        server.kind,
        server.base_url,
        server.native_url,
        server.api_key_encrypted,
        bool(server.enabled),
        server.public_url,
        mappings,
    )


# ---------------------------------------------------------------------------
# Media server router
# ---------------------------------------------------------------------------

media_router = APIRouter(
    prefix="/api/v1/media-server",
    tags=["media-server"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


@media_router.get("", response_model=MediaServerResponse)
def get_media_server(
    db: Annotated[Session, Depends(get_session)],
    kind: Kind | None = None,
):
    config = _server_for_request(db, kind)
    return MediaServerResponse.model_validate(config)


@media_router.get("/servers", response_model=list[MediaServerResponse])
def get_media_servers(
    db: Annotated[Session, Depends(get_session)],
):
    return [
        MediaServerResponse.model_validate(server)
        for server in list_media_servers(db)
    ]


@media_router.put("", response_model=MediaServerResponse)
def put_media_server(
    body: MediaServerBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    kind: Kind | None = None,
):
    secret_box: SecretBox = request.app.state.secret_box
    effective_kind = kind or "jellyfin"
    acquire_sqlite_write_lock(db)
    existing = get_saved_server(db, effective_kind)
    fields_set = body.model_fields_set

    if effective_kind == "jellyfin":
        if body.native_url is not None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="native_url is not allowed for jellyfin",
            )
        native_url = None
    else:
        if body.native_url is not None:
            native_url = body.native_url
        elif "native_url" in fields_set:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="native_url is required for silo",
            )
        elif existing is not None and existing.native_url:
            native_url = existing.native_url
        else:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="native_url is required for silo",
            )

    host_changed = (
        existing is not None
        and effective_kind == "silo"
        and _origin(existing.base_url) != _origin(body.base_url)
    )
    native_host_changed = (
        existing is not None
        and effective_kind == "silo"
        and (
            existing.native_url is None
            or _origin(existing.native_url) != _origin(native_url or "")
        )
    )

    if body.api_key is None:
        if existing is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="api_key must be provided when no config exists",
            )
        if host_changed or native_host_changed:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="api_key must be provided when the Silo address host changes",
            )
        api_key_encrypted = existing.api_key_encrypted
    else:
        api_key_encrypted = secret_box.encrypt(body.api_key)

    if (
        existing is not None
        and existing.is_active
        and existing.enabled
        and (
            not body.enabled
            or _sign_in_address(existing.base_url)
            != _sign_in_address(body.base_url)
        )
    ):
        try:
            require_admin_with_password(db)
        except NoAdminPasswordError:
            db.rollback()
            return _conflict(NO_ADMIN_PASSWORD_CODE, NO_ADMIN_PASSWORD_MESSAGE)

    if existing is not None:
        existing.base_url = body.base_url
        existing.native_url = native_url
        existing.api_key_encrypted = api_key_encrypted
        existing.enabled = body.enabled
        if "path_mappings" in fields_set:
            existing.path_mappings = [
                m.model_dump() for m in (body.path_mappings or [])
            ]
        if "public_url" in fields_set:
            existing.public_url = body.public_url
        if host_changed:
            _clear_silo_tokens(db)
    else:
        has_any_server = (
            db.scalar(select(MediaServerModel.id).limit(1)) is not None
        )
        existing = MediaServerModel(
            kind=effective_kind,
            base_url=body.base_url,
            native_url=native_url,
            api_key_encrypted=api_key_encrypted,
            enabled=body.enabled,
            path_mappings=[m.model_dump() for m in (body.path_mappings or [])],
            public_url=body.public_url,
            is_active=not has_any_server,
        )
        db.add(existing)

    db.commit()
    clear_cache()
    db.refresh(existing)
    resp = MediaServerResponse.model_validate(existing)
    return resp


@media_router.delete("", status_code=status.HTTP_204_NO_CONTENT)
def delete_media_server(
    db: Annotated[Session, Depends(get_session)],
    kind: Kind | None = None,
):
    acquire_sqlite_write_lock(db)
    try:
        existing = _server_for_request(db, kind)
    except HTTPException:
        db.rollback()
        raise
    if existing.is_active and existing.enabled:
        try:
            require_admin_with_password(db)
        except NoAdminPasswordError:
            db.rollback()
            return _conflict(NO_ADMIN_PASSWORD_CODE, NO_ADMIN_PASSWORD_MESSAGE)
    if existing.kind == "silo":
        _clear_silo_tokens(db)
    if existing.is_active:
        clear_server_item_data(db)
    db.delete(existing)
    db.commit()
    clear_cache()


@media_router.post("/sync", response_model=SyncResponse)
def sync_media_server_route(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    jellyfin_factory: Annotated[
        Callable[[str, str], JellyfinClient],
        Depends(get_jellyfin_factory),
    ],
):
    secret_box: SecretBox = request.app.state.secret_box
    try:
        result = sync_media_server(
            db, secret_box=secret_box, jellyfin_factory=jellyfin_factory
        )
    except JellyfinError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=exc.kind,
        ) from None
    return SyncResponse(**result)


@media_router.post("/test", response_model=TestResponse)
def test_media_server(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    kind: Kind | None = None,
):
    config = _server_for_request(db, kind)

    secret_box: SecretBox = request.app.state.secret_box

    try:
        api_key = secret_box.decrypt(config.api_key_encrypted)
    except SecretDecryptError:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_failure(db, live, "unauthorized")
            db.commit()
        return TestResponse(ok=False, error_kind="unauthorized")

    try:
        with build_client(config, api_key) as client:
            version = client.system_info()
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_success(db, live)
            db.commit()
        return TestResponse(ok=True, version=version)
    except JellyfinError as exc:
        live = get_live_server(db, config)
        if live is None:
            db.rollback()
        else:
            record_server_failure(db, live, exc.kind)
            db.commit()
        return TestResponse(ok=False, error_kind=exc.kind)


@media_router.get(
    "/{kind}/affected-accounts", response_model=AffectedAccountsResponse
)
def get_affected_accounts(
    kind: Kind,
    db: Annotated[Session, Depends(get_session)],
):
    locked_out = accounts_locked_out(db, kind)
    id_column = User.silo_user_id if kind == "silo" else User.jellyfin_user_id
    able_admin = db.scalar(
        select(User.id)
        .where(User.role == Role.ADMIN)
        .where(or_(User.password_hash.is_not(None), id_column.is_not(None)))
        .limit(1)
    )
    return AffectedAccountsResponse(
        accounts=[
            AffectedAccount(id=user.id, name=user.name) for user in locked_out
        ],
        admin_can_sign_in=able_admin is not None,
    )


@media_router.post("/{kind}/activate", response_model=MediaServerResponse)
def activate_media_server(
    kind: Kind,
    body: ActivateBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
):
    server = get_saved_server(db, kind)
    if server is None:
        raise _not_configured()
    name = server_name(kind)
    if not server.enabled:
        return _conflict(
            SERVER_DISABLED_CODE, f"{name} is disabled and cannot be made active"
        )

    snapshot = _server_snapshot(server)
    secret_box: SecretBox = request.app.state.secret_box
    try:
        api_key = secret_box.decrypt(server.api_key_encrypted)
    except SecretDecryptError:
        live = get_live_server(db, server)
        if live is None:
            db.rollback()
            raise _not_configured() from None
        record_server_failure(db, live, "unauthorized")
        db.commit()
        return _bad_gateway("unauthorized")

    try:
        with build_client(server, api_key) as client:
            client.system_info()
    except JellyfinError as exc:
        live = get_live_server(db, server)
        if live is None:
            db.rollback()
            raise _not_configured() from None
        record_server_failure(db, live, exc.kind)
        db.commit()
        return _bad_gateway(exc.kind)
    live = get_live_server(db, server)
    if live is None:
        db.rollback()
        raise _not_configured()
    record_server_success(db, live)
    db.commit()

    acquire_sqlite_write_lock(db)
    fresh = get_saved_server(db, kind)
    if fresh is None:
        db.rollback()
        raise _not_configured()
    if _server_snapshot(fresh) != snapshot:
        db.rollback()
        return _conflict(
            SERVER_CHANGED_CODE,
            "Media server changed while its connection was being tested",
        )
    if not fresh.enabled:
        db.rollback()
        return _conflict(
            SERVER_DISABLED_CODE, f"{name} is disabled and cannot be made active"
        )

    try:
        result = activate(db, kind, body.confirmed_account_ids)
        db.commit()
    except MediaServerNotSavedError:
        db.rollback()
        raise _not_configured() from None
    except NoAdminLeftError:
        db.rollback()
        return _conflict(
            NO_ADMIN_LEFT_CODE,
            f"Switching to {kind} would leave no admin able to sign in",
        )
    except LockedOutAccountsChangedError as exc:
        db.rollback()
        rows = db.execute(
            select(User.id, User.name)
            .where(User.id.in_(exc.locked_out_ids))
            .order_by(User.name_key)
        ).all()
        accounts = [{"id": row.id, "name": row.name} for row in rows]
        return _conflict(
            ACCOUNTS_CHANGED_CODE,
            "The accounts that would be locked out have changed",
            accounts=accounts,
        )
    except Exception:
        db.rollback()
        raise

    clear_cache()
    db.refresh(result)
    return MediaServerResponse.model_validate(result)
