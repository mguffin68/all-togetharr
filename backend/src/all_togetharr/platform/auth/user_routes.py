"""Admin user management routes: list, create, update, delete."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.media_server.service import get_media_server
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.linking import (
    LinkChangeRefused,
    check_link_change_allowed,
    sign_out_stored_silo_token,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.sessions import (
    SESSION_COOKIE,
    _hash_token,
    delete_user_sessions,
)
from all_togetharr.platform.auth.users import (
    MAX_NAME_LENGTH,
    MAX_PASSWORD_LENGTH,
    LastAdminError,
    UserExistsError,
    change_role,
    create_user,
    delete_user,
    list_users,
    set_password,
)
from all_togetharr.platform.db import acquire_sqlite_write_lock, get_session


class AdminUserListResponse(BaseModel):
    items: list[AdminUserResponse] = Field(..., description="List of users")


class CreateUserRequest(BaseModel):
    name: Annotated[
        str,
        StringConstraints(max_length=MAX_NAME_LENGTH),
    ]
    role: str
    password: Annotated[
        str,
        StringConstraints(max_length=MAX_PASSWORD_LENGTH),
    ]


class PatchUserRequest(BaseModel):
    role: str | None = None
    password: Annotated[
        str | None,
        StringConstraints(max_length=MAX_PASSWORD_LENGTH),
    ] = None
    jellyfin_user_id: str | None = None
    silo_user_id: str | None = None


class AdminUserResponse(BaseModel):
    id: int
    name: str
    role: str
    auth_source: str
    jellyfin_user_id: str | None
    created_at: datetime
    silo_linked: bool = False

    model_config = {"from_attributes": True}

    @model_validator(mode="before")
    @classmethod
    def _silo_linked(cls, data):
        if not isinstance(data, dict):
            return {
                "id": data.id,
                "name": data.name,
                "role": data.role,
                "auth_source": data.auth_source,
                "jellyfin_user_id": data.jellyfin_user_id,
                "created_at": data.created_at,
                "silo_linked": data.silo_user_id is not None,
            }
        return data


router = APIRouter(prefix="/api/v1/users", tags=["users"])


JELLYFIN_USER_ID_RE = re.compile(r"[0-9a-f]{32}")


def _validate_role(role_str: str) -> Role:
    try:
        return Role(role_str)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid role: {role_str!r}",
        ) from exc


def _validate_name(name: str) -> str:
    trimmed = name.strip()
    if not trimmed:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="name must not be blank",
        )
    if len(trimmed) > MAX_NAME_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="name exceeds maximum length",
        )
    return trimmed


@router.get("", response_model=AdminUserListResponse)
def get_users(
    db: Annotated[Session, Depends(get_session)],
    _admin: Annotated[User, Depends(require_role(Role.ADMIN))],
):
    users = list_users(db)
    return AdminUserListResponse(items=users)


@router.post("", status_code=201, response_model=AdminUserResponse)
def create_user_route(
    req: CreateUserRequest,
    db: Annotated[Session, Depends(get_session)],
    _admin: Annotated[User, Depends(require_role(Role.ADMIN))],
):
    trimmed = _validate_name(req.name)
    role = _validate_role(req.role)

    try:
        user = create_user(db, trimmed, role, password=req.password)
    except UserExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A user named {trimmed} already exists.",
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    db.commit()
    return user


@router.patch("/{user_id}", response_model=AdminUserResponse)
def patch_user(
    user_id: int,
    req: PatchUserRequest,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
    current_user: Annotated[User, Depends(require_role(Role.ADMIN))],
):
    if (
        req.role is None
        and req.password is None
        and "jellyfin_user_id" not in req.model_fields_set
        and "silo_user_id" not in req.model_fields_set
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="At least one of role, password or jellyfin_user_id must be provided",
        )

    if (
        "silo_user_id" in req.model_fields_set
        and req.silo_user_id is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="silo_user_id can only be cleared (null)",
        )

    acquire_sqlite_write_lock(db)
    user = db.get(User, user_id)
    if user is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    silo_sign_out: tuple[str | None, str | None] | None = None
    try:
        if "jellyfin_user_id" in req.model_fields_set:
            raw = req.jellyfin_user_id
            if raw is None or not raw.strip():
                try:
                    check_link_change_allowed(
                        db, user, "jellyfin", new_id=None, admin=True
                    )
                except LinkChangeRefused as exc:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=str(exc),
                    ) from None
                user.jellyfin_user_id = None
                user.jellyfin_token_encrypted = None
            else:
                value = raw.strip().replace("-", "").lower()
                if not JELLYFIN_USER_ID_RE.fullmatch(value):
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Invalid Jellyfin user id",
                    )
                try:
                    check_link_change_allowed(
                        db, user, "jellyfin", new_id=value, admin=True
                    )
                except LinkChangeRefused as exc:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=str(exc),
                    ) from None
                clash = db.scalar(
                    select(User.id).where(
                        User.jellyfin_user_id == value,
                        User.id != user.id,
                    )
                )
                if clash is not None:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Another account is already linked to that Jellyfin user.",
                    )
                if value != user.jellyfin_user_id:
                    # The admin cannot obtain a token for the new account, so
                    # any stored token belongs to the previous Jellyfin user.
                    user.jellyfin_token_encrypted = None
                user.jellyfin_user_id = value

        if "silo_user_id" in req.model_fields_set:
            try:
                check_link_change_allowed(
                    db, user, "silo", new_id=None, admin=True
                )
            except LinkChangeRefused as exc:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(exc),
                ) from None
            stored_token = user.silo_token_encrypted
            server = get_media_server(db, "silo")
            silo_sign_out = (
                server.base_url if server is not None else None,
                stored_token,
            )
            user.silo_user_id = None
            user.silo_token_encrypted = None

        if req.role is not None:
            role = _validate_role(req.role)
            try:
                change_role(db, user, role)
            except LastAdminError as exc:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(exc),
                ) from exc

        if req.password is not None:
            try:
                set_password(db, user, req.password)
            except UserExistsError as exc:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=str(exc),
                ) from exc
            except ValueError as exc:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc

            current_cookie = request.cookies.get(SESSION_COOKIE)
            except_hash = _hash_token(current_cookie) if current_cookie else None

            delete_user_sessions(db, user.id, except_token_hash=except_hash)

        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another account is already linked to that Jellyfin user.",
        ) from exc

    if silo_sign_out is not None:
        base_url, stored_token = silo_sign_out
        sign_out_stored_silo_token(
            request.app.state.secret_box, base_url, stored_token
        )
    return user


@router.delete("/{user_id}", status_code=204)
def delete_user_route(
    user_id: int,
    db: Annotated[Session, Depends(get_session)],
    _admin: Annotated[User, Depends(require_role(Role.ADMIN))],
):
    acquire_sqlite_write_lock(db)
    user = db.get(User, user_id)
    if user is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    try:
        delete_user(db, user)
    except LastAdminError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)