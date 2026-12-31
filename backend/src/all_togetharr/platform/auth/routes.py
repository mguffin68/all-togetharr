"""Authentication routes: setup, login, logout, me."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.media_server.jellyfin import JellyfinError, authenticate_full
from all_togetharr.media_server.servers import server_name
from all_togetharr.media_server.service import (
    get_media_server,
    get_media_server_config,
    list_media_servers,
)
from all_togetharr.media_server.silo import authenticate_silo
from all_togetharr.notifications.schemas import NTFY_TOPIC_MESSAGE, is_valid_ntfy_topic
from all_togetharr.platform.auth.deps import OTHER_USER_MESSAGE, get_current_user
from all_togetharr.platform.auth.linking import (
    LinkChangeRefused,
    check_link_change_allowed,
    sign_out_stored_silo_token,
)
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.auth.sessions import (
    SESSION_COOKIE,
    _hash_token,
    clear_session_cookie,
    create_session,
    delete_session,
    delete_user_sessions,
    set_session_cookie,
)
from all_togetharr.platform.auth.users import (
    MAX_NAME_LENGTH,
    MAX_PASSWORD_LENGTH,
    UserExistsError,
    _non_local_password_message,
    authenticate,
    create_user,
    set_password,
    verify_password,
)
from all_togetharr.platform.db import acquire_sqlite_write_lock, get_session
from all_togetharr.platform.settings_store import SettingsStore
from all_togetharr.platform.setup_state import (
    SETUP_DONE,
    read_setup_state,
    start_setup,
)


class Credentials(BaseModel):
    name: Annotated[
        str,
        StringConstraints(max_length=MAX_NAME_LENGTH),
    ]
    password: Annotated[
        str,
        StringConstraints(max_length=MAX_PASSWORD_LENGTH),
    ]


class ChangePasswordRequest(BaseModel):
    current_password: Annotated[
        str,
        StringConstraints(max_length=MAX_PASSWORD_LENGTH),
    ]
    new_password: Annotated[
        str,
        StringConstraints(max_length=MAX_PASSWORD_LENGTH),
    ]


class LinkableServer(BaseModel):
    kind: str
    name: str
    active: bool


class UserResponse(BaseModel):
    id: int
    name: str
    role: str
    auth_source: str
    ntfy_topic: str | None = None
    jellyfin_linked: bool = False
    silo_linked: bool = False
    linkable_servers: list[LinkableServer] | None = None
    setup_state: str | None = None

    model_config = {"from_attributes": True}

    @model_validator(mode="before")
    @classmethod
    def _linked(cls, data):
        if not isinstance(data, dict):
            return {
                "id": data.id,
                "name": data.name,
                "role": data.role,
                "auth_source": data.auth_source,
                "ntfy_topic": data.ntfy_topic,
                "jellyfin_linked": data.jellyfin_user_id is not None,
                "silo_linked": data.silo_user_id is not None,
            }
        return data


def _user_response(db: Session, request: Request, user: User) -> UserResponse:
    """Build the user response, carrying setup_state only for an unfinished admin."""
    response = UserResponse.model_validate(user)
    if user.role == Role.ADMIN:
        store = SettingsStore(db, request.app.state.secret_box)
        state = read_setup_state(store)
        if state != SETUP_DONE:
            response.setup_state = state
    return response


class NtfyTopicRequest(BaseModel):
    ntfy_topic: str | None
    # Who typed it. Another tab may have signed in someone else since then.
    user_id: int | None = None


router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def get_jellyfin_auth() -> Callable[[str, str, str], tuple[str, str, str]]:
    """Return the authenticate_full function.

    It returns (jellyfin_user_id, jellyfin_user_name, access_token).
    Tests can override this dependency to inject a MockTransport.
    """
    return authenticate_full


def get_silo_auth() -> Callable[[str, str, str], tuple[str, str, str]]:
    """Return the authenticate_silo function.

    It returns (silo_user_id, silo_user_name, access_token).
    Tests can override this dependency to inject a MockTransport.
    """
    return authenticate_silo


def _raise_jellyfin_auth_error(exc: JellyfinError) -> None:
    if exc.kind == "unauthorized":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid name or password",
        ) from exc
    if exc.kind == "unreachable":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Couldn't reach Jellyfin.",
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Jellyfin sent an unexpected response.",
    ) from exc


def _raise_silo_auth_error(exc: JellyfinError) -> None:
    if exc.kind == "unauthorized":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid name or password",
        ) from exc
    if exc.kind == "login_rejected":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Silo rejected these sign-in details. "
                "Check the name, password and profile."
            ),
        ) from exc
    if exc.kind == "rate_limited":
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Silo is limiting sign-ins. Wait a moment and try again.",
        ) from exc
    if exc.kind == "unreachable":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Couldn't reach Silo.",
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail="Silo sent an unexpected response.",
    ) from exc


def _ensure_active_server_unchanged(
    db: Session, kind: str, base_url: str
) -> None:
    """Refuse a sign-in when the active server changed while it was away."""
    fresh = get_media_server_config(db)
    if (
        fresh is None
        or fresh.kind != kind
        or fresh.base_url != base_url
        or not fresh.enabled
    ):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The active media server changed during sign-in.",
        )


def _ensure_link_server_unchanged(
    db: Session, kind: str, base_url: str
) -> None:
    """Refuse a link change when the server changed while it was away."""
    fresh = get_media_server(db, kind)
    if (
        fresh is None
        or fresh.kind != kind
        or fresh.base_url != base_url
        or not fresh.enabled
    ):
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The media server changed while linking.",
        )


@router.get("/setup")
def get_setup(db: Annotated[Session, Depends(get_session)]):
    count = db.scalar(select(func.count()).select_from(User))
    active = get_media_server_config(db)
    enabled_active = active if active is not None and active.enabled else None
    jellyfin_enabled = (
        enabled_active is not None and enabled_active.kind == "jellyfin"
    )
    media_server = (
        {"kind": enabled_active.kind, "name": server_name(enabled_active.kind)}
        if enabled_active is not None
        else None
    )
    return {
        "required": count == 0,
        "jellyfin_enabled": jellyfin_enabled,
        "media_server": media_server,
    }


@router.post(
    "/setup",
    status_code=201,
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def post_setup(
    req: Credentials,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
):
    acquire_sqlite_write_lock(db)
    count = db.scalar(select(func.count()).select_from(User))
    if count > 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Already configured",
        )

    try:
        user = create_user(
            db, req.name, Role.ADMIN, password=req.password
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    token = create_session(db, user)
    start_setup(SettingsStore(db, request.app.state.secret_box))
    db.commit()
    set_session_cookie(response, request, token)
    return _user_response(db, request, user)


@router.post("/login", response_model=UserResponse, response_model_exclude_unset=True)
def post_login(
    req: Credentials,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
):
    user = authenticate(db, req.name, req.password)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid name or password",
        )

    token = create_session(db, user)
    db.commit()
    set_session_cookie(response, request, token)
    return _user_response(db, request, user)


class JellyfinCredentials(BaseModel):
    model_config = {"strict": True}
    username: Annotated[
        str,
        StringConstraints(min_length=1, max_length=100),
    ]
    password: Annotated[
        str,
        StringConstraints(max_length=1000),
    ]


class SiloCredentials(BaseModel):
    model_config = {"strict": True}
    username: Annotated[
        str,
        StringConstraints(min_length=1, max_length=100),
    ]
    password: Annotated[
        str,
        StringConstraints(max_length=1000),
    ]


@router.post(
    "/jellyfin", response_model=UserResponse, response_model_exclude_unset=True
)
def post_jellyfin(
    req: JellyfinCredentials,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
    jellyfin_auth: Annotated[
        Callable[[str, str, str], tuple[str, str, str]],
        Depends(get_jellyfin_auth),
    ],
):
    config = get_media_server_config(db)
    if config is None or config.kind != "jellyfin" or not config.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Jellyfin sign-in isn't available.",
        )
    base_url = config.base_url

    try:
        jellyfin_user_id, jellyfin_name, access_token = jellyfin_auth(
            base_url, req.username, req.password
        )
    except JellyfinError as exc:
        _raise_jellyfin_auth_error(exc)

    acquire_sqlite_write_lock(db)
    _ensure_active_server_unchanged(db, "jellyfin", base_url)

    # Check if user already exists with this jellyfin_user_id
    existing = db.scalar(
        select(User).where(User.jellyfin_user_id == jellyfin_user_id)
    )
    if existing is None:
        # User doesn't exist yet - check if name is taken
        name_key = jellyfin_name.strip().casefold()
        name_taken = db.scalar(
            select(User.id).where(User.name_key == name_key)
        )
        if name_taken is not None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An account named {jellyfin_name} already exists. Ask an admin.",
            )
        try:
            existing = create_user(
                db, jellyfin_name, Role.REQUESTER,
                auth_source=AuthSource.JELLYFIN,
                jellyfin_user_id=jellyfin_user_id,
            )
        except UserExistsError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An account named {jellyfin_name} already exists. Ask an admin.",
            ) from None
        except ValueError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The server returned a name that cannot be used.",
            ) from None

    # Refresh the stored Jellyfin access token on every sign-in.
    existing.jellyfin_token_encrypted = request.app.state.secret_box.encrypt(
        access_token
    )

    token = create_session(db, existing)
    db.commit()
    set_session_cookie(response, request, token)
    return _user_response(db, request, existing)


@router.post("/silo", response_model=UserResponse, response_model_exclude_unset=True)
def post_silo(
    req: SiloCredentials,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
    silo_auth: Annotated[
        Callable[[str, str, str], tuple[str, str, str]],
        Depends(get_silo_auth),
    ],
):
    config = get_media_server_config(db)
    if config is None or config.kind != "silo" or not config.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Silo sign-in isn't available.",
        )
    base_url = config.base_url

    try:
        silo_user_id, silo_name, access_token = silo_auth(
            base_url, req.username, req.password
        )
    except JellyfinError as exc:
        _raise_silo_auth_error(exc)

    acquire_sqlite_write_lock(db)
    _ensure_active_server_unchanged(db, "silo", base_url)

    existing = db.scalar(select(User).where(User.silo_user_id == silo_user_id))
    if existing is None:
        name_key = silo_name.strip().casefold()
        name_taken = db.scalar(
            select(User.id).where(User.name_key == name_key)
        )
        if name_taken is not None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An account named {silo_name} already exists. Ask an admin.",
            )
        try:
            existing = create_user(
                db, silo_name, Role.REQUESTER,
                auth_source=AuthSource.SILO,
                silo_user_id=silo_user_id,
            )
        except UserExistsError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"An account named {silo_name} already exists. Ask an admin.",
            ) from None
        except ValueError:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="The server returned a name that cannot be used.",
            ) from None

    existing.silo_token_encrypted = request.app.state.secret_box.encrypt(
        access_token
    )

    token = create_session(db, existing)
    db.commit()
    set_session_cookie(response, request, token)
    return _user_response(db, request, existing)


@router.post(
    "/me/jellyfin-link",
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def post_me_jellyfin_link(
    req: JellyfinCredentials,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    jellyfin_auth: Annotated[
        Callable[[str, str, str], tuple[str, str, str]],
        Depends(get_jellyfin_auth),
    ],
):
    """Link the signed-in user's own account to a Jellyfin user."""
    server = get_media_server(db, "jellyfin")
    if server is None or not server.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Jellyfin isn't set up.",
        )
    base_url = server.base_url

    try:
        jellyfin_user_id, _jellyfin_name, access_token = jellyfin_auth(
            base_url, req.username, req.password
        )
    except JellyfinError as exc:
        _raise_jellyfin_auth_error(exc)

    acquire_sqlite_write_lock(db)
    _ensure_link_server_unchanged(db, "jellyfin", base_url)

    existing = db.scalar(
        select(User).where(User.jellyfin_user_id == jellyfin_user_id)
    )
    if existing is not None and existing.id != user.id:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another account is already linked to that Jellyfin user.",
        )

    try:
        check_link_change_allowed(
            db, user, "jellyfin", new_id=jellyfin_user_id
        )
    except LinkChangeRefused as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None

    user.jellyfin_user_id = jellyfin_user_id
    user.jellyfin_token_encrypted = request.app.state.secret_box.encrypt(
        access_token
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another account is already linked to that Jellyfin user.",
        ) from None
    return user


