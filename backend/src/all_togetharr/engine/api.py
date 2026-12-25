"""FastAPI application for the embedded torrent engine."""

from __future__ import annotations

import base64
import logging
import re
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Any

import httpx
import libtorrent as lt

from all_togetharr import __version__
from all_togetharr.downloads.client import DownloadState
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import ACTIONS, DuplicateTorrentError, EngineSession
from all_togetharr.engine.settings import EngineSettings

logger = logging.getLogger("all_togetharr.engine")

_TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

MAX_TORRENT_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5


def hmac_compare(a: str, b: str) -> bool:
    """Constant-time string comparison."""
    import hmac

    return hmac.compare_digest(a, b)


def _make_session(config: EngineConfig) -> EngineSession:
    """Create an EngineSession from config."""
    return EngineSession(
        state_dir=config.state_dir,
        download_dir=config.download_dir,
        listen_interfaces=config.listen_interfaces,
    )


def create_engine_app(
    config: EngineConfig,
    *,
    session_factory: Callable[[EngineConfig], EngineSession] | None = None,
    http_transport: httpx.Transport | None = None,
) -> Any:
    """Build the FastAPI application."""
    from fastapi import Depends, FastAPI, Header, Query, Response

    if session_factory is None:
        session_factory = _make_session

    session = session_factory(config)
    transport = http_transport or httpx.HTTPTransport()

    # ------------------------------------------------------------------
    # Lifespan
    # ------------------------------------------------------------------

    @asynccontextmanager
    async def _lifespan(app_obj: FastAPI):
        session.start()
        yield
        session.shutdown()

    app = FastAPI(
        title="All-Togetharr Engine",
        lifespan=_lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.engine = session

    # ------------------------------------------------------------------
    # Auth
    # ------------------------------------------------------------------

    class _Unauthorized(Exception):
        pass

    class _UrlFetchError(ValueError):
        """Raised when a URL-based torrent add fails to fetch."""

    def _get_token(authorization: str | None = Header(None)) -> None:
        if authorization is None:
            raise _Unauthorized()
        if not authorization.startswith("Bearer "):
            raise _Unauthorized()
        token = authorization[7:]
        if not hmac_compare(token, config.token):
            raise _Unauthorized()

    def _handle_unauthorized(request: Any, exc: _Unauthorized) -> Response:
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})

    app.add_exception_handler(_Unauthorized, _handle_unauthorized)

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------

    @app.get("/engine/v1/health")
    async def health():
        return {"status": "ok"}

    @app.get("/engine/v1/version")
    async def version(_auth: None = Depends(_get_token)):
        return {
            "version": f"all-togetharr-engine/{__version__} libtorrent/{lt.__version__}"
        }

    @app.get("/engine/v1/settings")
    async def get_engine_settings(
        _auth: None = Depends(_get_token),
    ):
        settings = session.get_engine_settings()
        return settings.model_dump()

    @app.put("/engine/v1/settings")
    async def put_engine_settings(
        body: EngineSettings,
        _auth: None = Depends(_get_token),
    ):
        settings = session.update_engine_settings(body)
        return settings.model_dump()

    @app.get("/engine/v1/status")
    async def get_engine_status(
        _auth: None = Depends(_get_token),
    ):
        # PeX can only be set at session construction time, so a saved pex
        # that differs from the running session's requires an engine restart.
        return {"restart_required": session.get_engine_status()}

    @app.post("/engine/v1/torrents", status_code=201)
    async def add_torrent(
        body: dict[str, Any],
        _auth: None = Depends(_get_token),
    ):
        # Exactly one source
        sources = {
            k: v for k, v in body.items()
            if k in ("magnet", "url", "torrent_b64") and v is not None
        }
        if len(sources) != 1:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": "Exactly one of magnet, url, or torrent_b64 must be set"},
            )

        # Validate category and tag
        category = body.get("category")
        tag = body.get("tag")
        if not category or not _TAG_RE.match(str(category)):
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"Invalid category: {category!r}"},
            )
        if not tag or not _TAG_RE.match(str(tag)):
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"Invalid tag: {tag!r}"},
            )

        try:
            if "magnet" in sources:
                h = session.add(magnet=str(sources["magnet"]), category=category, tag=tag)
            elif "torrent_b64" in sources:
                torrent_bytes = base64.b64decode(str(sources["torrent_b64"]))
                h = session.add(torrent_bytes=torrent_bytes, category=category, tag=tag)
            else:
                url = str(sources["url"])
                if not url.startswith(("http://", "https://")):
                    from fastapi.responses import JSONResponse
                    return JSONResponse(
                        status_code=422,
                        content={"detail": f"URL must be http or https: {url!r}"},
                    )
                h = _add_from_url(url, category, tag, session, transport)
        except _UrlFetchError:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=502,
                content={"detail": "Could not fetch the torrent URL"},
            )
        except DuplicateTorrentError:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=409, content={"detail": "Torrent already added"})
        except ValueError as exc:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=422, content={"detail": str(exc)})

        return {"hash": h}

    def _read_limited(resp: httpx.Response) -> bytes:
        """Stream *resp*, raising if the body exceeds MAX_TORRENT_BYTES."""
        size = 0
        chunks: list[bytes] = []
        for chunk in resp.iter_bytes():
            size += len(chunk)
            if size > MAX_TORRENT_BYTES:
                raise _UrlFetchError("Torrent file too large")
            chunks.append(chunk)
        return b"".join(chunks)

    def _fetch_url_torrent(url: str, tr: httpx.Transport) -> tuple[str, bytes] | tuple[str, str]:
        """Fetch a .torrent from *url*, following redirects manually.

        Returns ``("bytes", body)`` for a 200 response, or
        ``("magnet", magnet_uri)`` for a redirect to a magnet link.
        Any fetch failure raises :class:`_UrlFetchError`.
        """
        with httpx.Client(timeout=30, follow_redirects=False, transport=tr) as client:
            current_url = url
            redirect_count = 0
            while True:
                try:
                    with client.stream("GET", current_url) as resp:
                        if resp.status_code in (301, 302, 303, 307, 308):
                            redirect_count += 1
                            if redirect_count > MAX_REDIRECTS:
                                raise _UrlFetchError("Too many redirects")
                            location = resp.headers.get("location") or ""
                            if location.startswith("magnet:"):
                                return ("magnet", location)
                            if not location.startswith(("http://", "https://")):
                                raise _UrlFetchError("Unsupported redirect target")
                            current_url = location
                            continue
                        if resp.status_code != 200:
                            raise _UrlFetchError("Non-200 status")
                        return ("bytes", _read_limited(resp))
                except _UrlFetchError:
                    raise
                except Exception:
                    raise _UrlFetchError("Could not fetch the torrent URL") from None

    def _add_from_url(
        url: str,
        category: str,
        tag: str,
        sess: EngineSession,
        tr: httpx.Transport,
    ) -> str:
        """Fetch a torrent from a URL and add it to the session."""
        kind, payload = _fetch_url_torrent(url, tr)
        if kind == "magnet":
            return sess.add(magnet=payload, category=category, tag=tag)
        return sess.add(torrent_bytes=payload, category=category, tag=tag)

    @app.get("/engine/v1/torrents")
    async def list_torrents(
        tag: str | None = Query(None),
        _auth: None = Depends(_get_token),
    ):
        statuses = session.list()
        if tag:
            meta = session._meta
            statuses = [
                st for st in statuses
                if meta.get(st.hash, {}).get("tag") == tag
            ]
        # One handle scan for all positions, not one scan per item.
        positions = session.queue_positions()
        items = [
            _status_to_dict(st, queue_position=positions.get(st.hash))
            for st in statuses
        ]
        return {"items": items}

    @app.get("/engine/v1/torrents/{hash}")
    async def get_torrent(
        hash: str,
        _auth: None = Depends(_get_token),
    ):
        st = session.status(hash)
        if st is None:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        qp = session.queue_position(hash)
        return _status_to_dict(st, queue_position=qp)

    @app.delete("/engine/v1/torrents/{hash}")
    async def delete_torrent(
        hash: str,
        delete_files: bool = Query(False),
        _auth: None = Depends(_get_token),
    ):
        if not session.remove(hash, delete_files=delete_files):
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        return Response(status_code=204)

    @app.put("/engine/v1/categories/{name}")
    async def create_category(
        name: str,
        _auth: None = Depends(_get_token),
    ):
        if not _TAG_RE.match(name):
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"Invalid category name: {name!r}"},
            )
        session.ensure_category(name)
        return Response(status_code=204)

    @app.post("/engine/v1/torrents/pause-all")
    async def pause_all_torrents(_auth: None = Depends(_get_token)):
        session.pause_all()
        return Response(status_code=204)

    @app.post("/engine/v1/torrents/resume-all")
    async def resume_all_torrents(_auth: None = Depends(_get_token)):
        session.resume_all()
        return Response(status_code=204)

    @app.post("/engine/v1/torrents/{hash}/actions")
    async def torrent_action(
        hash: str,
        body: dict[str, Any],
        _auth: None = Depends(_get_token),
    ):
        action = body.get("action")
        if action not in ACTIONS:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"Unknown action: {action!r}"},
            )
        success = session.action(hash, action)
        if not success:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=404,
                content={"detail": "Torrent not found"},
            )
        return Response(status_code=204)

    @app.get("/engine/v1/torrents/{hash}/detail")
    async def torrent_detail(
        hash: str,
        _auth: None = Depends(_get_token),
    ):
        d = session.detail(hash)
        if d is None:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        return d

    @app.put(
        "/engine/v1/torrents/{hash}/files/{index}/priority",
        status_code=204,
    )
    async def set_file_priority(
        hash: str,
        index: int,
        body: dict[str, Any],
        _auth: None = Depends(_get_token),
    ):
        # Validate index is non-negative
        if index < 0:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"File index must be >= 0, got {index}"},
            )
        # Validate priority (bool is an int subclass: reject it explicitly)
        prio_raw = body.get("priority")
        if prio_raw is None or isinstance(prio_raw, bool) or not isinstance(prio_raw, int):
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"priority must be an integer, got {prio_raw!r}"},
            )
        if prio_raw < 0 or prio_raw > 7:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": f"Priority must be 0..7, got {prio_raw}"},
            )
        try:
            result = session.set_file_priority(hash, index, prio_raw)
        except ValueError as exc:
            from fastapi.responses import JSONResponse
            return JSONResponse(
                status_code=422,
                content={"detail": str(exc)},
            )
        if not result:
            from fastapi.responses import JSONResponse
            return JSONResponse(status_code=404, content={"detail": "Not found"})
        return Response(status_code=204)

    return app


def _status_to_dict(st: Any, queue_position: int | None = None) -> dict[str, Any]:
    """Convert a DownloadStatus to a dict for JSON serialization."""
    result = {
        "hash": st.hash,
        "name": st.name,
        "state": st.state.value if isinstance(st.state, DownloadState) else str(st.state),
        "raw_state": st.raw_state,
        "progress": st.progress,
        "size_bytes": st.size_bytes,
        "downloaded_bytes": st.downloaded_bytes,
        "eta_seconds": st.eta_seconds,
        "speed_bps": st.speed_bps,
        "save_path": st.save_path,
        "content_path": st.content_path,
        "category": st.category,
        "ratio": st.ratio,
        "seeding_seconds": st.seeding_seconds,
        "inactive_seconds": st.inactive_seconds,
        "upload_bps": st.upload_bps,
        "uploaded_bytes": st.uploaded_bytes,
        "num_peers": st.num_peers,
        "paused": st.paused,
        # Always present: None when the torrent is not queued (seeding or
        # finished) or unknown, per the engine API contract.
        "queue_position": queue_position,
    }
    return result
