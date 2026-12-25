"""Notification channel CRUD routes (admin-only)."""

import json
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Path, Request, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.schemas import (
    TYPE_FIELDS,
    ChannelCreateBody,
    ChannelResponse,
    ChannelUpdateBody,
    SettingsResponse,
    SettingsUpdateBody,
    get_app_url,
    get_ntfy_base_url,
    split_settings,
    validate_channel_type,
    validate_events,
    validate_settings,
)
from all_togetharr.notifications.senders import Message, NotificationError, send
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import SettingsStore

router = APIRouter(prefix="/api/v1/notifications", tags=["notifications"])


def _secret_set(channel: NotificationChannel, secret_box: SecretBox) -> list[str]:
    """Return the names of secret fields with a non-empty decrypted value."""
    if not channel.secrets_encrypted:
        return []
    try:
        decrypted = secret_box.decrypt(channel.secrets_encrypted)
        data = json.loads(decrypted)
    except Exception:
        return []
    return [k for k, v in data.items() if v]


def _build_response(
    channel: NotificationChannel, secret_box: SecretBox
) -> ChannelResponse:
    return ChannelResponse(
        id=channel.id,
        type=channel.type,
        name=channel.name,
        enabled=channel.enabled,
        events=channel.events,
        settings=channel.settings,
        secrets_set=_secret_set(channel, secret_box),
        created_at=channel.created_at.isoformat().replace("+00:00", "Z"),
    )


def _validation_error(exc: ValueError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail=str(exc),
    )


# ── Settings ────────────────────────────────────────────────────────────


