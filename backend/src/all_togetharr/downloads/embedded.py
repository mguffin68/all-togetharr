"""Embedded torrent engine HTTP client.

Implements the :class:`DownloadClient` Protocol by talking to the
all-togetharr engine's REST API (``/engine/v1/*``).
"""

import base64
from typing import Any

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
from all_togetharr.engine.settings import EngineSettings


def _parse_status(data: dict[str, Any]) -> DownloadStatus:
    """Convert an engine API torrent dict to a DownloadStatus."""
    h = data.get("hash")
    if h is None:
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    raw_state = data.get("state")
    if raw_state is None:
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    try:
        state = DownloadState(raw_state)
    except ValueError:
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

    # Ratio: must be a number (int or float), not a bool; missing → None
    ratio_raw = data.get("ratio")
    if ratio_raw is None:
        ratio: float | None = None
    elif isinstance(ratio_raw, bool) or not isinstance(ratio_raw, int | float):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        ratio = float(ratio_raw)

    # Seeding seconds: must be an int (not bool); missing → None
    seeding_raw = data.get("seeding_seconds")
    if seeding_raw is None:
        seeding_seconds: int | None = None
    elif isinstance(seeding_raw, bool) or not isinstance(seeding_raw, int):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        seeding_seconds = seeding_raw

    # Inactive seconds: must be an int (not bool); missing → None
    inactive_raw = data.get("inactive_seconds")
    if inactive_raw is None:
        inactive_seconds: int | None = None
    elif isinstance(inactive_raw, bool) or not isinstance(inactive_raw, int):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        inactive_seconds = inactive_raw

    # Upload speed: must be an int (not bool); missing → None
    upload_raw = data.get("upload_bps")
    if upload_raw is None:
        upload_bps: int | None = None
    elif isinstance(upload_raw, bool) or not isinstance(upload_raw, int):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        upload_bps = upload_raw

    # Uploaded bytes: must be an int (not bool); missing → None
    uploaded_raw = data.get("uploaded_bytes")
    if uploaded_raw is None:
        uploaded_bytes: int | None = None
    elif isinstance(uploaded_raw, bool) or not isinstance(uploaded_raw, int):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        uploaded_bytes = uploaded_raw

    # Peer count: must be an int (not bool); missing → None
    peers_raw = data.get("num_peers")
    if peers_raw is None:
        num_peers: int | None = None
    elif isinstance(peers_raw, bool) or not isinstance(peers_raw, int):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        num_peers = peers_raw

    # Paused: must be a bool; missing → False, a non-bool is a broken response
    paused_raw = data.get("paused")
    if paused_raw is None:
        paused: bool = False
    elif not isinstance(paused_raw, bool):
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
    else:
        paused = paused_raw

    return DownloadStatus(
        hash=h,
        name=data.get("name", ""),
        state=state,
        raw_state=str(data.get("raw_state", raw_state)),
        progress=float(data.get("progress", 0)),
        size_bytes=int(data.get("size_bytes", 0)),
        downloaded_bytes=int(data.get("downloaded_bytes", 0)),
        eta_seconds=data.get("eta_seconds"),
        save_path=data.get("save_path", ""),
        content_path=data.get("content_path", ""),
        category=data.get("category", ""),
        speed_bps=data.get("speed_bps"),
        ratio=ratio,
        seeding_seconds=seeding_seconds,
        inactive_seconds=inactive_seconds,
        upload_bps=upload_bps,
        uploaded_bytes=uploaded_bytes,
        num_peers=num_peers,
        paused=paused,
    )


def _bad_response() -> DownloadClientError:
    return DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)


def _is_int(value: Any) -> bool:
    """True for an int that is not a bool (JSON has no int/bool overlap)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _detail_section(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Return one detail section, checked to be a list of objects."""
    items = data.get(key, [])
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise _bad_response()
    return items


