"""Image proxy: validate allowed image sources, fetch and cache them on disk.

Only TMDB and fanart.tv image hosts are allowed — this must never become an
open proxy. One exact YouTube trailer thumbnail URL shape
(``https://i.ytimg.com/vi/<11 characters>/mqdefault.jpg``) is accepted as well;
it is fetched with a shorter timeout and never written to the image cache, so
the browser keeps it instead.

TMDB and fanart responses are cached under ``<config_dir>/image-cache/`` keyed
by the sha256 of the final (size-rewritten) URL, with a small JSON sidecar
holding the content type. Files are written atomically (tmp + os.replace) so
concurrent requests for the same image cannot corrupt the cache.
"""

import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlencode, urlparse, urlunparse

import httpx

logger = logging.getLogger(__name__)

MAX_BYTES = 10 * 1024 * 1024
TIMEOUT = 10.0
_YOUTUBE_TIMEOUT = 3.0
CACHE_CONTROL = "public, max-age=31536000, immutable"

# fanart image URLs (100a) use fanart.tv; assets.fanart.tv is accepted too.
_ALLOWED_HOSTS = {"image.tmdb.org", "fanart.tv", "assets.fanart.tv"}

_YOUTUBE_THUMB_RE = re.compile(
    r"https://i\.ytimg\.com/vi/[A-Za-z0-9_-]{11}/mqdefault\.jpg"
)

_CONTENT_TYPE_EXT = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}

_TMDB_PATH_RE = re.compile(r"^/t/p/[^/]+/.+$")


class ImageProxyError(Exception):
    """A proxy failure that maps to an HTTP response."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def proxy_image_url(url: str | None, size: str) -> str | None:
    """Build the proxy URL for an image URL (``size`` is preview or full)."""
    if not url:
        return None
    return f"/api/v1/images?{urlencode({'src': url, 'size': size})}"


def validate_src(url: str) -> str:
    """Validate an image source URL.

    Returns the URL unchanged. Raises :class:`ImageProxyError` (400) for
    anything that is not an allowed https image URL.
    """
    if _YOUTUBE_THUMB_RE.fullmatch(url):
        return url
    try:
        parsed = urlparse(url)
    except ValueError:
        raise ImageProxyError(400, "Image source not allowed.") from None
    if parsed.scheme != "https":
        raise ImageProxyError(400, "Image source not allowed.")
    if parsed.username or parsed.password:
        raise ImageProxyError(400, "Image source not allowed.")
    try:
        port = parsed.port
    except ValueError:
        raise ImageProxyError(400, "Image source not allowed.") from None
    if port is not None:
        raise ImageProxyError(400, "Image source not allowed.")
    host = parsed.hostname
    if host is None or host.lower() not in _ALLOWED_HOSTS:
        raise ImageProxyError(400, "Image source not allowed.")
    path = unquote(parsed.path)
    if ".." in path:
        raise ImageProxyError(400, "Image source not allowed.")
    if host.lower() == "image.tmdb.org" and not _TMDB_PATH_RE.match(path):
        raise ImageProxyError(400, "Image source not allowed.")
    return url


def final_url(src: str, size: str) -> str:
    """Rewrite the size segment for TMDB; fanart URLs pass through unchanged.

    preview -> w342, full -> w1280.
    """
    parsed = urlparse(src)
    if parsed.hostname == "image.tmdb.org":
        match = re.match(r"^(/t/p/)([^/]+)(/.*)$", parsed.path)
        new_size = "w342" if size == "preview" else "w1280"
        new_path = f"{match.group(1)}{new_size}{match.group(3)}"
        return urlunparse(parsed._replace(path=new_path))
    return src


def _cache_dir(config_dir: Path) -> Path:
    return Path(config_dir) / "image-cache"


def _hash_for(final_url: str) -> str:
    return hashlib.sha256(final_url.encode("utf-8")).hexdigest()


def _sidecar_path(config_dir: Path, hash_: str) -> Path:
    return _cache_dir(config_dir) / f"{hash_}.json"


def _image_path(config_dir: Path, hash_: str, ext: str) -> Path:
    return _cache_dir(config_dir) / f"{hash_}.{ext}"


def read_cache(config_dir: Path, hash_: str) -> tuple[bytes, str] | None:
    """Return (content, content_type) from the cache, or None on a miss."""
    try:
        data = json.loads(_sidecar_path(config_dir, hash_).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    content_type = data.get("content_type")
    if not isinstance(content_type, str):
        return None
    ext = _CONTENT_TYPE_EXT.get(content_type)
    if ext is None:
        return None
    try:
        content = _image_path(config_dir, hash_, ext).read_bytes()
    except OSError:
        return None
    return content, content_type


def _write_cache(config_dir: Path, hash_: str, content: bytes, content_type: str) -> None:
    ext = _CONTENT_TYPE_EXT.get(content_type)
    if ext is None:
        return
    cache_dir = _cache_dir(config_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    image_path = _image_path(config_dir, hash_, ext)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=cache_dir)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
        os.replace(tmp_name, image_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    sidecar_path = _sidecar_path(config_dir, hash_)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=cache_dir)
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(json.dumps({"content_type": content_type}))
        os.replace(tmp_name, sidecar_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def fetch_image(
    final_url: str, *, transport: httpx.BaseTransport | None = None
) -> tuple[bytes, str]:
    """Fetch an image from the network.

    Returns ``(content, content_type)``. Raises :class:`ImageProxyError` (502)
    for redirects, non-200 statuses, unsupported content types, oversized
    bodies and transport errors.
    """
    timeout = (
        _YOUTUBE_TIMEOUT
        if _YOUTUBE_THUMB_RE.fullmatch(final_url)
        else TIMEOUT
    )
    try:
        with httpx.Client(
            timeout=timeout, follow_redirects=False, transport=transport
        ) as client:
            with client.stream("GET", final_url) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    raise ImageProxyError(502, "Image source redirected.")
                if response.status_code != 200:
                    raise ImageProxyError(502, "Image fetch failed.")
                content_type = (
                    response.headers.get("content-type", "").split(";")[0].strip().lower()
                )
                if content_type not in _CONTENT_TYPE_EXT:
                    raise ImageProxyError(502, "Image source returned an unsupported content type.")
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_bytes(65536):
                    total += len(chunk)
                    if total > MAX_BYTES:
                        raise ImageProxyError(502, "Image is too large.")
                    chunks.append(chunk)
                return b"".join(chunks), content_type
    except httpx.HTTPError as exc:
        raise ImageProxyError(502, "Image fetch failed.") from exc


def get_image(
    src: str,
    size: str,
    config_dir: Path,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[bytes, str, str]:
    """Validate, fetch (or read from cache) an image.

    Returns ``(content, content_type, etag)`` where etag is the sha256 of the
    final URL. Raises :class:`ImageProxyError` (400/502) on failure.
    """
    url = validate_src(src)
    final = final_url(url, size)
    hash_ = _hash_for(final)
    cacheable = _YOUTUBE_THUMB_RE.fullmatch(final) is None

    if cacheable:
        cached = read_cache(config_dir, hash_)
        if cached is not None:
            return cached[0], cached[1], hash_

    content, content_type = fetch_image(final, transport=transport)
    if cacheable:
        try:
            _write_cache(config_dir, hash_, content, content_type)
        except OSError:
            logger.warning("Could not write image cache for %s", hash_)
    return content, content_type, hash_
