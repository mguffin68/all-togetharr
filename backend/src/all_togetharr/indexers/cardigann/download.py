"""Resolve a Cardigann release's download link to a magnet or a .torrent."""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlsplit

import httpx

from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.indexers.cardigann.client import CardigannError, ErrorKind
from all_togetharr.indexers.cardigann.selector import (
    SelectorError,
    apply_block,
    parse_document,
)
from all_togetharr.indexers.cardigann.template import render

TRACKERS = (  # Prowlarr MagnetLinkBuilder, in this order
    "http://tracker.opentrackr.org:1337/announce",
    "udp://tracker.auctor.tv:6969/announce",
    "udp://opentracker.i2p.rocks:6969/announce",
    "https://opentracker.i2p.rocks:443/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.openbittorrent.com:6969/announce",
    "http://tracker.openbittorrent.com:80/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://explodie.org:6969/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://uploads.gamecoast.net:6969/announce",
    "udp://tracker1.bt.moack.co.kr:80/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.theoks.net:6969/announce",
    "udp://tracker.skyts.net:6969/announce",
    "udp://tracker-udp.gbitt.info:80/announce",
    "udp://open.tracker.ink:6969/announce",
    "udp://movies.zsw.ca:6969/announce",
)

_HEX40 = re.compile(r"[0-9a-fA-F]{40}")

logger = logging.getLogger("all_togetharr.indexers.cardigann.download")


def uri_variables(link: str) -> dict:
    parts = urlsplit(link)
    query: dict[str, str] = {}
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        query.setdefault(key, value)
    path = parts.path or "/"
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return {
        "AbsoluteUri": link,
        "AbsolutePath": path,
        "Scheme": parts.scheme,
        "Host": parts.hostname or "",
        "Port": str(port),
        "PathAndQuery": path + ("?" + parts.query if parts.query else ""),
        "Query": query,
    }


def infohash_magnet(info_hash: str | None, title: str | None) -> str | None:
    if not info_hash or not title:
        return None
    if not info_hash.strip() or not title.strip():
        return None
    if not _HEX40.fullmatch(info_hash.strip()):
        return None
    magnet = (
        f"magnet:?xt=urn:btih:{info_hash.strip().lower()}"
        f"&dn={quote(title.strip(), safe='')}"
    )
    return magnet + "".join(f"&tr={quote(t, safe='')}" for t in TRACKERS)


def to_fetched(resp: httpx.Response) -> FetchedRelease:
    if resp.is_redirect:
        location = resp.headers.get("location", "")
        if location.lower().startswith("magnet:"):
            return FetchedRelease(magnet=location)
    if resp.content.startswith(b"d"):
        return FetchedRelease(torrent_bytes=resp.content)
    raise CardigannError(ErrorKind.BAD_RESPONSE, "not a torrent file")


def _match(doc, block, variables) -> str | None:
    if isinstance(block, str):
        return apply_block(doc, {"selector": block}, variables)
    return apply_block(doc, block, variables)


def resolve_download(definition, link, variables, request, *, site_link) -> FetchedRelease:
    d = definition.download
    v = {**variables, "DownloadUri": uri_variables(link)}
    raw = (
        (d.headers if d is not None and d.headers else None)
        or (definition.search.headers if definition.search else None)
        or {}
    )
    headers = {
        str(k): render(str(x[0] if isinstance(x, list) else x), v) for k, x in raw.items()
    }
    method = "POST" if d is not None and (d.method or "").lower() == "post" else "GET"
    if d is None:
        return to_fetched(request(method, link, headers=headers))
    response = None
    if d.before is not None:
        path = d.before.path
        if d.before.path_selector is not None:
            response = request("GET", link, headers=headers)
            path = apply_block(parse_document(response.text), d.before.path_selector, v)
        response = _before(
            d.before, path or "", v, request, {**headers, "Referer": link}, site_link
        )
    if d.infohash is not None:
        ih = d.infohash
        if not ih.use_before_response or d.before is None or response is None:
            response = request("GET", link, headers=headers)
        doc = parse_document(response.text)
        try:
            magnet = infohash_magnet(_match(doc, ih.hash, v), _match(doc, ih.title, v))
        except SelectorError:
            # Prowlarr catches a bad infohash/title selector and falls back to
            # the plain link, like a miss.
            magnet = None
        if magnet is not None:
            return FetchedRelease(magnet=magnet)
        logger.info(
            "%s: infohash selectors did not match; using the download link", definition.id
        )
    elif d.selectors:
        for sel in d.selectors:
            try:
                if not sel.use_before_response or d.before is None or response is None:
                    response = request("GET", link, headers=headers)
                href = apply_block(
                    parse_document(response.text),
                    sel.model_dump(by_alias=True, exclude_none=True),
                    v,
                )
                if not href:
                    continue
                target = urljoin(link, href)
                if target.lower().startswith("magnet:"):
                    return FetchedRelease(magnet=target)
                fetched = None
                if definition.test_link_torrent is not False:
                    # not a torrent (bad_response): the except below tries the next selector
                    fetched = to_fetched(request("GET", target, headers=headers))
            except SelectorError:
                continue
            except CardigannError as exc:
                if exc.kind != ErrorKind.BAD_RESPONSE:
                    raise
                continue
            # The loop only picks the URL; the download itself is outside the try,
            # so its errors propagate (Prowlarr downloads after DownloadRequest returns).
            if fetched is not None and method == "GET":
                return fetched  # reuse the tested download (Prowlarr fetches twice)
            return to_fetched(request(method, target, headers=headers))
        raise CardigannError(ErrorKind.BAD_RESPONSE, "download selectors didn't match")
    return to_fetched(request(method, link, headers=headers))


def _before(before, path, v, request, headers, site_link) -> httpx.Response:
    url = urljoin(site_link, render(path, v))
    pairs = [(k, render(str(x), v)) for k, x in (before.inputs or {}).items()]
    if (before.method or "").lower() == "post":
        return request("POST", url, data=dict(pairs), headers=headers)
    if pairs:
        url += ("&" if "?" in url else "?") + (before.query_separator or "&").join(
            urlencode([p]) for p in pairs
        )
    return request("GET", url, headers=headers)
