"""fanart.tv artwork client with typed errors.

Docs-like notes (fanart.tv API, https://webservice.fanart.tv/v3):
- Movies: GET /movies/{tmdb_id} (an IMDb id such as tt0133093 is also accepted)
  returns keys movieposter, moviebackground, hdmovielogo, moviethumb and
  moviebanner, each a list of {id, url, lang, likes}.
- TV: GET /tv/{tvdb_id} returns keys tvposter, showbackground, hdtvlogo,
  seasonposter (with a "season" field) and tvthumb, each a list of the same
  shape.
- Auth: query params api_key (project key, required) and client_key (personal
  key, optional).
- A 404 means the id has no artwork — it is not an error and maps to an empty
  result. 401/403 -> unauthorized, 429 -> rate_limited, 5xx/transport ->
  unreachable, HTML/garbage -> bad_response.
- Image URLs look like https://fanart.tv/fanart/movies/603/movieposter/1/....
  The fanart.tv docs describe a "preview" variant of an image, but the docs
  page is behind a bot challenge so the exact preview URL convention could not
  be verified. Until it is, thumb_url is set to the same URL as url.
"""

import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from urllib.parse import urlparse, urlunparse

import httpx

from all_togetharr.metadata.artwork_types import ArtworkImage
from all_togetharr.platform.image_proxy import _ALLOWED_HOSTS as _PROXY_ALLOWED_HOSTS
from all_togetharr.platform.logging import redact as _redact_log_text

_BASE_URL = "https://webservice.fanart.tv/v3"
_TIMEOUT = 10.0

_RE_KEY = re.compile(r"(api_key|client_key)=[^&\"\s]+")

# httpx log redaction — idempotent, attached once at import time
# ---------------------------------------------------------------------------

_httpx_redacted = False


def _redact_httpx_record(record: logging.LogRecord) -> None:
    msg = record.getMessage()
    redacted = _RE_KEY.sub(r"\1=REDACTED", msg)
    if redacted != msg:
        record.msg = redacted
        record.args = ()


class _ApiKeyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        _redact_httpx_record(record)
        return True


def _ensure_httpx_redacted() -> None:
    global _httpx_redacted
    if _httpx_redacted:
        return
    _httpx_redacted = True
    logger = logging.getLogger("httpx")
    logger.addFilter(_ApiKeyFilter())


_FANART_LOG = logging.getLogger("all_togetharr.metadata.fanart")


class FanartErrorKind(StrEnum):
    UNAUTHORIZED = "unauthorized"
    RATE_LIMITED = "rate_limited"
    UNREACHABLE = "unreachable"
    BAD_RESPONSE = "bad_response"


_ERROR_MESSAGES = {
    FanartErrorKind.UNAUTHORIZED: "fanart.tv API authentication failed",
    FanartErrorKind.RATE_LIMITED: "fanart.tv API rate limit exceeded",
    FanartErrorKind.UNREACHABLE: "fanart.tv API is unreachable",
    FanartErrorKind.BAD_RESPONSE: "fanart.tv API returned an unexpected response",
}