@router.get(
    "/settings",
    response_model=SettingsResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def get_notification_settings(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> SettingsResponse:
    store = SettingsStore(db, request.app.state.secret_box)
    base_url = get_ntfy_base_url(store)
    app_url = get_app_url(store)
    return SettingsResponse(ntfy_base_url=base_url, app_url=app_url)


@router.put(
    "/settings",
    response_model=SettingsResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def put_notification_settings(
    body: SettingsUpdateBody,
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> SettingsResponse:
    store = SettingsStore(db, request.app.state.secret_box)
    url = body.ntfy_base_url
    if not (url.startswith("http://") or url.startswith("https://")):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="ntfy_base_url must start with http:// or https://",
        )
    url = url.rstrip("/")

    app_url = body.app_url.strip().rstrip("/")
    if app_url and not (
        app_url.startswith("http://") or app_url.startswith("https://")
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="app_url must start with http:// or https://",
        )

    store.set("notifications.ntfy_base_url", url)
    store.set("notifications.app_url", app_url)
    db.commit()
    return SettingsResponse(ntfy_base_url=url, app_url=app_url)


# ── Channels ────────────────────────────────────────────────────────────


class ChannelListResponse(BaseModel):
    items: list[ChannelResponse]


@router.get(
    "/channels",
    response_model=ChannelListResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def list_channels(
    db: Annotated[Session, Depends(get_session)],
    request: Request,
) -> ChannelListResponse:
    secret_box: SecretBox = request.app.state.secret_box
    channels = (
        db.execute(
            select(NotificationChannel)
            .order_by(NotificationChannel.id)
        )
        .scalars()
        .all()
    )
    return ChannelListResponse(
        items=[_build_response(ch, secret_box) for ch in channels]
    )


@router.post(
    "/channels",
    response_model=ChannelResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def create_channel(
    body: ChannelCreateBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
) -> ChannelResponse:
    secret_box: SecretBox = request.app.state.secret_box

    try:
        validate_channel_type(body.type)
    except ValueError as exc:
        raise _validation_error(exc) from None

    # Validate name
    name = body.name.strip()
    if not name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="name must be 1-100 characters after trimming",
        )
    if len(name) > 100:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="name must be 1-100 characters after trimming",
        )

    # Validate events
    try:
        events = validate_events(body.events)
    except ValueError as exc:
        raise _validation_error(exc) from None

    # Validate settings
    try:
        validated_settings = validate_settings(body.type, body.settings)
    except ValueError as exc:
        raise _validation_error(exc) from None

    public_settings, secrets = split_settings(validated_settings, body.type)

    # Encrypt secrets
    secrets_encrypted = None
    if secrets:
        secrets_encrypted = secret_box.encrypt(json.dumps(secrets))

    channel = NotificationChannel(
        type=body.type,
        name=name,
        enabled=body.enabled,
        events=events,
        settings=public_settings,
        secrets_encrypted=secrets_encrypted,
    )
    db.add(channel)
    db.commit()
    db.refresh(channel)
    return _build_response(channel, secret_box)


@router.put(
    "/channels/{channel_id}",
    response_model=ChannelResponse,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def update_channel(
    channel_id: Annotated[int, Path(gt=0, le=2147483647)],
    body: ChannelUpdateBody,
    db: Annotated[Session, Depends(get_session)],
    request: Request,
) -> ChannelResponse:
    secret_box: SecretBox = request.app.state.secret_box

    channel = db.get(NotificationChannel, channel_id)
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel not found",
        )

    # Name
    if body.name is not None:
        name = body.name.strip()
        if not name or len(name) > 100:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="name must be 1-100 characters after trimming",
            )
        channel.name = name

    # Enabled
    if body.enabled is not None:
        channel.enabled = body.enabled

    # Events
    if body.events is not None:
        try:
            channel.events = validate_events(body.events)
        except ValueError as exc:
            raise _validation_error(exc) from None

    # Settings
    if body.settings is not None:
        # For PUT: a secret field that is missing or "" keeps the saved value.
        # Skip the required check for any secret field that is missing or empty
        # when a saved value exists. Non-secret required fields (ntfy topic)
        # are still required.
        settings_for_validation: dict[str, Any] = {}
        skip_required: list[str] = []

        # Determine which secret fields to skip: missing or empty when saved
        existing_secrets: dict[str, Any] = {}
        if channel.secrets_encrypted:
            try:
                existing_secrets = json.loads(
                    secret_box.decrypt(channel.secrets_encrypted)
                )
            except Exception:
                existing_secrets = {}

        for field_name, is_secret, _required in TYPE_FIELDS[channel.type]:
            if field_name in body.settings:
                val = body.settings[field_name]
                if is_secret and val == "":
                    skip_required.append(field_name)
                    continue  # keep existing, skip validation
                settings_for_validation[field_name] = val
            elif is_secret and field_name in existing_secrets:
                # Secret field is missing from body but has a saved value
                skip_required.append(field_name)

        try:
            validated_settings = validate_settings(
                channel.type, settings_for_validation,
                skip_required=skip_required,
            )
        except ValueError as exc:
            raise _validation_error(exc) from None

        public_settings, new_secrets = split_settings(
            validated_settings, channel.type
        )

        # Merge: new secrets replace only if non-empty
        for field_name in new_secrets:
            if new_secrets[field_name]:
                existing_secrets[field_name] = new_secrets[field_name]

        # Non-secret fields: replace entirely
        channel.settings = public_settings

        # Encrypt merged secrets
        if existing_secrets:
            channel.secrets_encrypted = secret_box.encrypt(
                json.dumps(existing_secrets)
            )
        elif channel.secrets_encrypted and not existing_secrets:
            channel.secrets_encrypted = None

    db.commit()
    db.refresh(channel)
    return _build_response(channel, secret_box)


def get_notification_transport() -> httpx.BaseTransport | None:
    """Return the transport for notification sends.

    Tests can override this dependency to inject a MockTransport.
    """
    return None


@router.post(
    "/channels/{channel_id}/test",
    response_model=dict,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def test_channel(
    channel_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
    request: Request,
    transport: Annotated[
        httpx.BaseTransport | None,
        Depends(get_notification_transport),
    ],
) -> dict:
    """Send a test notification through the given channel."""
    channel = db.get(NotificationChannel, channel_id)
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel not found",
        )

    store = SettingsStore(db, request.app.state.secret_box)
    ntfy_base_url = get_ntfy_base_url(store)

    message = Message(
        event="test",
        title="Test notification",
        body="This is a test from all-togetharr.",
    )

    try:
        # Decrypt secrets
        secrets: dict[str, str] = {}
        if channel.secrets_encrypted:
            secret_box: SecretBox = request.app.state.secret_box
            try:
                secrets = json.loads(secret_box.decrypt(channel.secrets_encrypted))
            except Exception:
                raise NotificationError("Channel secrets could not be read") from None

        # Validate required secrets
        required_secrets = [
            field for field, is_secret, is_required in TYPE_FIELDS.get(channel.type, [])
            if is_secret and is_required
        ]
        for field in required_secrets:
            if not secrets.get(field):
                raise NotificationError("Channel secrets could not be read")

        send(
            channel.type,
            channel.settings,
            secrets,
            ntfy_base_url,
            message,
            transport=transport,
        )
    except NotificationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from None

    return {"ok": True}


@router.delete(
    "/channels/{channel_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_role(Role.ADMIN))],
)
def delete_channel(
    channel_id: Annotated[int, Path(gt=0, le=2147483647)],
    db: Annotated[Session, Depends(get_session)],
) -> None:
    channel = db.get(NotificationChannel, channel_id)
    if channel is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Channel not found",
        )
    db.delete(channel)
    db.commit()