def _parse_detail(data: dict[str, Any]) -> TorrentDetail:
    """Map an engine detail payload to a TorrentDetail.

    A payload with a missing key or a value of the wrong type is a broken
    engine response, so it raises BAD_RESPONSE rather than KeyError/TypeError.
    """
    trackers = []
    for t in _detail_section(data, "trackers"):
        url, tier, tracker_status = t.get("url"), t.get("tier"), t.get("status")
        message = t.get("message", "")
        if not (
            isinstance(url, str)
            and _is_int(tier)
            and isinstance(tracker_status, str)
            and isinstance(message, str)
        ):
            raise _bad_response()
        trackers.append(
            TrackerInfo(url=url, tier=tier, status=tracker_status, message=message)
        )

    peers = []
    for p in _detail_section(data, "peers"):
        ip, client, progress = p.get("ip"), p.get("client"), p.get("progress")
        down_bps, up_bps = p.get("down_bps"), p.get("up_bps")
        if not (
            isinstance(ip, str)
            and isinstance(client, str)
            and _is_number(progress)
            and _is_int(down_bps)
            and _is_int(up_bps)
        ):
            raise _bad_response()
        peers.append(
            PeerInfo(
                ip=ip,
                client=client,
                progress=float(progress),
                down_bps=down_bps,
                up_bps=up_bps,
            )
        )

    files = []
    for f in _detail_section(data, "files"):
        index, path = f.get("index"), f.get("path")
        size, progress, priority = f.get("size"), f.get("progress"), f.get("priority")
        if not (
            _is_int(index)
            and isinstance(path, str)
            and _is_int(size)
            and _is_number(progress)
            and _is_int(priority)
        ):
            raise _bad_response()
        files.append(
            FileInfo(
                index=index,
                path=path,
                size=size,
                progress=float(progress),
                priority=priority,
            )
        )

    return TorrentDetail(trackers=trackers, peers=peers, files=files)


