"""High-level notification helper for history-event call sites.

Each call site (grab, monitor, importer, requests) calls ``notify``
after ``record_event`` so that enabled channels receive a push
notification for the corresponding event.
"""

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.notifications.service import queue_event, queue_personal
from all_togetharr.requests.models import MediaRequest, RequestStatus

if TYPE_CHECKING:
    from all_togetharr.catalog.models import Title
    from all_togetharr.platform.auth.models import User

logger = logging.getLogger("all_togetharr.notifications")

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/"

EVENT_LABELS = {
    "requested": "Requested",
    "grabbed": "Grabbed",
    "imported": "Imported",
    "upgrade": "Upgrade",
    "available": "Available",
    "download_failed": "Download failed",
    "download_warning": "Download warning",
    "import_failed": "Import failed",
    "deleted": "Deleted",
}

#: Message-title prefix for each personal (per-requester) event.
REQUESTER_EVENT_TITLES = {
    "available": "Ready to watch",
    "failed": "Couldn't get",
}


def poster_url_for(title: "Title") -> str | None:
    """Absolute https poster URL for a push message, or None.

    An explicit ``poster_override_url`` wins when it is an https URL;
    otherwise a ``poster_path`` is expanded to a TMDB ``w342`` image URL.
    Relative or ``http`` values are rejected: channels such as Discord
    fetch the thumbnail themselves and need a public absolute URL.
    """
    override = title.poster_override_url
    if isinstance(override, str) and override.startswith("https://"):
        return override

    path = title.poster_path
    if isinstance(path, str) and path:
        if path.startswith("/"):
            return f"{TMDB_IMAGE_BASE}w342{path}"
    return None


def notify(
    db: Session,
    event: str,
    title: "Title",
    *,
    label: str | None = None,
    user_name: str | None = None,
    detail: str | None = None,
    fields: list[tuple[str, str]] | None = None,
) -> None:
    """Queue a notification job for *event* on *title*.

    Message title::

        "<Event label>: <Title name> (<year>)"

    Message body is one plain-text line per present field:

        Title: <name> (<year>)
        Episode: <label>
        User: <user_name>
        <detail>

    Structured *fields* (name/value pairs) ride alongside the body on the job
    payload and are rendered only by providers that support them (e.g. the
    Discord embed); the plain-text body above is unchanged.

    Errors are caught and logged; ``notify`` never raises.
    """
    if event not in EVENT_LABELS:
        event_label = event
    else:
        event_label = EVENT_LABELS[event]

    try:
        if title is None:
            return

        # Build title string
        name = title.name
        year_str = f" ({title.year})" if title.year is not None else ""
        msg_title = f"{event_label}: {name}{year_str}"

        # Build body lines
        body_lines: list[str] = []
        year_line = f"{name}{year_str}"
        body_lines.append(f"Title: {year_line}")
        if label:
            body_lines.append(f"Episode: {label}")
        if user_name:
            body_lines.append(f"User: {user_name}")
        if detail:
            body_lines.append(detail)

        body = "\n".join(body_lines)

        queue_event(
            db,
            event,
            msg_title,
            body,
            poster_url=poster_url_for(title),
            fields=fields or (),
            title_id=title.id,
        )
    except Exception:
        logger.exception("Could not queue %s notification", event)


def notify_requesters(
    db: Session,
    event: str,
    title: "Title",
    users: Iterable["User | None"],
    *,
    label: str | None = None,
    detail: str | None = None,
) -> None:
    """Queue one personal notification per requester with an ntfy topic.

    *event* is ``"available"`` or ``"failed"``.  Message title::

        "Ready to watch: <Title name> (<year>)"
        "Couldn't get: <Title name> (<year>)"

    Message body is one plain-text line per present field:

        Title: <name> (<year>)
        Episode: <label>
        <detail>

    Users without a topic are skipped, duplicates are collapsed, and
    errors are caught and logged; ``notify_requesters`` never raises.
    """
    try:
        if title is None:
            return

        prefix = REQUESTER_EVENT_TITLES.get(event)
        if prefix is None:
            raise ValueError(f"Unknown personal event: {event}")

        name = title.name
        year_str = f" ({title.year})" if title.year is not None else ""
        msg_title = f"{prefix}: {name}{year_str}"

        body_lines: list[str] = [f"Title: {name}{year_str}"]
        if label:
            body_lines.append(f"Episode: {label}")
        if detail:
            body_lines.append(detail)
        body = "\n".join(body_lines)

        seen: set[int] = set()
        for user in users:
            if user is None or not user.ntfy_topic:
                continue
            if user.id in seen:
                continue
            seen.add(user.id)
            queue_personal(db, user.id, msg_title, body)
    except Exception:
        logger.exception("Could not queue personal %s notifications", event)


def _open_request_users(db: Session, title: "Title") -> list["User"]:
    """Return the users whose request on *title* is still open."""
    rows = db.scalars(
        select(MediaRequest).where(
            MediaRequest.title_id == title.id,
            MediaRequest.status == RequestStatus.requested,
        )
    ).all()
    return [row.user for row in rows if row.user is not None]


def notify_open_requesters(
    db: Session,
    title: "Title",
    *,
    label: str | None = None,
    detail: str | None = None,
) -> None:
    """Queue "failed" personal notifications for every still-open request.

    Used by the failure paths (download and import), so the request lookup
    and the queueing both happen inside the never-raise guard: a database
    error here must not undo the caller's blocklist entry, title reset,
    history record or retry.
    """
    try:
        if title is None:
            return
        notify_requesters(
            db, "failed", title, _open_request_users(db, title),
            label=label,
            detail=detail,
        )
    except Exception:
        logger.exception("Could not queue failed notifications")
