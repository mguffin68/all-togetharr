"""Download client interface and shared types."""

import uuid
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, runtime_checkable


class DownloadState(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    PAUSED = "paused"
    STALLED = "stalled"
    ERROR = "error"
    FAILED = "failed"


@dataclass(frozen=True, kw_only=True)
class AddRequest:
    url: str | None = None
    magnet: str | None = None
    torrent_bytes: bytes | None = None
    category: str
    tag: str

    def __post_init__(self) -> None:
        sources = sum(1 for v in (self.url, self.magnet, self.torrent_bytes) if v is not None)
        if sources != 1:
            raise ValueError("Exactly one of url, magnet, or torrent_bytes must be set")


@dataclass(frozen=True)
class DownloadStatus:
    hash: str
    name: str
    state: DownloadState
    raw_state: str
    progress: float
    size_bytes: int
    downloaded_bytes: int
    eta_seconds: int | None
    save_path: str
    content_path: str
    category: str
    speed_bps: int | None = None
    ratio: float | None = None
    seeding_seconds: int | None = None
    inactive_seconds: int | None = None
    upload_bps: int | None = None
    uploaded_bytes: int | None = None
    num_peers: int | None = None
    paused: bool = False


DOWNLOAD_ACTIONS = (
    "pause",
    "resume",
    "force_start",
    "recheck",
    "reannounce",
    "queue_top",
    "queue_up",
    "queue_down",
    "queue_bottom",
)


# ---------------------------------------------------------------------------
# Download detail dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True, kw_only=True)
class TrackerInfo:
    url: str
    tier: int
    status: str  # "working" | "error" | "updating"
    message: str = ""


@dataclass(frozen=True, kw_only=True)
class PeerInfo:
    ip: str
    client: str
    progress: float
    down_bps: int
    up_bps: int


@dataclass(frozen=True, kw_only=True)
class FileInfo:
    index: int
    path: str
    size: int
    progress: float
    priority: int  # 0=skip, 1=low, 4=normal, 7=high


@dataclass(frozen=True, kw_only=True)
class TorrentDetail:
    trackers: list[TrackerInfo]
    peers: list[PeerInfo]
    files: list[FileInfo]


@runtime_checkable
class DownloadClient(Protocol):
    def add(self, request: AddRequest) -> None: ...
    def get_by_tag(self, tag: str) -> DownloadStatus | None: ...
    def remove(self, hash: str, *, delete_files: bool = False) -> None: ...
    def action(self, hash: str, action: str) -> None: ...
    def version(self) -> str: ...
    def ensure_category(self, name: str) -> None: ...
    def detail(self, hash: str) -> TorrentDetail: ...
    def set_file_priority(self, hash: str, index: int, priority: int) -> None: ...


def new_grab_tag() -> str:
    return "at-" + uuid.uuid4().hex


class DownloadClientErrorKind(StrEnum):
    UNAUTHORIZED = "unauthorized"
    UNREACHABLE = "unreachable"
    REJECTED = "rejected"
    BAD_RESPONSE = "bad_response"


_ERROR_MESSAGES = {
    DownloadClientErrorKind.UNAUTHORIZED: "Download client authentication failed",
    DownloadClientErrorKind.UNREACHABLE: "Download client is unreachable",
    DownloadClientErrorKind.REJECTED: "Download client rejected the request",
    DownloadClientErrorKind.BAD_RESPONSE: "Download client returned an unexpected response",
}


class DownloadClientError(Exception):
    """A download client failure.

    ``kind`` is the short machine-readable category. ``detail`` is an optional
    human-readable sentence (or two) that explains what happened; it never
    carries a password, session cookie or request body.
    """

    def __init__(
        self,
        kind: DownloadClientErrorKind,
        detail: str | None = None,
    ) -> None:
        super().__init__(_ERROR_MESSAGES[kind])
        self.kind = kind
        self.detail = detail
