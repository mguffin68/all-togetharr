"""Structured JSON logging, request logging middleware and in-app ring buffer."""

import json
import logging
import re
import sys
import time
from collections import deque
from datetime import UTC, datetime
from threading import Lock

from all_togetharr.platform.settings import Settings

_STANDARDS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", None, None)).keys()) | {
    "message",
    "asctime",
    "color_message",
}

logger = logging.getLogger("all_togetharr.request")

_EXCEPTION_FORMATTER = logging.Formatter()

_SECRET_PATTERNS = [
    re.compile(r"(?i)(apikey=)([^\s&\"]+)"),
    re.compile(r"(?i)(api_key=)([^\s&\"]+)"),
    re.compile(r"(?i)(['\"]apikey['\"]\s*:\s*['\"])([^'\"]*)(['\"])"),
    re.compile(r"(?i)(['\"]api_key['\"]\s*:\s*['\"])([^'\"]*)(['\"])"),
    re.compile(r"(?i)(apikey%3D)([^\s&\"]+)"),
    re.compile(r"(?i)(X-Api-Key:\s*)([^\s]+)"),
    re.compile(r"(?i)(Authorization:\s*(?:Bearer|Basic|Digest)?\s+)(\S+(?:\s+\S+)*)"),
    re.compile(r"(?i)(token=)([^\s&\"]+)"),
    re.compile(r"(?i)(password=)([^\s&\"]+)"),
    re.compile(r"(?i)([?&](?:passkey|rsskey|authkey|torrent_pass|auth|key)=)([^\s&\"#]+)"),
]

_COMPONENT_PREFIXES = [
    ("all_togetharr.indexers", "indexers"),
    ("all_togetharr.downloads", "downloads"),
    ("all_togetharr.catalog", "catalog"),
    ("all_togetharr.metadata", "catalog"),
    ("all_togetharr.media_server", "media_server"),
    ("all_togetharr.notifications", "notifications"),
    ("all_togetharr.importer", "importer"),
    ("all_togetharr.decisions", "decisions"),
    ("all_togetharr.requests", "requests"),
]

_COMPONENT_NAMES = sorted(
    [
        "indexers",
        "downloads",
        "catalog",
        "media_server",
        "notifications",
        "importer",
        "decisions",
        "requests",
        "http",
        "server",
        "other",
    ]
)


def redact(text: str) -> str:
    """Redact common secret patterns from a log message or exception string."""
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(lambda match: f"{match.group(1)}REDACTED", text)
    return text


# ``redact`` only knows tracker keys in their URL query form (a leading
# ``?``/``&``). A Torznab body snippet or a free-text detail can carry the same
# key bare (``passkey=abc``), so indexer error text is cleaned with the helper
# below instead of widening ``redact`` for every log consumer.
_BARE_TRACKER_SECRET = re.compile(
    r"(?i)\b(passkey|rsskey|authkey|torrent_pass|cookie)"
    r"(=|[\"']\s*:\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s&\"',}]+)"
)


def redact_tracker_keys(text: str) -> str:
    """Redact query-string and bare tracker keys from indexer error text."""
    return _BARE_TRACKER_SECRET.sub(r"\1\2REDACTED", redact(text))


def _component_for_logger(name: str) -> str:
    if name == "all_togetharr.request" or name.startswith("all_togetharr.request."):
        return "http"
    for prefix, component in _COMPONENT_PREFIXES:
        if name == prefix or name.startswith(f"{prefix}."):
            return component
    if name.startswith(("uvicorn", "httpx", "httpcore")):
        return "server"
    return "other"


class _JSONFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        obj: dict = {}
        for k, v in record.__dict__.items():
            if k not in _STANDARDS:
                obj[k] = v
        obj["time"] = datetime.fromtimestamp(record.created, UTC).isoformat()
        obj["level"] = record.levelname
        obj["logger"] = record.name
        obj["message"] = record.getMessage()
        if record.exc_info and record.exc_info[0] is not None:
            obj["exception"] = self.formatException(record.exc_info)
        return json.dumps(obj, default=str)


class RingBufferHandler(logging.Handler):
    """Thread-safe in-memory ring buffer for recent log records."""

    def __init__(self, capacity: int = 2000) -> None:
        super().__init__()
        self._lock = Lock()
        self._records: deque[dict] = deque(maxlen=capacity)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = record.getMessage()
            exc_text = ""
            if record.exc_info and record.exc_info[0] is not None:
                exc_text = _EXCEPTION_FORMATTER.formatException(record.exc_info)
            entry = {
                "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "logger": record.name,
                "component": _component_for_logger(record.name),
                "message": redact(message),
                "exception": redact(exc_text),
            }
            with self._lock:
                self._records.append(entry)
        except Exception:
            self.handleError(record)

    def records(self) -> list[dict]:
        with self._lock:
            return list(self._records)

    def clear(self) -> None:
        with self._lock:
            self._records.clear()

    @property
    def capacity(self) -> int:
        return self._records.maxlen  # type: ignore[return-value]

    @property
    def components(self) -> list[str]:
        return list(_COMPONENT_NAMES)


_ring_handler = RingBufferHandler()


def get_log_buffer() -> RingBufferHandler:
    """Return the global ring-buffer log handler."""
    return _ring_handler


def configure_logging(settings: Settings) -> None:
    """Configure the root logger with a JSON handler on stdout and a ring buffer."""
    root = logging.getLogger()
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(_JSONFormatter())
    root.handlers[:] = [stream_handler, _ring_handler]
    root.setLevel(settings.log_level)

    for name in ("uvicorn", "uvicorn.error"):
        lg = logging.getLogger(name)
        lg.handlers = []
        lg.propagate = True

    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False

    httpx = logging.getLogger("httpx")
    httpx.propagate = True
    httpx.setLevel(logging.WARNING)

    httpcore = logging.getLogger("httpcore")
    httpcore.propagate = True
    httpcore.setLevel(logging.WARNING)


class RequestLoggingMiddleware:
    """ASGI middleware that logs method, path, status and duration."""

    def __init__(self, app):
        self._app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        method = scope["method"]
        path = scope["path"]
        start = time.perf_counter()
        status = 500

        async def _send(message):
            if message["type"] == "http.response.start":
                nonlocal status
                status = message["status"]
            await send(message)

        try:
            await self._app(scope, receive, _send)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            extra = {"method": method, "path": path, "status": status, "duration_ms": duration_ms}
            if path == "/api/health":
                logger.debug("request complete", extra=extra)
            else:
                logger.info("request complete", extra=extra)
