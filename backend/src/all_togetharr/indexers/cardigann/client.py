"""HTTP client for Cardigann-indexed torrent trackers (httpx 0.28)."""

from __future__ import annotations

import json
import logging
import re
import urllib.parse
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import httpx

from all_togetharr.indexers.torznab import TorznabErrorKind as ErrorKind
from all_togetharr.platform.logging import redact_tracker_keys as _redact_tracker_keys

logger = logging.getLogger("all_togetharr.indexers.cardigann.client")

DEFAULT_USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

PROXY_SCHEMES = ("http", "https", "socks5", "socks5h")
CONNECT_TIMEOUT = 10.0
MAX_BODY_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 20

# ---------------------------------------------------------------------------
# Module-level httpx redaction filter  (attached ONCE)
# ---------------------------------------------------------------------------

_httpx_filter_attached = False


def _ensure_httpx_filter() -> None:
    """Attach a logging.Filter to the httpx logger so query strings are redacted."""
    global _httpx_filter_attached
    if _httpx_filter_attached:
        return
    _httpx_filter_attached = True

    _httpx_logger = logging.getLogger("httpx")
    _httpx_logger.addFilter(_HttpxQueryRedactor())


class _HttpxQueryRedactor(logging.Filter):
    """Rewrites httpx log records so any URL query is replaced with ?REDACTED."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = re.sub(r"\?[^\s\"']*", "?REDACTED", msg)
        record.msg = redacted
        record.args = ()
        return True


_ensure_httpx_filter()


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class CardigannError(Exception):
    """Error raised by :class:`CardigannClient`."""

    def __init__(self, kind: ErrorKind, detail: str | None = None) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.detail = detail


# ---------------------------------------------------------------------------
# Session blob
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionBlob:
    cookies: dict[str, str]
    expires_at: datetime | None
    user_agent: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "cookies": self.cookies,
                "expires_at": self.expires_at.isoformat() if self.expires_at else None,
                "user_agent": self.user_agent,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, text: str) -> SessionBlob:
        data = json.loads(text)
        expires_at = data["expires_at"]
        if expires_at is not None:
            expires_at = datetime.fromisoformat(expires_at)
        return cls(
            cookies=data["cookies"],
            expires_at=expires_at,
            user_agent=data["user_agent"],
        )


# ---------------------------------------------------------------------------
# Cookie helpers
# ---------------------------------------------------------------------------


def parse_cookie_header(header: str | None) -> dict[str, str]:
    """Parse a ``Set-Cookie`` header value into a name → value dict.

    ``"a=1; b=x=y; ; c"`` → ``{"a": "1", "b": "x=y"}``.
    ``None`` or ``""`` → ``{}``.
    """
    if not header:
        return {}
    result: dict[str, str] = {}
    for part in header.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        name, value = part.split("=", 1)
        result[name.strip()] = value.strip()
    return result


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class CardigannClient:
    """Thin httpx-based client for Cardigann tracker endpoints."""

    def __init__(
        self,
        site_link: str,
        *,
        transport: httpx.BaseTransport | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        timeout: float = 30.0,
        secrets: Iterable[str] = (),
        proxy: str | None = None,
        encoding: str | None = None,
        max_body_bytes: int = MAX_BODY_BYTES,
    ) -> None:
        _ensure_httpx_filter()
        if proxy:
            scheme = proxy.split("://", 1)[0].lower() if "://" in proxy else ""
            if scheme not in PROXY_SCHEMES:
                raise ValueError(f"unsupported proxy scheme {scheme or proxy!r}")
            if transport is None:
                transport = httpx.HTTPTransport(proxy=proxy)
        self._client = httpx.Client(
            transport=transport,
            timeout=httpx.Timeout(timeout, connect=min(CONNECT_TIMEOUT, timeout)),
            follow_redirects=False,
        )
        self.site_link = site_link
        self.user_agent = user_agent
        self.proxy = proxy
        self.encoding = encoding          # used by Task 120b
        self.max_body_bytes = max_body_bytes
        self._secrets: set[str] = {s for s in (secrets or ()) if s}
        if proxy and "@" in proxy:        # proxy credentials are secrets
            userinfo = proxy.split("://", 1)[1].rsplit("@", 1)[0]
            self.add_secret(userinfo)
            if ":" in userinfo:
                password = userinfo.split(":", 1)[1]
                self.add_secret(password)
                self.add_secret(urllib.parse.unquote(password))

    # -- properties / attributes --------------------------------------------

    @property
    def cookies(self) -> dict[str, str]:
        return {c.name: c.value for c in self._client.cookies.jar}

    # -- cookie management --------------------------------------------------

    def set_cookies(self, cookies: Mapping[str, str]) -> None:
        """Replace the entire cookie jar."""
        self._client.cookies.clear()
        for name, value in cookies.items():
            self._client.cookies.set(name, value)

    def add_secret(self, value: str | None) -> None:
        """Add a secret value that should be redacted from log output."""
        if value:
            self._secrets.add(value)

    # -- URL resolution -----------------------------------------------------

    def resolve(self, path: str, base: str | None = None) -> str:
        return urljoin(base or self.site_link, path)

    # -- redaction ----------------------------------------------------------

    def redact(self, text: str) -> str:
        """Redact every secret and every current cookie value (len ≥ 4) with
        ``REDACTED``, then run the platform-level redactor."""
        for secret in self._secrets:
            text = text.replace(secret, "REDACTED")
        for _name, value in self.cookies.items():
            if len(value) >= 4:
                text = text.replace(value, "REDACTED")
        return _redact_tracker_keys(text)

    # -- HTTP request -------------------------------------------------------

    def _send(self, req: httpx.Request) -> httpx.Response:
        """Send one request (no redirects) and read its body under the cap."""
        try:
            response = self._client.send(req, follow_redirects=False, stream=True)
            try:
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > self.max_body_bytes:
                        raise CardigannError(
                            ErrorKind.BAD_RESPONSE,
                            detail=f"response larger than {self.max_body_bytes} bytes",
                        )
                response._content = bytes(body)  # the body is read; .text/.content work
            finally:
                response.close()
        except httpx.InvalidURL as exc:
            # httpx builds the next request even with follow_redirects=False;
            # a javascript:/data: Location fails there before our scheme check.
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, detail=self.redact(str(exc))
            ) from None
        except httpx.TransportError as exc:
            raise CardigannError(
                ErrorKind.UNREACHABLE, detail=self.redact(str(exc))
            ) from None
        except httpx.RequestError as exc:
            # Everything else that can go wrong on the wire (TooManyRedirects,
            # DecodingError, ...) is a bad response, not an unreachable host.
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, detail=self.redact(str(exc))
            ) from None
        return response

    def request(
        self,
        method: str,
        url: str,
        *,
        params=None,
        data=None,
        headers: Mapping[str, str] | None = None,
        follow_redirects: bool = True,
    ) -> httpx.Response:
        try:
            url = self.resolve(url)
            merged = {"User-Agent": self.user_agent, **(headers or {})}
            req = self._client.build_request(
                method, url, params=params, data=data, headers=merged
            )
        except (ValueError, httpx.InvalidURL) as exc:
            # A malformed definition URL (bad urljoin target, bad port, ...) is
            # a bad response from a bad definition, not a crash.
            raise CardigannError(
                ErrorKind.BAD_RESPONSE, detail=self.redact(str(exc))
            ) from None
        response = self._send(req)
        hops = 0
        while follow_redirects and response.is_redirect:
            location = response.headers.get("location", "")
            target = urljoin(str(response.url), location)
            scheme = urlsplit(target).scheme.lower()
            if scheme == "magnet":
                # A magnet link is the answer: return the 3xx for the caller to
                # read, without httpx's mangled next_request attached.
                response.next_request = None
                break
            if scheme not in ("http", "https"):
                raise CardigannError(
                    ErrorKind.BAD_RESPONSE,
                    detail=f"redirect to unsupported scheme {scheme!r}",
                )
            if hops >= MAX_REDIRECTS:
                raise CardigannError(
                    ErrorKind.BAD_RESPONSE,
                    detail=f"more than {MAX_REDIRECTS} redirects",
                )
            next_request = response.next_request
            if next_request is None:
                break
            hops += 1
            response = self._send(next_request)

        if self.encoding:
            response.encoding = self.encoding  # the definition's encoding wins over the header

        logger.debug("%s %s -> %s", method, url.split("?")[0], response.status_code)
        return response

    # -- session export / import --------------------------------------------

    def export_session(self, expires_at: datetime | None) -> SessionBlob:
        return SessionBlob(self.cookies, expires_at, self.user_agent)

    def load_session(self, blob: SessionBlob) -> None:
        self.set_cookies(blob.cookies)
        self.user_agent = blob.user_agent

    # -- context manager ----------------------------------------------------

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> CardigannClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
