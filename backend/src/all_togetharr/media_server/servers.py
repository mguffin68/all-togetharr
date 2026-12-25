"""Saved media server helpers: names, item links and per-server user links."""

import re
from urllib.parse import quote

import httpx

from all_togetharr.media_server import silo_ids
from all_togetharr.media_server.jellyfin import JellyfinClient
from all_togetharr.media_server.silo import SiloClient

_JELLYFIN_ITEM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def server_name(kind: str) -> str:
    """Return the display name of a media server kind."""
    if kind == "jellyfin":
        return "Jellyfin"
    if kind == "silo":
        return "Silo"
    raise ValueError(f"unknown media server kind: {kind!r}")


def build_client(
    server,
    api_key: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> JellyfinClient:
    """Build the API client for ``server.kind``."""
    kind = getattr(server, "kind", None)
    if kind == "jellyfin":
        return JellyfinClient(server.base_url, api_key, transport=transport)
    if kind == "silo":
        return SiloClient(
            server.base_url,
            api_key,
            native_url=getattr(server, "native_url", None),
            transport=transport,
        )
    raise ValueError(f"unknown media server kind: {kind!r}")


def item_url(server, item_id: str | None) -> str | None:
    """Return the web page for an item on a saved server, or None.

    None when the server is missing or disabled, the item id is missing or
    badly formed, or the server has no usable address saved.
    """
    if server is None or not server.enabled:
        return None
    if not isinstance(item_id, str):
        return None
    item_id = item_id.strip()
    if not item_id:
        return None
    if server.kind == "jellyfin":
        if _JELLYFIN_ITEM_ID_RE.fullmatch(item_id) is None:
            return None
        base = (server.public_url or server.base_url or "").rstrip("/")
        if not base:
            return None
        return f"{base}/web/#/details?id={item_id}"
    if server.kind == "silo":
        content = silo_ids.content_id(item_id)
        if content is None:
            return None
        base = (server.public_url or server.native_url or "").rstrip("/")
        if not base:
            return None
        return f"{base}/item/{quote(content, safe='')}"
    raise ValueError(f"unknown media server kind: {server.kind!r}")


def linked_user_id(user, kind: str) -> str | None:
    """Return the user's id on the given server, from that server's column."""
    if kind == "jellyfin":
        return user.jellyfin_user_id
    if kind == "silo":
        return user.silo_user_id
    raise ValueError(f"unknown media server kind: {kind!r}")


def linked_token(user, kind: str) -> str | None:
    """Return the user's encrypted token for the given server's column."""
    if kind == "jellyfin":
        return user.jellyfin_token_encrypted
    if kind == "silo":
        return user.silo_token_encrypted
    raise ValueError(f"unknown media server kind: {kind!r}")