@router.delete(
    "/me/jellyfin-link",
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def delete_me_jellyfin_link(
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Unlink the signed-in user's own account from Jellyfin."""
    acquire_sqlite_write_lock(db)
    try:
        check_link_change_allowed(db, user, "jellyfin", new_id=None)
    except LinkChangeRefused as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None

    user.jellyfin_user_id = None
    user.jellyfin_token_encrypted = None
    db.commit()
    return user


@router.post(
    "/me/silo-link",
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def post_me_silo_link(
    req: SiloCredentials,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
    silo_auth: Annotated[
        Callable[[str, str, str], tuple[str, str, str]],
        Depends(get_silo_auth),
    ],
):
    """Link the signed-in user's own account to a Silo user."""
    server = get_media_server(db, "silo")
    if server is None or not server.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Silo isn't set up.",
        )
    base_url = server.base_url

    try:
        silo_user_id, _silo_name, access_token = silo_auth(
            base_url, req.username, req.password
        )
    except JellyfinError as exc:
        _raise_silo_auth_error(exc)

    acquire_sqlite_write_lock(db)
    _ensure_link_server_unchanged(db, "silo", base_url)

    existing = db.scalar(select(User).where(User.silo_user_id == silo_user_id))
    if existing is not None and existing.id != user.id:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another account is already linked to that Silo user.",
        )

    try:
        check_link_change_allowed(db, user, "silo", new_id=silo_user_id)
    except LinkChangeRefused as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None

    user.silo_user_id = silo_user_id
    user.silo_token_encrypted = request.app.state.secret_box.encrypt(
        access_token
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another account is already linked to that Silo user.",
        ) from None
    return user


@router.delete(
    "/me/silo-link",
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def delete_me_silo_link(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Unlink the signed-in user's own account from Silo."""
    acquire_sqlite_write_lock(db)
    try:
        check_link_change_allowed(db, user, "silo", new_id=None)
    except LinkChangeRefused as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from None

    encrypted_token = user.silo_token_encrypted
    server = get_media_server(db, "silo")
    base_url = server.base_url if server is not None else None
    user.silo_user_id = None
    user.silo_token_encrypted = None
    db.commit()

    sign_out_stored_silo_token(
        request.app.state.secret_box, base_url, encrypted_token
    )
    return user


@router.post("/logout")
def post_logout(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_session)],
):
    cookie = request.cookies.get(SESSION_COOKIE)
    if cookie is not None:
        delete_session(db, cookie)
        db.commit()
    clear_session_cookie(response, request)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get(
    "/me", response_model=UserResponse, response_model_exclude_unset=True
)
def get_me(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    response = _user_response(db, request, user)
    response.linkable_servers = [
        LinkableServer(
            kind=server.kind,
            name=server_name(server.kind),
            active=server.is_active,
        )
        for server in list_media_servers(db)
        if server.enabled
    ]
    return response


@router.patch(
    "/me/ntfy-topic",
    response_model=UserResponse,
    response_model_exclude_unset=True,
)
def patch_me_ntfy_topic(
    req: NtfyTopicRequest,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    """Set or clear the signed-in user's own ntfy topic."""
    if req.user_id is not None and req.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=OTHER_USER_MESSAGE,
        )

    topic = (req.ntfy_topic or "").strip()
    if not topic:
        user.ntfy_topic = None
    elif not is_valid_ntfy_topic(topic):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=NTFY_TOPIC_MESSAGE,
        )
    else:
        user.ntfy_topic = topic

    db.commit()
    return user


@router.patch("/me/password", status_code=204)
def patch_me_password(
    req: ChangePasswordRequest,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    user: Annotated[User, Depends(get_current_user)],
):
    if user.auth_source != AuthSource.LOCAL:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=_non_local_password_message(user.auth_source),
        )

    if not verify_password(req.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is wrong.",
        )

    try:
        set_password(db, user, req.new_password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    current_token = request.cookies.get(SESSION_COOKIE)
    current_token_hash = _hash_token(current_token) if current_token else None

    delete_user_sessions(db, user.id, except_token_hash=current_token_hash)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
