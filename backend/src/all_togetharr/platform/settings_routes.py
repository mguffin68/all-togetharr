"""Settings API routes (admin-only)."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from all_togetharr.metadata.fanart import FanartClient, FanartError
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError
from all_togetharr.metadata.ttl_cache import DISCOVER_CACHE
from all_togetharr.platform.auth.deps import require_role
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.db import get_session
from all_togetharr.platform.health import clear_cache
from all_togetharr.platform.settings_store import (
    DEFINITIONS,
    SettingsStore,
)


def get_store(
    request: Request,
    db: Annotated[Session, Depends(get_session)],
) -> SettingsStore:
    return SettingsStore(db, request.app.state.secret_box)


def known_key(key: str) -> str:
    if key not in DEFINITIONS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Setting not found",
        )
    if DEFINITIONS[key].internal:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Setting not found",
        )
    return key


class SettingResponse(BaseModel):
    key: str
    value: str | int | bool | list[str] | None
    secret: bool
    is_set: bool


class SettingUpdate(BaseModel):
    model_config = {"strict": True}

    value: str | int | bool | list[str]


class TmdbTestRequest(BaseModel):
    model_config = {"strict": True}

    api_key: str | None = None


class FanartTestRequest(BaseModel):
    model_config = {"strict": True}

    api_key: str | None = None
    client_key: str | None = None


MAX_DISCOVER_LANGUAGES = 5

_REGION_PATTERN = re.compile(r"[A-Z]{2}")
_LANGUAGE_PATTERN = re.compile(r"[a-z]{2}")
_LANGUAGE_TAG_PATTERN = re.compile(r"[a-z]{2}(?:-[A-Z]{2})?")


def _validate_setting_value(key: str, value: object) -> None:
    """Reject malformed TMDB setting values with a readable 422.

    The detail never repeats the submitted value.
    """
    if key == "tmdb.language":
        if (
            not isinstance(value, str)
            or _LANGUAGE_TAG_PATTERN.fullmatch(value) is None
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "tmdb.language must be a two-letter lower-case language "
                    "code, optionally followed by a hyphen and a two-letter "
                    "upper-case country code"
                ),
            )
    elif key == "tmdb.discover_region":
        if not isinstance(value, str) or _REGION_PATTERN.fullmatch(value) is None:
            raise HTTPException(
                status_code=422,
                detail="tmdb.discover_region must be a two-letter upper-case region code",
            )
    elif key == "tmdb.discover_languages":
        if not isinstance(value, list) or any(
            not isinstance(code, str) or _LANGUAGE_PATTERN.fullmatch(code) is None
            for code in value
        ):
            raise HTTPException(
                status_code=422,
                detail=(
                    "tmdb.discover_languages must be a list of "
                    "two-letter lower-case language codes"
                ),
            )
        if len(set(value)) != len(value):
            raise HTTPException(
                status_code=422,
                detail="tmdb.discover_languages must not repeat a language",
            )
        if len(value) > MAX_DISCOVER_LANGUAGES:
            raise HTTPException(
                status_code=422,
                detail=(
                    "tmdb.discover_languages accepts at most "
                    f"{MAX_DISCOVER_LANGUAGES} languages"
                ),
            )


def _build_response(store: SettingsStore, key: str) -> SettingResponse:
    definition = DEFINITIONS[key]
    is_set = store.is_set(key)

    if definition.secret:
        value = None
    else:
        value = store.get(key)

    return SettingResponse(
        key=key,
        value=value,
        secret=definition.secret,
        is_set=is_set,
    )


def _clear_caches(key: str) -> None:
    """Drop caches whose contents depend on the setting that just changed."""
    clear_cache()
    if key == "tmdb.language":
        DISCOVER_CACHE.clear()


router = APIRouter(
    prefix="/api/v1/settings",
    tags=["settings"],
    dependencies=[Depends(require_role(Role.ADMIN))],
)


@router.get("", response_model=list[SettingResponse])
def list_settings(
    store: Annotated[SettingsStore, Depends(get_store)],
):
    return [
        _build_response(store, key)
        for key in DEFINITIONS
        if not DEFINITIONS[key].internal
    ]


@router.get("/{key}", response_model=SettingResponse)
def get_setting(
    key: Annotated[str, Depends(known_key)],
    store: Annotated[SettingsStore, Depends(get_store)],
):
    return _build_response(store, key)


@router.put("/{key}", response_model=SettingResponse)
def update_setting(
    key: Annotated[str, Depends(known_key)],
    update: SettingUpdate,
    store: Annotated[SettingsStore, Depends(get_store)],
    db: Annotated[Session, Depends(get_session)],
):
    if key == "indexers.rss_interval_minutes":
        v = update.value
        if isinstance(v, int):
            if v < 10 or v > 1440:
                raise HTTPException(
                    status_code=422,
                    detail="indexers.rss_interval_minutes must be between 10 and 1440",
                )

    _validate_setting_value(key, update.value)

    try:
        store.set(key, update.value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    db.commit()
    _clear_caches(key)
    return _build_response(store, key)


@router.delete("/{key}", status_code=status.HTTP_204_NO_CONTENT)
def delete_setting(
    key: Annotated[str, Depends(known_key)],
    store: Annotated[SettingsStore, Depends(get_store)],
    db: Annotated[Session, Depends(get_session)],
):
    store.delete(key)
    db.commit()
    _clear_caches(key)


@router.post("/tmdb/test")
def test_tmdb(
    request: Request,
    store: Annotated[SettingsStore, Depends(get_store)],
    body: TmdbTestRequest | None = None,
):
    api_key = body.api_key if body is not None else None
    if api_key and api_key.strip():
        key = api_key
    else:
        key = store.get("tmdb.api_key")
        if not key:
            return {"ok": False, "error": "not_configured"}

    language = store.get("tmdb.language") or "en-US"
    client = TmdbClient(
        key,
        language,
        base_url=request.app.state.settings.tmdb_base_url,
    )
    try:
        client.check()
        return {"ok": True}
    except TmdbError as exc:
        return {"ok": False, "error": exc.kind.value}
    finally:
        client.close()


@router.post("/fanart/test")
def test_fanart(
    store: Annotated[SettingsStore, Depends(get_store)],
    body: FanartTestRequest | None = None,
):
    api_key = body.api_key if body is not None else None
    if api_key and api_key.strip():
        key = api_key
    else:
        key = store.get("fanart.api_key")
        if not key:
            return {
                "ok": False,
                "error_kind": "not_configured",
                "detail": "fanart.tv API key is not configured",
            }

    client_key = body.client_key if body is not None else None
    if not (client_key and client_key.strip()):
        client_key = store.get("fanart.client_key")

    client = FanartClient(key, client_key)
    try:
        client.movie_artwork(603)
        return {"ok": True}
    except FanartError as exc:
        return {
            "ok": False,
            "error_kind": exc.kind.value,
            "detail": exc.detail,
        }
    finally:
        client.close()