class FanartError(Exception):
    """Typed error for fanart.tv API failures."""

    def __init__(
        self,
        kind: FanartErrorKind,
        detail: str | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(_ERROR_MESSAGES[kind])
        self.kind = kind
        self.detail = detail
        self.retry_after = retry_after


class _NotFound(Exception):
    """Internal: the id has no artwork (fanart.tv 404)."""


@dataclass(frozen=True)
class FanartArtwork:
    posters: list[ArtworkImage]
    backgrounds: list[ArtworkImage]
    logos: list[ArtworkImage]


def _empty_artwork() -> FanartArtwork:
    return FanartArtwork(posters=[], backgrounds=[], logos=[])


def _body_snippet(body: bytes | None) -> str:
    if not body:
        return ""
    return body.decode("utf-8", errors="replace")[:200]


def _body_looks_like_html(body: bytes) -> bool:
    """Detect an HTML page by its leading bytes, ignoring a BOM and whitespace."""
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    stripped = body.lstrip()
    if not stripped:
        return False
    prefix = stripped.decode("utf-8", errors="replace")[:256].lower()
    return prefix.startswith("<!doctype html") or prefix.startswith("<html")


def _redact_url(url: str) -> str:
    """Strip the api_key and client_key from a URL for logging."""
    return _RE_KEY.sub(r"\1=REDACTED", url)


def _parse_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _float_to_int(value: object) -> int | None:
    try:
        return int(float(value))  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_likes(value: object) -> int:
    """Parse a fanart.tv "likes" field into a non-negative int.

    The real API sends likes as strings (e.g. "12"), so digit strings go
    through int(), other numeric strings and floats through int(float()),
    and plain ints are taken as-is. Bools, non-numeric values, and
    negatives become 0.
    """
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        likes = value
    elif isinstance(value, float):
        parsed = _float_to_int(value)
        if parsed is None:
            return 0
        likes = parsed
    elif isinstance(value, str):
        text = value.strip()
        try:
            likes = int(text)
        except ValueError:
            parsed = _float_to_int(text)
            if parsed is None:
                return 0
            likes = parsed
    else:
        return 0
    return likes if likes > 0 else 0


def _upgrade_fanart_scheme(url: str) -> str:
    """Rewrite http:// to https:// for fanart hosts the image proxy allows.

    The fanart.tv API sometimes returns image URLs with an http scheme (e.g.
    http://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg). The image
    proxy only accepts https URLs, so those would be rejected and never
    displayed. Only the scheme is changed, and only for fanart hosts that are
    on the proxy's allow-list; every other URL is returned unchanged. The
    proxy itself is not loosened.
    """
    parsed = urlparse(url)
    if parsed.scheme != "http":
        return url
    host = (parsed.hostname or "").lower()
    if not host.endswith("fanart.tv") or host not in _PROXY_ALLOWED_HOSTS:
        return url
    return urlunparse(parsed._replace(scheme="https"))


def _parse_image(item: object) -> ArtworkImage | None:
    if not isinstance(item, dict):
        return None
    url = item.get("url")
    if not isinstance(url, str) or not url:
        return None
    url = _upgrade_fanart_scheme(url)
    lang = item.get("lang")
    if not isinstance(lang, str) or not lang:
        lang = None
    return ArtworkImage(
        source="fanart",
        url=url,
        thumb_url=url,  # preview URL convention unverified; see module docstring
        lang=lang,
        likes=_parse_likes(item.get("likes")),
        width=_parse_int(item.get("width")),
        height=_parse_int(item.get("height")),
    )


def _images(body: dict, keys: dict[str, str]) -> FanartArtwork:
    posters: list[ArtworkImage] = []
    backgrounds: list[ArtworkImage] = []
    logos: list[ArtworkImage] = []
    for kind, key in keys.items():
        raw = body.get(key)
        if not isinstance(raw, list):
            continue
        images = [img for img in (_parse_image(item) for item in raw) if img is not None]
        images.sort(key=lambda img: img.likes, reverse=True)
        if kind == "posters":
            posters = images
        elif kind == "backgrounds":
            backgrounds = images
        else:
            logos = images
    return FanartArtwork(posters=posters, backgrounds=backgrounds, logos=logos)


_MOVIE_KEYS = {
    "posters": "movieposter",
    "backgrounds": "moviebackground",
    "logos": "hdmovielogo",
}

_TV_KEYS = {
    "posters": "tvposter",
    "backgrounds": "showbackground",
    "logos": "hdtvlogo",
}


@contextmanager
def _parsing():
    """Turn parse errors into BAD_RESPONSE."""
    try:
        yield
    except (KeyError, TypeError, ValueError, AttributeError):
        raise FanartError(FanartErrorKind.BAD_RESPONSE) from None


class FanartClient:
    """fanart.tv API client with typed errors."""

    def __init__(
        self,
        api_key: str,
        client_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
        base_url: str = _BASE_URL,
    ) -> None:
        _ensure_httpx_redacted()
        self._client = httpx.Client(
            base_url=base_url,
            timeout=_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        )
        self._api_key = api_key
        self._client_key = client_key

    def __enter__(self) -> "FanartClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _redact_detail(self, text: str) -> str:
        """Redact the configured API key and common secret patterns."""
        if self._api_key:
            text = text.replace(self._api_key, "REDACTED")
        if self._client_key:
            text = text.replace(self._client_key, "REDACTED")
        return _redact_log_text(text)

    def _get(self, path: str) -> dict:
        url = _redact_url(str(self._client.base_url))
        params = {"api_key": self._api_key}
        if self._client_key:
            params["client_key"] = self._client_key
        try:
            response = self._client.get(path, params=params)
        except httpx.HTTPError as exc:
            detail = self._redact_detail(f"{type(exc).__name__}: {exc}")
            _FANART_LOG.warning(
                "fanart.tv request to %s failed: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise FanartError(FanartErrorKind.UNREACHABLE, detail=detail) from None
        return self._process(response)

    def _process(self, response: httpx.Response) -> dict:
        url = _redact_url(str(self._client.base_url))
        if response.status_code == 200:
            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type or _body_looks_like_html(response.content):
                detail = self._redact_detail(
                    "This URL returned a web page, not fanart.tv artwork. "
                    "Check the fanart.tv base URL."
                )
                _FANART_LOG.warning(
                    "fanart.tv request to %s returned a web page",
                    url,
                    extra={"url": url, "detail": detail},
                )
                raise FanartError(FanartErrorKind.BAD_RESPONSE, detail=detail)
            try:
                body = response.json()
            except (ValueError, TypeError):
                detail = self._redact_detail("Response body is not JSON")
                _FANART_LOG.warning(
                    "fanart.tv request to %s returned a non-JSON body",
                    url,
                    extra={"url": url, "detail": detail},
                )
                raise FanartError(FanartErrorKind.BAD_RESPONSE, detail=detail) from None
            if not isinstance(body, dict):
                detail = self._redact_detail("Response body is not a JSON object")
                _FANART_LOG.warning(
                    "fanart.tv request to %s returned a non-object body",
                    url,
                    extra={"url": url, "detail": detail},
                )
                raise FanartError(FanartErrorKind.BAD_RESPONSE, detail=detail)
            return body

        body_snippet = _body_snippet(response.content)
        detail = f"HTTP {response.status_code}"
        if body_snippet:
            detail = f"{detail}; body: {body_snippet}"
        detail = self._redact_detail(detail)
        extra = {"url": url, "status": response.status_code, "detail": detail}

        if response.status_code in (401, 403):
            _FANART_LOG.warning(
                "fanart.tv request to %s unauthorized (%s)",
                url,
                response.status_code,
                extra=extra,
            )
            raise FanartError(FanartErrorKind.UNAUTHORIZED, detail=detail)
        if response.status_code == 404:
            raise _NotFound()
        if response.status_code == 429:
            retry_after_header = response.headers.get("Retry-After")
            retry_after: int | None = None
            if retry_after_header is not None:
                try:
                    retry_after = int(retry_after_header)
                except (ValueError, TypeError):
                    pass
            _FANART_LOG.warning(
                "fanart.tv request to %s rate limited",
                url,
                extra=extra,
            )
            raise FanartError(FanartErrorKind.RATE_LIMITED, detail=detail, retry_after=retry_after)
        if response.status_code >= 500:
            _FANART_LOG.warning(
                "fanart.tv request to %s server error (%s)",
                url,
                response.status_code,
                extra=extra,
            )
            raise FanartError(FanartErrorKind.UNREACHABLE, detail=detail)
        _FANART_LOG.warning(
            "fanart.tv request to %s unexpected response (%s)",
            url,
            response.status_code,
            extra=extra,
        )
        raise FanartError(FanartErrorKind.BAD_RESPONSE, detail=detail)

    def movie_artwork(
        self,
        tmdb_id: int,
        imdb_id: str | None = None,
    ) -> FanartArtwork:
        """Fetch movie artwork by TMDB id, falling back to the IMDb id on 404."""
        with _parsing():
            try:
                body = self._get(f"/movies/{tmdb_id}")
            except _NotFound:
                if not imdb_id:
                    return _empty_artwork()
                try:
                    body = self._get(f"/movies/{imdb_id}")
                except _NotFound:
                    return _empty_artwork()
            return _images(body, _MOVIE_KEYS)

    def tv_artwork(self, tvdb_id: int) -> FanartArtwork:
        """Fetch TV artwork by TVDB id."""
        with _parsing():
            try:
                body = self._get(f"/tv/{tvdb_id}")
            except _NotFound:
                return _empty_artwork()
            return _images(body, _TV_KEYS)
