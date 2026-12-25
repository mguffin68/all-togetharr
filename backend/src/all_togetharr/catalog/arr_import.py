"""Read Radarr/Sonarr root folders and plan the local import of them."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import RootFolder

ArrKind = Literal["radarr", "sonarr"]
Status = Literal["add", "exists", "missing_here", "not_writable"]

ROOT_FOLDER_PATH = "/api/v3/rootfolder"


class ArrImportError(Exception):
    """A remote arr could not be read. Never carries the api key or the URL."""

    def __init__(self, app: ArrKind, kind: Literal["unauthorized", "unreachable", "bad_response"]):
        super().__init__(f"{app}: {kind}")
        self.app = app
        self.kind = kind


@dataclass(frozen=True)
class RootFolderRow:
    """One root folder path, where it came from, and what to do about it."""

    path: str
    sources: tuple[ArrKind, ...]
    status: Status


Fetcher = Callable[[str, str], httpx.Response]


def default_fetcher(base_url: str, api_key: str) -> httpx.Response:
    """GET the rootfolder list. The key goes in a header only, never in the URL."""
    url = base_url.strip().rstrip("/") + ROOT_FOLDER_PATH
    return httpx.get(
        url,
        headers={"X-Api-Key": api_key},
        timeout=10.0,
        follow_redirects=False,
    )


def fetch_root_folders(
    app: ArrKind,
    base_url: str,
    api_key: str,
    *,
    fetcher: Fetcher = default_fetcher,
) -> list[str]:
    """Return the root folder paths an arr reports, in reply order."""
    try:
        response = fetcher(base_url, api_key)
    except (httpx.HTTPError, httpx.InvalidURL, UnicodeError):
        raise ArrImportError(app, "unreachable") from None

    if response.status_code in (401, 403):
        raise ArrImportError(app, "unauthorized")
    if response.status_code != 200:
        raise ArrImportError(app, "bad_response")

    try:
        body = response.json()
    except (ValueError, UnicodeError):
        raise ArrImportError(app, "bad_response") from None

    if not isinstance(body, list):
        raise ArrImportError(app, "bad_response")

    paths: list[str] = []
    for item in body:
        if not isinstance(item, dict):
            raise ArrImportError(app, "bad_response")
        path = item.get("path")
        if not isinstance(path, str) or not path:
            raise ArrImportError(app, "bad_response")
        paths.append(path)
    return paths


def plan_root_folders(
    session: Session,
    found: dict[ArrKind, list[str]],
    *,
    isdir=os.path.isdir,
    access=os.access,
) -> list[RootFolderRow]:
    """Merge the paths found on the arrs into one row per normalised path."""
    stored = {row.path for row in session.execute(select(RootFolder)).scalars()}

    merged: dict[str, set[ArrKind]] = {}
    for app in sorted(found):
        for path in found[app]:
            merged.setdefault(os.path.normpath(path), set()).add(app)

    rows: list[RootFolderRow] = []
    for path in sorted(merged):
        sources = tuple(sorted(merged[path]))
        rows.append(
            RootFolderRow(
                path=path,
                sources=sources,
                status=_status_for(session, path, stored, isdir=isdir, access=access),
            )
        )
    return rows


def _status_for(
    session: Session,
    path: str,
    stored: set[str],
    *,
    isdir: Callable[[str], bool],
    access: Callable[[str, int], bool],
) -> Status:
    if path in stored:
        return "exists"
    if not os.path.isabs(path) or not isdir(path):
        return "missing_here"
    if not access(path, os.W_OK):
        return "not_writable"
    return "add"


def apply_root_folders(session: Session, rows: list[RootFolderRow]) -> list[RootFolderRow]:
    """Add every `add` row. Skips rows that raced away or turned invalid. No commit."""
    added: list[RootFolderRow] = []
    for row in rows:
        if row.status != "add":
            continue
        p = os.path.normpath(row.path)
        if not (os.path.isabs(p) and os.path.isdir(p) and os.access(p, os.W_OK)):
            continue
        try:
            with session.begin_nested():
                session.add(RootFolder(path=p))
        except IntegrityError:
            continue
        added.append(row)
    return added
