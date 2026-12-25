"""qBittorrent WebAPI v2 client."""

import ipaddress
import logging
import socket
import time
from typing import Any
from urllib.parse import urlparse, urlunparse

import httpx

from all_togetharr.downloads.client import (
    DOWNLOAD_ACTIONS,
    AddRequest,
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
    FileInfo,
    PeerInfo,
    TorrentDetail,
    TrackerInfo,
)

_API_PREFIX = "/api/v2"
_LOGIN_PATH = f"{_API_PREFIX}/auth/login"
_STATE_MAP: dict[str, DownloadState] = {
    "error": DownloadState.ERROR,
    "missingFiles": DownloadState.ERROR,
    "uploading": DownloadState.COMPLETED,
    "stalledUP": DownloadState.COMPLETED,
    "queuedUP": DownloadState.COMPLETED,
    "forcedUP": DownloadState.COMPLETED,
    "pausedUP": DownloadState.COMPLETED,
    "stoppedUP": DownloadState.COMPLETED,
    "checkingUP": DownloadState.COMPLETED,
    "downloading": DownloadState.DOWNLOADING,
    "forcedDL": DownloadState.DOWNLOADING,
    "metaDL": DownloadState.DOWNLOADING,
    "forcedMetaDL": DownloadState.DOWNLOADING,
    "allocating": DownloadState.DOWNLOADING,
    "checkingDL": DownloadState.DOWNLOADING,
    "checkingResumeData": DownloadState.DOWNLOADING,
    "moving": DownloadState.DOWNLOADING,
    "queuedDL": DownloadState.QUEUED,
    "pausedDL": DownloadState.PAUSED,
    "stoppedDL": DownloadState.PAUSED,
    "stalledDL": DownloadState.STALLED,
}

logger = logging.getLogger("all_togetharr.downloads.qbittorrent")

_SNIPPET_LIMIT = 100

_BAD_CREDENTIALS_DETAIL = "qBittorrent rejected the username or password."

_LOGIN_FORBIDDEN_DETAIL = (
    "qBittorrent refused the login (HTTP 403). qBittorrent temporarily bans an "
    "IP address after repeated failed logins, so wait a few minutes and check "
    "the username and password."
)

_HTML_RESPONSE_DETAIL = (
    "This URL returned a web page, not the qBittorrent API. Use the qBittorrent "
    "WebUI address, for example http://192.168.1.10:8080."
)

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

# qBittorrent 5 renamed torrents/pause|resume to torrents/stop|start.
_ACTION_PATHS: dict[str, str] = {
    "pause": "torrents/stop",
    "resume": "torrents/start",
    "force_start": "torrents/setForceStart",
    "recheck": "torrents/recheck",
    "reannounce": "torrents/reannounce",
}

_LEGACY_PAUSE_RESUME_PATHS: dict[str, str] = {
    "pause": "torrents/pause",
    "resume": "torrents/resume",
}

_QUEUE_PATHS: dict[str, str] = {
    "queue_top": "torrents/topPrio",
    "queue_up": "torrents/increasePrio",
    "queue_down": "torrents/decreasePrio",
    "queue_bottom": "torrents/bottomPrio",
}


def _body_snippet(body: bytes | None, limit: int = _SNIPPET_LIMIT) -> str:
    """Return the first ``limit`` characters of a response body, one line."""
    if not body:
        return ""
    text = body.decode("utf-8", errors="replace")[:limit]
    return " ".join(text.split())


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
    """Drop any user:password part of a URL before logging or reporting it."""
    parsed = urlparse(url)
    if parsed.username is None and parsed.password is None:
        return url
    host = parsed.hostname or ""
    netloc = f"{host}:{parsed.port}" if parsed.port else host
    return urlunparse(parsed._replace(netloc=netloc))


def _loopback_hint(base_url: str) -> str:
    """Explain a self-referencing host that resolves to the container itself."""
    parsed = urlparse(base_url)
    host = parsed.hostname
    if not host or host in _LOOPBACK_HOSTS:
        return ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        addresses = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except OSError:
        return ""
    if not addresses:
        return ""
    addr = addresses[0][4][0]
    try:
        if not ipaddress.ip_address(addr).is_loopback:
            return ""
    except ValueError:
        return ""
    return (
        f" `{host}` resolves to {addr} inside the All-Togetharr container, which "
        "is the container itself. Use the server's LAN IP or the qBittorrent "
        "container name instead."
    )