class EmbeddedEngineClient:
    """Client for the embedded torrent engine API.

    Parameters
    ----------
    base_url:
        Engine base URL (e.g. ``http://engine:8080``).
    username:
        Ignored (kept for Protocol compatibility).
    password:
        The engine bearer token.
    transport:
        Optional ``httpx.BaseTransport`` for testing.
    """

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float | None = None,
    ) -> None:
        self._token = password
        self._client = httpx.Client(
            base_url=base_url,
            timeout=30 if timeout is None else timeout,
            transport=transport,
            follow_redirects=False,
        )

    # -- context manager ---------------------------------------------------

    def __enter__(self) -> "EmbeddedEngineClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # -- helpers -----------------------------------------------------------

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    # -- Protocol methods --------------------------------------------------

    def add(self, request: AddRequest) -> None:
        """Add a torrent via the engine API.

        A 409 (torrent already exists) is treated as success, matching the
        idempotent semantics of qBittorrent's ``"Fails."`` response.
        """
        body: dict[str, Any] = {
            "category": request.category,
            "tag": request.tag,
        }
        if request.magnet is not None:
            body["magnet"] = request.magnet
        elif request.url is not None:
            body["url"] = request.url
        elif request.torrent_bytes is not None:
            body["torrent_b64"] = base64.b64encode(
                request.torrent_bytes
            ).decode("ascii")

        headers = self._auth_headers()

        try:
            resp = self._client.post(
                "/engine/v1/torrents", json=body, headers=headers
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 409:
            return  # Idempotent success
        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code not in (200, 201, 204):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        """Return the first torrent with the given tag, or None."""
        headers = self._auth_headers()
        try:
            resp = self._client.get(
                "/engine/v1/torrents",
                params={"tag": tag},
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        if not isinstance(data, dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        items = data.get("items", [])
        if not items:
            return None
        if not isinstance(items, list) or not isinstance(items[0], dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        return _parse_status(items[0])

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        """Remove a torrent by hash. A 404 (already gone) is fine."""
        headers = self._auth_headers()
        try:
            resp = self._client.delete(
                f"/engine/v1/torrents/{hash}",
                params={"delete_files": delete_files},
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 404:
            return  # Already gone
        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code not in (200, 204):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

    def version(self) -> str:
        """Return the engine version string."""
        headers = self._auth_headers()
        try:
            resp = self._client.get("/engine/v1/version", headers=headers)
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        if not isinstance(data, dict) or data.get("version") is None:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        return data["version"]

    def ensure_category(self, name: str) -> None:
        """Ensure the download category exists."""
        headers = self._auth_headers()
        try:
            resp = self._client.put(
                f"/engine/v1/categories/{name}",
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code not in (200, 204):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

    def action(self, hash: str, action: str) -> None:
        """Execute an action on a torrent via the engine API."""
        if action not in DOWNLOAD_ACTIONS:
            raise ValueError(f"Unknown action: {action}")

        headers = self._auth_headers()
        try:
            resp = self._client.post(
                f"/engine/v1/torrents/{hash}/actions",
                json={"action": action},
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 204:
            return
        if resp.status_code == 404:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

    def detail(self, hash: str) -> TorrentDetail:
        """Return tracker, peer and file detail for a torrent."""
        headers = self._auth_headers()
        try:
            resp = self._client.get(
                f"/engine/v1/torrents/{hash}/detail",
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 404:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code == 422:
            # The engine may include a reason in the 422 body.
            detail_msg = None
            try:
                body = resp.json()
                if isinstance(body, dict) and "detail" in body:
                    detail_msg = body["detail"]
            except (ValueError, TypeError):
                pass
            raise DownloadClientError(
                DownloadClientErrorKind.REJECTED, detail=detail_msg
            )
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        if not isinstance(data, dict):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        return _parse_detail(data)

    def set_file_priority(
        self, hash: str, index: int, priority: int
    ) -> None:
        """Set the priority for a single file in a torrent (0-7)."""
        headers = self._auth_headers()
        try:
            resp = self._client.put(
                f"/engine/v1/torrents/{hash}/files/{index}/priority",
                json={"priority": priority},
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code == 401:
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 404:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code == 422:
            detail_msg = None
            try:
                body = resp.json()
                if isinstance(body, dict) and "detail" in body:
                    detail_msg = body["detail"]
            except (ValueError, TypeError):
                pass
            raise DownloadClientError(
                DownloadClientErrorKind.REJECTED, detail=detail_msg
            )
        if resp.status_code not in (200, 204):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

    # -- Engine settings ---------------------------------------------------

    def get_engine_settings(self) -> EngineSettings:
        """Return the engine's current settings."""
        headers = self._auth_headers()
        try:
            resp = self._client.get(
                "/engine/v1/settings",
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        # 403 means the token was accepted but does not carry the admin
        # scope the settings routes need; that is still an auth failure.
        if resp.status_code in (401, 403):
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        try:
            return EngineSettings.model_validate(data)
        except Exception:
            raise DownloadClientError(
                DownloadClientErrorKind.BAD_RESPONSE
            ) from None

    def get_engine_status(self) -> bool:
        """Return True when the engine was built with a different pex.

        PeX can only be set at session construction time, so a saved pex that
        differs from the running session's means an engine restart is
        required for it to take effect.
        """
        headers = self._auth_headers()
        try:
            resp = self._client.get(
                "/engine/v1/status",
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code in (401, 403):
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        if not isinstance(data, dict) or not isinstance(
            data.get("restart_required"), bool
        ):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)
        return data["restart_required"]

    def put_engine_settings(self, settings: EngineSettings) -> EngineSettings:
        """Save settings and return what the engine stored."""
        headers = self._auth_headers()
        try:
            resp = self._client.put(
                "/engine/v1/settings",
                json=settings.model_dump(),
                headers=headers,
            )
        except httpx.HTTPError:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE) from None

        if resp.status_code in (401, 403):
            raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
        if resp.status_code == 422:
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        if resp.status_code != 200:
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE)

        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise DownloadClientError(DownloadClientErrorKind.BAD_RESPONSE) from None

        try:
            return EngineSettings.model_validate(data)
        except Exception:
            raise DownloadClientError(
                DownloadClientErrorKind.BAD_RESPONSE
            ) from None
