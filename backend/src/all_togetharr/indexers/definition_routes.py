"""Admin API for browsing and managing indexer definitions."""

import time
from collections.abc import Callable
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from pydantic import BaseModel, ConfigDict

from all_togetharr.indexers.cardigann import DefinitionError
from all_togetharr.indexers.categories import category_by_name
from all_togetharr.indexers.custom_definitions import (
    _FILE_NAME_RE,
    MAX_CUSTOM_BYTES,
    CustomDefinitionError,
    add_custom,
    custom_dir,
    delete_custom,
    list_custom,
)
from all_togetharr.indexers.definitions import DefinitionStore, RefreshResult
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.health import clear_cache

router = APIRouter(
    prefix="/api/v1/indexer-definitions",
    tags=["indexer-definitions"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)

CATALOGUE_TTL_SECONDS = 3600

_catalogue_cache: dict = {"monotonic": None, "items": None}


def invalidate_catalogue_cache() -> None:
    _catalogue_cache["monotonic"] = None
    _catalogue_cache["items"] = None


def get_definition_store(request: Request) -> DefinitionStore:
    return request.app.state.definition_store


def _fetch_capped(url: str, transport: httpx.BaseTransport | None = None) -> httpx.Response:
    """GET url, reading at most MAX_CUSTOM_BYTES + 1 bytes into memory."""
    read = bytearray()
    remaining = MAX_CUSTOM_BYTES + 1
    with httpx.Client(timeout=10.0, follow_redirects=True, transport=transport) as client:
        with client.stream("GET", url) as r:
            for chunk in r.iter_bytes():
                read.extend(chunk[:remaining])
                remaining -= min(len(chunk), remaining)
                if remaining <= 0:
                    break
            return httpx.Response(
                status_code=r.status_code,
                content=bytes(read),
                headers={"content-type": r.headers.get("content-type", "text/plain")},
            )


def get_definition_fetcher(request: Request) -> Callable[[str], httpx.Response]:
    return lambda url: _fetch_capped(url)


def _text(value: object) -> str:
    """Normalise a raw catalogue field to a string ("" when missing)."""
    return str(value) if value is not None else ""


def _families(cats: list[str]) -> list[str]:
    """First path segment of each category, keeping only Movies and TV."""
    found: set[str] = set()
    for cat in cats:
        if not isinstance(cat, str):
            continue
        segment = cat.split("/", 1)[0].strip()
        if segment in ("Movies", "TV"):
            found.add(segment)
    return [family for family in ("Movies", "TV") if family in found]


def _catalogue_item(entry: dict) -> dict:
    caps = entry.get("caps")
    mappings = caps.get("categorymappings") if isinstance(caps, dict) else None
    cats: list[str] = []
    if isinstance(mappings, list):
        for mapping in mappings:
            if isinstance(mapping, dict):
                cat = mapping.get("cat")
                if isinstance(cat, str):
                    cats.append(cat)
    login = entry.get("login")
    return {
        "file": entry.get("file"),
        "id": _text(entry.get("id")),
        "name": _text(entry.get("name")),
        "description": _text(entry.get("description")),
        "type": entry.get("type"),
        "language": entry.get("language"),
        "protocol": entry.get("protocol"),
        "custom": False,
        "families": _families(cats),
        "needs_login": login is not None,
        "captcha": isinstance(login, dict) and "captcha" in login,
    }


def _custom_item(entry: dict, store) -> dict:
    families: list[str] = []
    needs_login = False
    captcha = False
    try:
        definition = store.load(entry["file"])
        caps = getattr(definition, "caps", None)
        mappings = getattr(caps, "category_mappings", None) if caps is not None else None
        cats = []
        if isinstance(mappings, list):
            for mapping in mappings:
                cat = getattr(mapping, "cat", None)
                if isinstance(cat, str):
                    cats.append(cat)
        families = _families(cats)
        login = getattr(definition, "login", None)
        needs_login = login is not None
        captcha = needs_login and getattr(login, "captcha", None) is not None
    except Exception:
        pass
    return {
        "file": entry.get("file"),
        "id": _text(entry.get("id")),
        "name": _text(entry.get("name")),
        "description": _text(entry.get("description")),
        "type": entry.get("type"),
        "language": entry.get("language"),
        "protocol": entry.get("protocol") or "torrent",
        "custom": True,
        "families": families,
        "needs_login": needs_login,
        "captcha": captcha,
    }


def _merged_items(store: DefinitionStore, config_dir) -> list[dict]:
    catalogue_entries = [e for e in store.catalogue() if isinstance(e, dict)]
    custom_entries = [
        e for e in list_custom(config_dir) if isinstance(e, dict) and not e.get("error")
    ]
    custom_ids = {_text(e.get("id")) for e in custom_entries}
    items = [
        _catalogue_item(entry)
        for entry in catalogue_entries
        if _text(entry.get("id")) not in custom_ids
    ]
    items.extend(_custom_item(entry, store) for entry in custom_entries)
    items.sort(key=lambda item: (item.get("name") or "").lower())
    return items


def _get_merged_items(store: DefinitionStore, config_dir) -> list[dict]:
    now = time.monotonic()
    cached_at = _catalogue_cache["monotonic"]
    if cached_at is not None and now - cached_at < CATALOGUE_TTL_SECONDS:
        return _catalogue_cache["items"]
    items = _merged_items(store, config_dir)
    _catalogue_cache["monotonic"] = now
    _catalogue_cache["items"] = items
    return items


def _matches(item: dict, q: str | None, type: str | None, language: str | None,
             protocol: str | None) -> bool:
    if q is not None:
        needle = q.lower()
        if not any(
            needle in str(item.get(key) or "").lower()
            for key in ("id", "name", "description")
        ):
            return False
    if type is not None and item.get("type") != type:
        return False
    if language is not None and item.get("language") != language:
        return False
    if protocol is not None and item.get("protocol") != protocol:
        return False
    return True


@router.get("")
def list_definitions(
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
    request: Request,
    q: str | None = None,
    type: str | None = None,
    language: str | None = None,
    protocol: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
):
    config_dir = request.app.state.settings.config_dir
    items = _get_merged_items(store, config_dir)
    filtered = [
        item for item in items if _matches(item, q, type, language, protocol)
    ]
    total = len(filtered)
    start = (page - 1) * page_size
    last_success_at = store.last_success_at()
    return {
        "items": filtered[start:start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "updated_at": last_success_at.isoformat() if last_success_at is not None else None,
    }


@router.get("/custom")
def list_custom_definitions(
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
    request: Request,
):
    config_dir = request.app.state.settings.config_dir
    catalogue_ids = {
        _text(entry.get("id"))
        for entry in store.catalogue()
        if isinstance(entry, dict)
    }
    items: list[dict] = []
    for entry in list_custom(config_dir):
        if entry.get("error"):
            items.append(
                {
                    "file": entry["file"],
                    "id": None,
                    "name": None,
                    "error": entry["error"],
                    "shadows": False,
                }
            )
        else:
            items.append(
                {
                    "file": entry["file"],
                    "id": entry["id"],
                    "name": entry["name"],
                    "error": None,
                    "shadows": _text(entry.get("id")) in catalogue_ids,
                }
            )
    items.sort(key=lambda item: item["file"])
    return {"items": items}


@router.get("/custom/{file}")
def get_custom_definition(file: str, request: Request):
    if not _FILE_NAME_RE.fullmatch(file):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="invalid file name",
        )
    config_dir = request.app.state.settings.config_dir
    path = custom_dir(config_dir) / f"{file}.yml"
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="custom definition not found",
        )
    return {"file": file, "yaml": path.read_text(encoding="utf-8")}


