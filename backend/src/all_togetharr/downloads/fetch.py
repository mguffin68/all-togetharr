"""Fetch a release magnet or torrent from its download URL."""

import logging
from dataclasses import dataclass
from urllib.parse import urljoin

import httpx

_MAX_TORRENT_SIZE = 10 * 1024 * 1024  # 10 MB
_MAX_REDIRECTS = 5

logger = logging.getLogger("all_togetharr.downloads.fetch")


class ReleaseFetchErrorKind:
    UNREACHABLE = "unreachable"
    BAD_RESPONSE = "bad_response"
    TOO_LARGE = "too_large"
    UNAUTHORIZED = "unauthorized"
    RATE_LIMITED = "rate_limited"


class ReleaseFetchError(Exception):
    def __init__(self, kind: str) -> None:
        self.kind = kind
        _messages = {
            ReleaseFetchErrorKind.UNREACHABLE: "Release fetch: source is unreachable",
            ReleaseFetchErrorKind.BAD_RESPONSE: "Release fetch: unexpected response",
            ReleaseFetchErrorKind.TOO_LARGE: "Release fetch: torrent file is too large",
            ReleaseFetchErrorKind.UNAUTHORIZED: "Release fetch: indexer login failed",
            ReleaseFetchErrorKind.RATE_LIMITED: "Release fetch: indexer is rate limiting requests",
        }
        super().__init__(_messages[kind])


@dataclass(frozen=True)
class FetchedRelease:
    magnet: str | None = None
    torrent_bytes: bytes | None = None

    def __post_init__(self) -> None:
        both = (self.magnet is not None) + (self.torrent_bytes is not None)
        if both != 1:
            raise ValueError("Exactly one of magnet or torrent_bytes must be set")


def _is_bencoded(data: bytes) -> bool:
    return len(data) > 0 and data[0:1] == b"d"


def fetch_release(
    url: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> FetchedRelease:
    """Fetch a release from its download URL.

    Returns a magnet string or torrent bytes. The URL must not contain
    secrets in logs or error messages.
    """
    client = httpx.Client(
        follow_redirects=False,
        timeout=30.0,
        transport=transport,
    )
    try:
        return _fetch_with_redirects(client, url, 0)
    finally:
        client.close()


def _fetch_with_redirects(
    client: httpx.Client, url: str, redirects: int
) -> FetchedRelease:
    try:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 500:
                raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE)
            if resp.status_code in (301, 302, 303, 307, 308):
                if redirects >= _MAX_REDIRECTS:
                    raise ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE)
                location = resp.headers.get("location")
                if location is None:
                    raise ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE)
                if location.startswith("magnet:"):
                    return FetchedRelease(magnet=location)
                next_url = urljoin(url, location)
                return _fetch_with_redirects(client, next_url, redirects + 1)
            if resp.status_code != 200:
                raise ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE)
            body: list[bytes] = []
            total = 0
            for chunk in resp.iter_bytes():
                total += len(chunk)
                if total > _MAX_TORRENT_SIZE:
                    raise ReleaseFetchError(ReleaseFetchErrorKind.TOO_LARGE)
                body.append(chunk)
            data = b"".join(body)
    except httpx.HTTPError:
        raise ReleaseFetchError(ReleaseFetchErrorKind.UNREACHABLE) from None
    if not _is_bencoded(data):
        raise ReleaseFetchError(ReleaseFetchErrorKind.BAD_RESPONSE)
    return FetchedRelease(torrent_bytes=data)