def _map_state(raw: str) -> DownloadState:
    return _STATE_MAP.get(raw, DownloadState.ERROR)


def _parse_torrent(data: dict[str, Any]) -> DownloadStatus:
    raw_state = data.get("state")
    if raw_state is None:
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    h = data.get("hash")
    if h is None:
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    eta = data.get("eta", -1)
    if eta is None or eta < 0 or eta == 8640000:
        eta = None
    dlspeed = data.get("dlspeed")
    if dlspeed is None or dlspeed <= 0:
        speed_bps = None
    else:
        speed_bps = int(dlspeed)
    total_size = data.get("total_size")
    if total_size is None:
        total_size = data.get("size", 0)

    # Ratio: qBittorrent uses -1 as a placeholder meaning "unknown"
    ratio_raw = data.get("ratio")
    if ratio_raw is None or ratio_raw < 0:
        ratio: float | None = None
    else:
        ratio = float(ratio_raw)

    # Seeding time: seconds as int, -1 or missing means unknown
    seeding_time_raw = data.get("seeding_time")
    if seeding_time_raw is None or seeding_time_raw < 0:
        seeding_seconds: int | None = None
    else:
        seeding_seconds = int(seeding_time_raw)

    # Inactive time: seconds since the last activity (last_activity is a unix
    # timestamp); missing or <= 0 means unknown
    last_activity_raw = data.get("last_activity")
    if (
        last_activity_raw is None
        or isinstance(last_activity_raw, bool)
        or not isinstance(last_activity_raw, int | float)
        or last_activity_raw <= 0
    ):
        inactive_seconds: int | None = None
    else:
        inactive_seconds = max(0, int(time.time() - last_activity_raw))

    # Upload stats and the pause flag, read from the same qBittorrent status.
    # Upload speed mirrors the download-speed handling: <= 0 means "not
    # uploading" and is reported as None.  Uploaded bytes and peer count are
    # cumulative counters, so 0 is a real value.  "paused" comes from the raw
    # state, never from the mapped state: a pausedUP/stoppedUP torrent still
    # maps to COMPLETED, so the paused flag is what tells a caller it is not
    # actually uploading.
    upload_rate_raw = data.get("upspeed")
    if upload_rate_raw is None or upload_rate_raw <= 0:
        upload_bps: int | None = None
    else:
        upload_bps = int(upload_rate_raw)

    uploaded_raw = data.get("uploaded")
    if (
        uploaded_raw is None
        or isinstance(uploaded_raw, bool)
        or not isinstance(uploaded_raw, int | float)
        or uploaded_raw < 0
    ):
        uploaded_bytes: int | None = None
    else:
        uploaded_bytes = int(uploaded_raw)

    peers_raw = data.get("peers")
    if (
        peers_raw is None
        or isinstance(peers_raw, bool)
        or not isinstance(peers_raw, int | float)
        or peers_raw < 0
    ):
        num_peers: int | None = None
    else:
        num_peers = int(peers_raw)

    paused = raw_state in ("pausedUP", "stoppedUP")

    return DownloadStatus(
        hash=h,
        name=data.get("name", ""),
        state=_map_state(raw_state),
        raw_state=raw_state,
        progress=float(data.get("progress", 0)),
        size_bytes=int(total_size),
        downloaded_bytes=int(data.get("downloaded", 0)),
        eta_seconds=eta,
        speed_bps=speed_bps,
        save_path=data.get("save_path", ""),
        content_path=data.get("content_path", ""),
        category=data.get("category", ""),
        ratio=ratio,
        seeding_seconds=seeding_seconds,
        inactive_seconds=inactive_seconds,
        upload_bps=upload_bps,
        uploaded_bytes=uploaded_bytes,
        num_peers=num_peers,
        paused=paused,
    )


