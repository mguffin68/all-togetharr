"""Notification queueing and delivery service."""

import json
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.notifications.schemas import EVENTS, TYPE_FIELDS, get_app_url, get_ntfy_base_url
from all_togetharr.notifications.senders import Message, NotificationError, send
from all_togetharr.platform.auth.models import User
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.jobs.queue import enqueue
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import SettingsStore

SEND_JOB = "send_notification"
PERSONAL_JOB = "send_personal_notification"
MAX_ATTEMPTS = 4


def queue_event(
    db: Session,
    event: str,
    title: str,
    body: str,
    *,
    poster_url: str | None = None,
    fields: tuple[tuple[str, str], ...] | list[tuple[str, str]] = (),
    title_id: int | None = None,
) -> int:
    """Queue a send_notification job for every matching enabled channel.

    Returns the number of jobs queued.  Does NOT commit.
    Raises ``ValueError`` if *event* is not in ``EVENTS``.

    An exact duplicate of a job that is already pending (same channel, event,
    title, body, poster, fields and title id) is not queued again.
    """
    if event not in EVENTS:
        raise ValueError(f"Unknown event: {event}")

    channels = db.execute(
        select(NotificationChannel)
        .where(NotificationChannel.enabled.is_(True))
    ).scalars().all()

    pending = db.execute(
        select(Job)
        .where(Job.name == SEND_JOB, Job.status == JobStatus.PENDING)
    ).scalars().all()

    count = 0
    for ch in channels:
        if event in ch.events:
            payload: dict[str, Any] = {
                "channel_id": ch.id,
                "event": event,
                "title": title,
                "body": body,
            }
            if isinstance(poster_url, str) and poster_url:
                payload["poster_url"] = poster_url
            if fields:
                payload["fields"] = [[k, v] for k, v in fields]
            if title_id is not None:
                payload["title_id"] = title_id
            if any(existing.payload == payload for existing in pending):
                continue
            enqueue(
                db,
                SEND_JOB,
                payload,
                max_attempts=MAX_ATTEMPTS,
            )
            count += 1

    return count


def queue_personal(
    db: Session,
    user_id: int,
    title: str,
    body: str,
) -> None:
    """Queue a personal notification job for one user.

    Does NOT commit.
    """
    enqueue(
        db,
        PERSONAL_JOB,
        {"user_id": user_id, "title": title, "body": body},
        max_attempts=MAX_ATTEMPTS,
    )


def deliver_personal(
    db: Session,
    payload: dict[str, Any],
    *,
    secret_box: SecretBox,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Deliver a notification to the requesting user's own ntfy topic.

    Returns silently if the user is gone or has no ntfy topic.
    Raises ``NotificationError`` so the runner retries.
    """
    user = db.get(User, payload["user_id"])
    if user is None or not user.ntfy_topic:
        return

    send(
        "ntfy",
        {"topic": user.ntfy_topic},
        {},
        get_ntfy_base_url(SettingsStore(db, secret_box)),
        Message("personal", payload["title"], payload["body"]),
        transport=transport,
    )


def deliver(
    db: Session,
    payload: dict[str, Any],
    *,
    secret_box: SecretBox,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Deliver a single notification job.

    Loads the channel, decrypts secrets, and calls ``send``.
    Raises ``NotificationError`` so the runner retries.
    Returns silently if the channel is missing or disabled.
    """
    return _deliver(db, payload, secret_box=secret_box, transport=transport)


def _deliver(
    db: Session,
    payload: dict[str, Any],
    *,
    secret_box: SecretBox,
    transport: httpx.BaseTransport | None = None,
) -> None:
    channel_id = payload["channel_id"]
    channel = db.get(NotificationChannel, channel_id)

    if channel is None or not channel.enabled:
        return

    # Decrypt secrets
    secrets: dict[str, str] = {}
    if channel.secrets_encrypted:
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

    # Get ntfy base URL
    store = SettingsStore(db, secret_box)
    ntfy_base_url = get_ntfy_base_url(store)
    app_url = get_app_url(store)

    fields = tuple((str(k), str(v)) for k, v in (payload.get("fields") or ()))
    title_id = payload.get("title_id")
    url = None
    if app_url and title_id is not None:
        url = f"{app_url.rstrip('/')}/titles/{title_id}"

    message = Message(
        event=payload["event"],
        title=payload["title"],
        body=payload["body"],
        poster_url=payload.get("poster_url"),
        fields=fields,
        url=url,
    )

    send(
        channel.type,
        channel.settings,
        secrets,
        ntfy_base_url,
        message,
        transport=transport,
    )
