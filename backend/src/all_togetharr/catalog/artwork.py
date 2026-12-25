"""Per-title artwork aggregation (fanart.tv + TMDB) with a 7-day on-disk cache.

The combined result is cached per title as JSON under
``<config_dir>/artwork/<title_id>.json`` and reused for 7 days. ``refresh=True``
bypasses the cache. Any fanart error or timeout falls back to TMDB only; any
TMDB error falls back to whatever fanart returned; if both fail the result is
empty (or the stale cache, when one exists). Keys never appear in log text.
"""

import json
import logging
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.metadata.artwork_types import ArtworkImage
from all_togetharr.metadata.fanart import FanartClient, FanartError
from all_togetharr.metadata.tmdb import TmdbClient, TmdbError, client_from_settings
from all_togetharr.platform.image_proxy import proxy_image_url
from all_togetharr.platform.settings import Settings
from all_togetharr.platform.settings_store import SettingsStore

logger = logging.getLogger(__name__)

CACHE_TTL = timedelta(days=7)


def tmdb_image_url(path: str | None, size: str) -> str | None:
    """Build a TMDB image URL for a poster/backdrop path.

    This is the single place where TMDB image URLs are built, so the image
    proxy (Task 100c) can change it in one spot.
    """
    if not path:
        return None
    return f"https://image.tmdb.org/t/p/{size}{path}"


def effective_poster_url(title: Title) -> str | None:
    """Effective poster URL: the override wins, else the TMDB poster path.

    Returns a proxy URL (``/api/v1/images?src=<original>&size=preview``) so the
    browser never loads fanart.tv / TMDB images directly.
    """
    if title.poster_override_url:
        original = title.poster_override_url
    else:
        original = tmdb_image_url(title.poster_path, "w342")
    return proxy_image_url(original, "preview")


def effective_backdrop_url(title: Title) -> str | None:
    """Effective backdrop URL: the override wins, else the TMDB backdrop path.

    Returns a proxy URL (``/api/v1/images?src=<original>&size=full``).
    """
    if title.backdrop_override_url:
        original = title.backdrop_override_url
    else:
        original = tmdb_image_url(title.backdrop_path, "w1280")
    return proxy_image_url(original, "full")


def _cache_path(config_dir: Path, title_id: int) -> Path:
    return Path(config_dir) / "artwork" / f"{title_id}.json"


def _read_cache(config_dir: Path, title_id: int) -> dict | None:
    try:
        data = json.loads(_cache_path(config_dir, title_id).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    fetched_at = data.get("fetched_at")
    posters = data.get("posters")
    backgrounds = data.get("backgrounds")
    if not isinstance(fetched_at, str):
        return None
    if not isinstance(posters, list) or not isinstance(backgrounds, list):
        return None
    return {"fetched_at": fetched_at, "posters": posters, "backgrounds": backgrounds}


def _is_fresh(cache: dict, now: datetime | None = None) -> bool:
    try:
        fetched = datetime.fromisoformat(cache["fetched_at"])
    except ValueError:
        return False
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=UTC)
    now = now or datetime.now(UTC)
    return now - fetched < CACHE_TTL


def _write_cache(config_dir: Path, title_id: int, payload: dict) -> None:
    path = _cache_path(config_dir, title_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps(payload))
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _serialize(images: list[ArtworkImage]) -> list[dict]:
    return [
        {
            "source": img.source,
            "url": img.url,
            "thumb_url": img.thumb_url,
            "proxy_thumb_url": proxy_image_url(img.thumb_url, "preview"),
            "proxy_url": proxy_image_url(img.url, "full"),
            "lang": img.lang,
            "likes": img.likes,
            "width": img.width,
            "height": img.height,
        }
        for img in images
    ]


def _combine(
    fanart_images: list[ArtworkImage], tmdb_images: list[ArtworkImage]
) -> list[ArtworkImage]:
    """Fanart first, then TMDB, deduped by url."""
    seen: set[str] = set()
    out: list[ArtworkImage] = []
    for img in [*fanart_images, *tmdb_images]:
        if img.url in seen:
            continue
        seen.add(img.url)
        out.append(img)
    return out


def get_artwork(
    db: Session,
    title: Title,
    settings: Settings,
    *,
    store: SettingsStore | None = None,
    tmdb: TmdbClient | None = None,
    fanart: FanartClient | None = None,
    refresh: bool = False,
) -> dict:
    """Combined fanart.tv + TMDB artwork for a title.

    Returns ``{"posters": [...], "backgrounds": [...]}`` where each item is
    ``{source, url, thumb_url, lang, likes, width, height}``. Never raises:
    source failures degrade to whatever the other source returned, and both
    failing yields empty lists (or the stale cache, when one exists).
    """
    if store is None:
        from all_togetharr.platform.secrets import SecretBox, load_or_create_key

        store = SettingsStore(db, SecretBox(load_or_create_key(settings.config_dir)))

    cache = None if refresh else _read_cache(settings.config_dir, title.id)
    if cache is not None and _is_fresh(cache):
        return {"posters": cache["posters"], "backgrounds": cache["backgrounds"]}

    fanart_posters: list[ArtworkImage] = []
    fanart_backgrounds: list[ArtworkImage] = []
    owns_fanart = False
    if fanart is None:
        enabled = store.get("fanart.enabled")
        api_key = store.get("fanart.api_key")
        if enabled and api_key:
            client_key = store.get("fanart.client_key")
            fanart = FanartClient(api_key, client_key)
            owns_fanart = True
    if fanart is not None:
        try:
            if title.type is TitleType.MOVIE:
                art = fanart.movie_artwork(title.tmdb_id, title.imdb_id)
            elif title.tvdb_id is None:
                art = None
            else:
                art = fanart.tv_artwork(title.tvdb_id)
            if art is not None:
                fanart_posters = art.posters
                fanart_backgrounds = art.backgrounds
        except FanartError as exc:
            logger.warning(
                "fanart.tv artwork fetch failed for title %d: %s",
                title.id, exc.kind.value,
            )
        finally:
            if owns_fanart:
                fanart.close()

    tmdb_posters: list[ArtworkImage] = []
    tmdb_backgrounds: list[ArtworkImage] = []
    owns_tmdb = False
    if tmdb is None:
        try:
            tmdb = client_from_settings(store, base_url=settings.tmdb_base_url)
            owns_tmdb = True
        except TmdbError as exc:
            logger.warning(
                "TMDB artwork fetch skipped for title %d: %s",
                title.id, exc.kind.value,
            )
            tmdb = None
    if tmdb is not None:
        try:
            images = tmdb.images(title.tmdb_id, title.type)
            tmdb_posters = images.posters
            tmdb_backgrounds = images.backdrops
        except TmdbError as exc:
            logger.warning(
                "TMDB artwork fetch failed for title %d: %s",
                title.id, exc.kind.value,
            )
        finally:
            if owns_tmdb:
                tmdb.close()

    posters = _combine(fanart_posters, tmdb_posters)
    backgrounds = _combine(fanart_backgrounds, tmdb_backgrounds)

    if not posters and not backgrounds:
        if cache is not None:
            return {"posters": cache["posters"], "backgrounds": cache["backgrounds"]}
        return {"posters": [], "backgrounds": []}

    payload = {
        "fetched_at": datetime.now(UTC).isoformat(),
        "posters": _serialize(posters),
        "backgrounds": _serialize(backgrounds),
    }
    try:
        _write_cache(settings.config_dir, title.id, payload)
    except OSError:
        logger.warning("Could not write artwork cache for title %d", title.id)
    return {"posters": payload["posters"], "backgrounds": payload["backgrounds"]}