class QBittorrentClient:
    """qBittorrent WebAPI v2 client."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        transport: httpx.BaseTransport | None = None,
        *,
        timeout: float | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._username = username
        self._password = password
        self._client = httpx.Client(
            base_url=base_url,
            timeout=10.0 if timeout is None else timeout,
            follow_redirects=False,
            transport=transport,
        )
        self._logged_in = False

    def __enter__(self) -> "QBittorrentClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _scrub(self, text: str) -> str:
        """Remove the configured password from a string that leaves the client."""
        if not text:
            return text
        if self._password and self._password in text:
            text = text.replace(self._password, "REDACTED")
        return text

    def _failure(
        self,
        kind: DownloadClientErrorKind,
        detail: str | None = None,
    ) -> DownloadClientError:
        """Build an error, scrubbing the password and adding the loopback hint."""
        cleaned = self._scrub(detail) if detail else ""
        hint = _loopback_hint(self._base_url)
        if hint:
            cleaned = f"{cleaned}{hint}" if cleaned else hint.lstrip()
        return DownloadClientError(kind, detail=cleaned or None)

    def _warn_failure(self, method: str, path: str, resp: httpx.Response) -> None:
        """Log a failure without the password, the SID cookie or the body sent."""
        logger.warning(
            "qBittorrent %s %s failed (HTTP %s): %s",
            method,
            _redact_url(f"{self._base_url}{path}"),
            resp.status_code,
            self._scrub(_body_snippet(resp.content)),
        )

    def _status_detail(self, path: str, resp: httpx.Response) -> str:
        """Describe a non-200 reply by status, path and a short body snippet."""
        detail = f"qBittorrent answered HTTP {resp.status_code} for {path}"
        snippet = self._scrub(_body_snippet(resp.content))
        if snippet:
            detail = f"{detail}: {snippet}"
        return detail

    def _login(self) -> None:
        try:
            resp = self._client.post(
                _LOGIN_PATH,
                data={"username": self._username, "password": self._password},
                headers={"Referer": self._base_url},
            )
        except httpx.HTTPError as exc:
            raise self._failure(
                DownloadClientErrorKind.UNREACHABLE,
                f"{type(exc).__name__}: {exc}",
            ) from None

        status = resp.status_code
        text = resp.text.strip()
        content_type = resp.headers.get("content-type", "").lower()
        login_url = _redact_url(f"{self._base_url}{_LOGIN_PATH}")

        if status in (200, 204) and text in ("", "Ok."):
            self._logged_in = True
            return

        self._warn_failure("POST", _LOGIN_PATH, resp)

        if status == 401:
            raise self._failure(DownloadClientErrorKind.UNAUTHORIZED, _BAD_CREDENTIALS_DETAIL)
        if status == 403:
            raise self._failure(DownloadClientErrorKind.UNAUTHORIZED, _LOGIN_FORBIDDEN_DETAIL)
        if status in (404, 405):
            raise self._failure(
                DownloadClientErrorKind.BAD_RESPONSE,
                f"This URL is not a qBittorrent WebUI ({login_url} answered HTTP "
                f"{status}). Check the host and port.",
            )
        if status >= 500:
            raise self._failure(
                DownloadClientErrorKind.UNREACHABLE,
                self._status_detail(_LOGIN_PATH, resp),
            )
        if "text/html" in content_type or _body_looks_like_html(resp.content):
            raise self._failure(DownloadClientErrorKind.BAD_RESPONSE, _HTML_RESPONSE_DETAIL)
        if text == "Fails.":
            raise self._failure(DownloadClientErrorKind.UNAUTHORIZED, _BAD_CREDENTIALS_DETAIL)
        detail = f"Unexpected reply from qBittorrent login (HTTP {status})"
        snippet = self._scrub(_body_snippet(resp.content))
        if snippet:
            detail = f"{detail}: {snippet}"
        raise self._failure(DownloadClientErrorKind.BAD_RESPONSE, detail)

    def _ensure_logged_in(self) -> None:
        if not self._logged_in:
            self._login()

    def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return getattr(self._client, method.lower())(path, **kwargs)
        except httpx.HTTPError as exc:
            raise self._failure(
                DownloadClientErrorKind.UNREACHABLE,
                f"{type(exc).__name__}: {exc}",
            ) from None

    def _request(
        self,
        method: str,
        path: str,
        *,
        allow_status: tuple[int, ...] = (),
        **kwargs: Any,
    ) -> httpx.Response:
        """Send a request, handling the 403 re-login retry once.

        Statuses listed in ``allow_status`` are handed back to the caller
        instead of being mapped to an error, so a caller can act on a 404 or
        409 itself. Every other non-200 reply keeps the normal mapping.
        """
        resp = self._send(method, path, **kwargs)
        if resp.status_code == 403:
            self._login()
            resp = self._send(method, path, **kwargs)
        if resp.status_code == 200 or resp.status_code in allow_status:
            return resp

        self._warn_failure(method, path, resp)
        if resp.status_code == 403:
            raise self._failure(
                DownloadClientErrorKind.UNAUTHORIZED,
                self._status_detail(path, resp),
            )
        if resp.status_code >= 500:
            raise self._failure(
                DownloadClientErrorKind.UNREACHABLE,
                self._status_detail(path, resp),
            )
        if resp.status_code == 415:
            raise self._failure(
                DownloadClientErrorKind.REJECTED,
                self._status_detail(path, resp),
            )
        if resp.status_code == 404:
            raise self._failure(
                DownloadClientErrorKind.BAD_RESPONSE,
                f"qBittorrent API path not found ({path} answered HTTP 404)",
            )
        raise self._failure(
            DownloadClientErrorKind.BAD_RESPONSE,
            self._status_detail(path, resp),
        )

    def _process_response(self, resp: httpx.Response) -> bytes:
        """Check body for failure markers like 'Fails.'."""
        if resp.status_code != 200:
            return resp.content
        text = resp.text.strip()
        if text == "Fails.":
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        return resp.content

    def add(self, request: AddRequest) -> None:
        form: dict[str, Any] = {
            "paused": "false",
            "category": request.category,
            "tags": request.tag,
        }
        files: dict[str, Any] | None = None
        if request.torrent_bytes is not None:
            files = {"torrents": ("release.torrent", request.torrent_bytes)}
            form["urls"] = ""
        elif request.url is not None:
            form["urls"] = request.url
        elif request.magnet is not None:
            form["urls"] = request.magnet
        self._ensure_logged_in()
        resp = self._request(
            "POST",
            f"{_API_PREFIX}/torrents/add",
            data=form,
            files=files,
        )
        self._process_response(resp)

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        self._ensure_logged_in()
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/torrents/info",
            params={"tag": tag},
        )
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None
        if not data:
            return None
        if not isinstance(data, list) or not isinstance(data[0], dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        return _parse_torrent(data[0])

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        self._ensure_logged_in()
        self._request(
            "POST",
            f"{_API_PREFIX}/torrents/delete",
            data={"hashes": hash, "deleteFiles": "true" if delete_files else "false"},
        )

    def version(self) -> str:
        self._ensure_logged_in()
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/app/version",
        )
        return resp.text.strip()

    def ensure_category(self, name: str) -> None:
        """Ensure the download category exists, creating it if necessary."""
        self._ensure_logged_in()
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/torrents/categories",
        )
        try:
            categories = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None
        if not isinstance(categories, dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        if name in categories:
            return
        try:
            resp = self._request(
                "POST",
                f"{_API_PREFIX}/torrents/createCategory",
                data={"category": name, "savePath": ""},
            )
        except DownloadClientError as exc:
            if exc.kind == DownloadClientErrorKind.BAD_RESPONSE:
                raise DownloadClientError(DownloadClientErrorKind.REJECTED) from None
            raise
        if resp.status_code in (400, 409):
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)

    def _pause_or_resume(self, hash: str, action: str) -> None:
        """Pause or resume a torrent, tolerating the qBittorrent 4.x names.

        Only an HTTP 404 on torrents/stop|start (qBittorrent 4.x has no such
        path) falls back to torrents/pause|resume. Any other failure, such as
        a 400 or 403, is reported as-is instead of being retried blindly.
        """
        resp = self._request(
            "POST",
            f"{_API_PREFIX}/{_ACTION_PATHS[action]}",
            data={"hashes": hash},
            allow_status=(404,),
        )
        if resp.status_code != 404:
            return
        self._request(
            "POST",
            f"{_API_PREFIX}/{_LEGACY_PAUSE_RESUME_PATHS[action]}",
            data={"hashes": hash},
        )

    def action(self, hash: str, action: str) -> None:
        """Execute an action on a torrent by hash."""
        if action not in DOWNLOAD_ACTIONS:
            raise ValueError(f"Unknown action: {action}")

        self._ensure_logged_in()

        # Queue moves: qBittorrent answers 409 when torrent queueing is off and
        # 400 when it refuses the move outright; both are refusals, not broken
        # responses, so they map to REJECTED.
        if action in _QUEUE_PATHS:
            path = f"{_API_PREFIX}/{_QUEUE_PATHS[action]}"
            resp = self._request(
                "POST",
                path,
                data={"hashes": hash},
                allow_status=(400, 409),
            )
            if resp.status_code in (400, 409):
                self._warn_failure("POST", path, resp)
                if resp.status_code == 409:
                    detail = "Torrent queueing is disabled in qBittorrent"
                else:
                    detail = self._status_detail(path, resp)
                raise self._failure(DownloadClientErrorKind.REJECTED, detail)
            return

        if action in _LEGACY_PAUSE_RESUME_PATHS:
            self._pause_or_resume(hash, action)
            return

        data = {"hashes": hash}
        if action == "force_start":
            data["value"] = "true"
        self._request("POST", f"{_API_PREFIX}/{_ACTION_PATHS[action]}", data=data)

    # ------------------------------------------------------------------
    # Download detail
    # ------------------------------------------------------------------

    def detail(self, hash: str) -> TorrentDetail:
        """Return tracker, peer and file detail for a torrent."""
        self._ensure_logged_in()
        trackers = self._fetch_trackers(hash)
        peers = self._fetch_peers(hash)
        files = self._fetch_files(hash)
        return TorrentDetail(trackers=trackers, peers=peers, files=files)

    def _fetch_trackers(self, hash: str) -> list[TrackerInfo]:
        """GET torrents/trackers?hash= and map to TrackerInfo."""
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/torrents/trackers",
            params={"hash": hash},
        )
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None
        if not isinstance(data, list):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        status_map = {2: "working", 3: "updating", 4: "error"}
        trackers = []
        for t in data:
            url = t.get("url", "")
            # Skip pseudo entries (DHT/PeX/LSD) whose url starts with `** [`
            if url.startswith("** ["):
                continue
            status_code = t.get("status", 0)
            trackers.append(
                TrackerInfo(
                    url=url,
                    tier=t.get("tier", 0),
                    status=status_map.get(status_code, "updating"),
                    message=t.get("msg", ""),
                )
            )
        return trackers

    def _fetch_peers(self, hash: str) -> list[PeerInfo]:
        """GET sync/torrentPeers?hash=&rid=0 and map to PeerInfo."""
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/sync/torrentPeers",
            params={"hash": hash, "rid": 0},
        )
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None
        if not isinstance(data, dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        peers_data = data.get("peers", {})
        if not isinstance(peers_data, dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        peers = []
        for key, p in peers_data.items():
            # key is "ip:port", build the ip field as "ip:port"
            ip_port = key
            client = p.get("client", "")
            progress = float(p.get("progress", 0))
            dl_speed = int(p.get("dl_speed", 0))
            up_speed = int(p.get("up_speed", 0))
            peers.append(
                PeerInfo(
                    ip=ip_port,
                    client=client,
                    progress=progress,
                    down_bps=dl_speed,
                    up_bps=up_speed,
                )
            )
        return peers

    def _fetch_files(self, hash: str) -> list[FileInfo]:
        """GET torrents/files?hash= and map to FileInfo."""
        resp = self._request(
            "GET",
            f"{_API_PREFIX}/torrents/files",
            params={"hash": hash},
        )
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None
        if not isinstance(data, list):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        # qBittorrent priority read map: 0→0, 1→4, 6→7, 7→7, else→4
        def _read_priority(qb_prio: int) -> int:
            return {0: 0, 1: 4, 6: 7, 7: 7}.get(qb_prio, 4)

        files = []
        for f in data:
            files.append(
                FileInfo(
                    index=int(f.get("index", 0)),
                    path=f.get("name", ""),
                    size=int(f.get("size", 0)),
                    progress=float(f.get("progress", 0)),
                    priority=_read_priority(int(f.get("priority", 0))),
                )
            )
        return files

    def set_file_priority(
        self, hash: str, index: int, priority: int
    ) -> None:
        """Set the priority for a single file in a torrent (0-7).

        qBittorrent only knows 0 (skip), 1 (normal), 6 (high), 7 (maximal).
        Write mapping: 0→0, 1-4→1, 5-6→6, 7→7.
        """
        self._ensure_logged_in()

        # Write priority map
        def _write_priority(app_prio: int) -> int:
            if not 0 <= app_prio <= 7:
                raise ValueError(
                    f"file priority must be between 0 and 7, got {app_prio}"
                )
            if app_prio == 0:
                return 0
            if 1 <= app_prio <= 4:
                return 1
            if 5 <= app_prio <= 6:
                return 6
            return 7

        mapped = _write_priority(priority)
        self._request(
            "POST",
            f"{_API_PREFIX}/torrents/filePrio",
            data={"hash": hash, "id": index, "priority": mapped},
        )