@router.get("/{file}")
def get_definition(
    file: str,
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
):
    try:
        definition = store.load(file)
    except LookupError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="definition not found",
        ) from None
    except DefinitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    custom = (store.custom_dir / f"{definition.id}.yml").is_file() or (
        store.custom_dir / f"{file}.yml"
    ).is_file()
    settings = [
        {
            "name": field.name,
            "type": field.type,
            "label": field.label,
            "default": field.default,
            "options": field.options,
        }
        for field in (definition.settings or [])
    ]
    caps = definition.caps
    categories = [
        {
            "id": str(mapping.id),
            "cat": mapping.cat,
            "desc": mapping.desc,
            "newznab": category_by_name(mapping.cat) if mapping.cat else None,
        }
        for mapping in (caps.category_mappings or [])
    ]
    modes = sorted((caps.modes or {}).keys())
    return {
        "file": file,
        "id": definition.id,
        "name": definition.name,
        "description": definition.description,
        "type": definition.type,
        "language": definition.language,
        "links": definition.links,
        "custom": custom,
        "settings": settings,
        "caps": {"categories": categories, "modes": modes},
    }


@router.post("/refresh")
def refresh_definitions(
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
):
    result: RefreshResult = store.refresh()
    invalidate_catalogue_cache()
    clear_cache()
    return {
        "ok": result.ok,
        "skipped": result.skipped,
        "updated": result.updated,
        "unchanged": result.unchanged,
        "refused": result.refused,
        "error": result.error,
    }


class CustomDefinitionBody(BaseModel):
    model_config = ConfigDict(strict=True)

    yaml: str | None = None
    url: str | None = None


@router.post("/custom", status_code=status.HTTP_201_CREATED)
def add_custom_definition(
    body: CustomDefinitionBody,
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
    request: Request,
    fetcher: Annotated[
        Callable[[str], httpx.Response], Depends(get_definition_fetcher)
    ],
):
    if (body.yaml is None) == (body.url is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="give either yaml or url",
        )
    yaml_text = body.yaml
    if body.url is not None:
        url = body.url.strip()
        if not url.startswith(("http://", "https://")):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="url: must start with http:// or https://",
            )
        try:
            response = fetcher(url)
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"url: couldn't fetch ({type(exc).__name__})",
            ) from None
        if response.status_code != 200:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"url: HTTP {response.status_code}",
            )
        if len(response.text.encode("utf-8")) > MAX_CUSTOM_BYTES:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="url: definition is too large",
            )
        yaml_text = response.text
    config_dir = request.app.state.settings.config_dir
    try:
        definition = add_custom(config_dir, yaml_text)
    except CustomDefinitionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    invalidate_catalogue_cache()
    clear_cache()
    return {
        "file": definition.id,
        "id": definition.id,
        "name": definition.name,
        "custom": True,
    }


@router.delete("/custom/{file}", status_code=status.HTTP_204_NO_CONTENT)
def delete_custom_definition(
    file: str,
    store: Annotated[DefinitionStore, Depends(get_definition_store)],
    request: Request,
):
    config_dir = request.app.state.settings.config_dir
    try:
        deleted = delete_custom(config_dir, file)
    except LookupError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="invalid file name",
        ) from None
    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="definition not found",
        )
    invalidate_catalogue_cache()
    clear_cache()
    return None
