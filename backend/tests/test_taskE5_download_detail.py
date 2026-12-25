"""Tests for download detail: client.detail(), client.set_file_priority(),
and the GET /detail / PUT /files/{index} routes.

Covers:
- Engine client detail mapping, priority PUT path/body/auth, 404/422/500
- qBittorrent client: 3 GETs, pseudo tracker skip, status codes, priority
  read map, filePrio form data for 0/3/5/7, 403 re-login retry on detail
- Routes: detail 200 both kinds, 404/409/502, PUT 204/422/403, hash backfill
"""

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from all_togetharr.catalog.models import Title
from all_togetharr.downloads.client import (
    AddRequest,
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
    FileInfo,
    PeerInfo,
    TorrentDetail,
    TrackerInfo,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.routes import (
    FilePriorityBody,
    get_embedded_factory,
    get_qbittorrent_factory,
)
from all_togetharr.main import create_app
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings import Settings

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASSWORD = "correct horse battery"

QB = "qbittorrent"
ENGINE = "embedded"


def _login_as(test_client, role, name="Admin"):
    with test_client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = test_client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as(client, Role.ADMIN, name="AdminE5")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


@pytest.fixture(autouse=True)
def _clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


class _RecordingTransport(httpx.BaseTransport):
    """Transport that records every request and answers from a handler."""

    def __init__(self, handler: Any = None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._handler is None:
            return httpx.Response(200, text="Ok.")
        return self._handler(request)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]

    def bodies(self) -> list[str]:
        return [request.content.decode("utf-8") for request in self.requests]

    def last_json(self) -> Any:
        return json.loads(self.requests[-1].content.decode("utf-8"))


class _RecordingClient:
    """A DownloadClient stand-in that records the calls the route makes."""

    def __init__(
        self,
        *,
        by_tag: DownloadStatus | None = None,
        error: DownloadClientError | None = None,
        by_tag_error: DownloadClientError | None = None,
        detail_error: DownloadClientError | None = None,
        priority_error: DownloadClientError | None = None,
        detail: TorrentDetail | None = None,
    ) -> None:
        self.actions: list[tuple[str, str]] = []
        self.tag_lookups: list[str] = []
        self.added: list[AddRequest] = []
        self.closed = False
        self._by_tag = by_tag
        self._error = error
        self._by_tag_error = by_tag_error
        self._detail_error = detail_error
        self._priority_error = priority_error
        self._detail = detail
        self.details_called: list[str] = []
        self.priority_calls: list[tuple[str, int, int]] = []

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def add(self, request: AddRequest) -> None:
        self.added.append(request)

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        self.tag_lookups.append(tag)
        if self._by_tag_error is not None:
            raise self._by_tag_error
        return self._by_tag

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        raise NotImplementedError

    def action(self, hash: str, action: str) -> None:
        if self._error is not None:
            raise self._error
        self.actions.append((hash, action))

    def version(self) -> str:
        return "1.0"

    def ensure_category(self, name: str) -> None:
        return None

    def detail(self, hash: str) -> TorrentDetail:
        self.details_called.append(hash)
        if self._detail_error is not None:
            raise self._detail_error
        if self._detail is not None:
            return self._detail
        return TorrentDetail(
            trackers=[],
            peers=[],
            files=[
                FileInfo(index=0, path="file.mkv", size=1024, progress=0.5, priority=4),
            ],
        )

    def set_file_priority(self, hash: str, index: int, priority: int) -> None:
        self.priority_calls.append((hash, index, priority))
        if self._priority_error is not None:
            raise self._priority_error


class _StubPeerCountries:
    """Stand-in for PeerCountryLookup: returns a code per address, records calls."""

    def __init__(self, codes: dict[str, str | None]) -> None:
        self.codes = codes
        self.calls: list[str] = []

    def country(self, address: str) -> str | None:
        self.calls.append(address)
        return self.codes.get(address)


def _status(hash: str) -> DownloadStatus:
    return DownloadStatus(
        hash=hash,
        name="test.release",
        state="downloading",
        raw_state="downloading",
        progress=0.5,
        size_bytes=1024,
        downloaded_bytes=512,
        eta_seconds=60,
        save_path="/downloads",
        content_path="/downloads/test.release",
        category="all-togetharr",
    )


def _make_download(
    db,
    *,
    download_id: int = 1,
    state: str = "downloading",
    client_hash: str | None = "abcd1234",
    client_kind: str = QB,
    client_tag: str | None = None,
    imported_at: datetime | None = None,
    seeding_done_at: datetime | None = None,
):
    """Create a minimal Download row (and its Title) in the DB."""
    title = db.get(Title, download_id)
    if title is None:
        title = Title(
            id=download_id,
            name=f"Test Movie {download_id}",
            year=2024,
            type="movie",
            status="downloading",
            tmdb_id=10000 + download_id,
        )
        db.add(title)
        db.flush()
    download = Download(
        id=download_id,
        title_id=download_id,
        client_kind=client_kind,
        client_tag=client_tag or f"at-test-{download_id}",
        client_hash=client_hash,
        release_name=f"test.release.{download_id}",
        indexer_id=1,
        indexer_name="test",
        quality="1080p",
        size_bytes=1024 * 1024 * 500,
        score=0,
        format_score=0,
        accepted=True,
        rejections=[],
        manual_override=False,
        state=state,
        progress=0.5,
        imported_at=imported_at,
        seeding_done_at=seeding_done_at,
    )
    db.add(download)
    db.commit()
    db.refresh(download)
    return download


def _save_client_config(test_client, kind=QB, password=None):
    """Save a download client config through the admin API."""
    if password is None:
        password = "pass" if kind == QB else "engine-token"
    response = test_client.put(
        "/api/v1/download-client",
        json={
            "base_url": f"http://{kind}:8080",
            "kind": kind,
            "username": "admin" if kind == QB else "",
            "password": password,
        },
    )
    assert response.status_code == 200
    return password


def _login_ok(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/auth/login"):
        return httpx.Response(200, text="Ok.")
    return httpx.Response(200, text="Ok.")


# ===========================================================================
# 1. Engine client — detail
# ===========================================================================

ENGINE_TOKEN = "super-secret-engine-token"


class TestEngineDetail:
    """Engine client detail: GET path, body mapping, auth header."""

    def _make_client(self, transport) -> EmbeddedEngineClient:
        return EmbeddedEngineClient(
            "http://engine:8080", "user", ENGINE_TOKEN, transport=transport,
        )

    def test_detail_gets_correct_path(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json={
            "trackers": [], "peers": [], "files": [],
        }))
        client = self._make_client(transport)
        client.detail("abcd1234")
        assert transport.paths() == ["/engine/v1/torrents/abcd1234/detail"]
        client.close()

    def test_detail_sends_auth_header(self):
        transport = _RecordingTransport(lambda request: httpx.Response(200, json={
            "trackers": [], "peers": [], "files": [],
        }))
        client = self._make_client(transport)
        client.detail("abcd1234")
        assert transport.requests[-1].headers["authorization"] == (
            f"Bearer {ENGINE_TOKEN}"
        )
        client.close()

    def test_detail_maps_trackers_peers_files(self):
        resp_json = {
            "trackers": [
                {"url": "http://t.example/announce",
                 "tier": 0, "status": "working", "message": "ok"},
            ],
            "peers": [
                {"ip": "1.2.3.4:51413", "client": "qBittorrent",
                 "progress": 0.42, "down_bps": 123456, "up_bps": 0},
            ],
            "files": [
                {"index": 0, "path": "Movie.mkv",
                 "size": 1048576, "progress": 0.5, "priority": 4},
            ],
        }
        transport = _RecordingTransport(lambda request: httpx.Response(200, json=resp_json))
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        assert len(detail.trackers) == 1
        assert detail.trackers[0].url == "http://t.example/announce"
        assert detail.trackers[0].tier == 0
        assert detail.trackers[0].status == "working"
        assert detail.trackers[0].message == "ok"
        assert len(detail.peers) == 1
        assert detail.peers[0].ip == "1.2.3.4:51413"
        assert detail.peers[0].down_bps == 123456
        assert len(detail.files) == 1
        assert detail.files[0].index == 0
        assert detail.files[0].size == 1048576
        assert detail.files[0].priority == 4
        client.close()

    def test_detail_404_is_rejected(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(404))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.detail("abcd1234")
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_detail_422_is_rejected_with_detail(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(422, json={"detail": "No metadata yet"})
        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.detail("abcd1234")
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        assert exc_info.value.detail == "No metadata yet"
        client.close()

    def test_detail_500_is_bad_response(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(500))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.detail("abcd1234")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    @pytest.mark.parametrize(
        "payload",
        [
            # missing key in a tracker
            {"trackers": [{"tier": 0, "status": "working"}]},
            # missing key in a peer
            {"peers": [{"ip": "1.2.3.4:1", "client": "qB", "progress": 0.5}]},
            # missing key in a file
            {"files": [{"index": 0, "path": "Movie.mkv", "size": 1}]},
            # wrong section type (object instead of list)
            {"trackers": {"url": "http://t.example/announce"}},
            # wrong value type: progress is not a number
            {"files": [{"index": 0, "path": "m.mkv", "size": 1,
                         "progress": "half", "priority": 4}]},
            # wrong value type: tier is not an int
            {"trackers": [{"url": "http://t/announce", "tier": "first",
                            "status": "working"}]},
        ],
    )
    def test_malformed_payload_is_bad_response(self, payload):
        """A broken engine payload raises BAD_RESPONSE, not KeyError/TypeError."""
        body = {"trackers": [], "peers": [], "files": [], **payload}
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(200, json=body))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.detail("abcd1234")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()


# ===========================================================================
# 2. Engine client — set_file_priority
# ===========================================================================

class TestEngineSetFilePriority:
    """Engine client set_file_priority: PUT path, body, auth, error mapping."""

    def _make_client(self, transport) -> EmbeddedEngineClient:
        return EmbeddedEngineClient(
            "http://engine:8080", "user", ENGINE_TOKEN, transport=transport,
        )

    def test_put_correct_path_and_body(self):
        transport = _RecordingTransport(lambda request: httpx.Response(204))
        client = self._make_client(transport)
        client.set_file_priority("abcd1234", 0, 7)
        assert transport.requests[-1].method == "PUT"
        assert transport.paths() == ["/engine/v1/torrents/abcd1234/files/0/priority"]
        assert transport.last_json() == {"priority": 7}
        client.close()

    def test_put_sends_auth_header(self):
        transport = _RecordingTransport(lambda request: httpx.Response(204))
        client = self._make_client(transport)
        client.set_file_priority("abcd1234", 1, 4)
        assert transport.requests[-1].headers["authorization"] == (
            f"Bearer {ENGINE_TOKEN}"
        )
        client.close()

    def test_204_ok(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(204))
        )
        client.set_file_priority("abcd1234", 0, 0)
        client.close()

    @pytest.mark.parametrize("status_code", [404, 422])
    def test_404_and_422_are_rejected(self, status_code):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(status_code))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.set_file_priority("abcd1234", 0, 7)
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_422_422_includes_detail(self):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(422, json={"detail": "No metadata yet"})
        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.set_file_priority("abcd1234", 0, 7)
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        assert exc_info.value.detail == "No metadata yet"
        client.close()

    def test_500_is_bad_response(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(500))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.set_file_priority("abcd1234", 0, 7)
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()


# ===========================================================================
# 3. qBittorrent client — detail (3 GETs)
# ===========================================================================

class TestQBittorrentDetail:
    """qB client detail: 3 GETs, tracker status mapping, peer mapping,
    file priority read map, pseudo tracker skip, 403 re-login retry."""

    def _make_client(self, transport) -> QBittorrentClient:
        return QBittorrentClient(
            "http://qb.example.com", "admin", "pass", transport=transport,
        )

    # -- Trackers ----------------------------------------------------------

    def test_detail_fetches_trackers(self):
        tracker_resp = [
            {"url": "http://t.example/announce", "tier": 0, "status": 2, "msg": "ok"},
        ]
        def handler(request: httpx.Request) -> httpx.Response:
            if "/torrents/trackers" in request.url.path:
                return httpx.Response(200, json=tracker_resp)
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=[])
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": {}})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        assert len(detail.trackers) == 1
        assert detail.trackers[0].status == "working"
        tracker_requests = [
            r for r in transport.requests
            if r.url.path == "/api/v2/torrents/trackers"
        ]
        assert len(tracker_requests) == 1
        assert tracker_requests[0].url.params["hash"] == "abcd1234"
        client.close()

    def test_tracker_status_codes(self):
        """Status 2→working, 3→updating, 4→error, 0/1→updating."""
        tracker_data = [
            {"url": "http://ok", "tier": 0, "status": 2, "msg": ""},
            {"url": "http://upd", "tier": 0, "status": 3, "msg": ""},
            {"url": "http://err", "tier": 0, "status": 4, "msg": "bad"},
            {"url": "http://upd0", "tier": 0, "status": 0, "msg": ""},
            {"url": "http://upd1", "tier": 0, "status": 1, "msg": ""},
        ]
        def handler(request: httpx.Request) -> httpx.Response:
            if "/torrents/trackers" in request.url.path:
                return httpx.Response(200, json=tracker_data)
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=[])
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": {}})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        statuses = [t.status for t in detail.trackers]
        assert statuses == ["working", "updating", "error", "updating", "updating"]
        assert detail.trackers[2].message == "bad"
        client.close()

    def test_pseudo_trackers_are_skipped(self):
        """Trackers whose url starts with `** [` are DHT/PeX/LSD rows."""
        tracker_data = [
            {"url": "** [DHT]", "tier": 0, "status": 0, "msg": ""},
            {"url": "http://real/announce", "tier": 0, "status": 2, "msg": "ok"},
            {"url": "** [PeX]", "tier": 0, "status": 0, "msg": ""},
        ]
        def handler(request: httpx.Request) -> httpx.Response:
            if "/torrents/trackers" in request.url.path:
                return httpx.Response(200, json=tracker_data)
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=[])
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": {}})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        assert len(detail.trackers) == 1
        assert detail.trackers[0].url == "http://real/announce"
        client.close()

    # -- Peers -------------------------------------------------------------

    def test_detail_fetches_peers(self):
        peers_data = {
            "1.2.3.4:51413": {
                "client": "qBittorrent 5.1",
                "progress": 0.42,
                "dl_speed": 123456,
                "up_speed": 1000,
            }
        }
        def handler(request: httpx.Request) -> httpx.Response:
            if "/torrents/trackers" in request.url.path:
                return httpx.Response(200, json=[])
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=[])
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": peers_data})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        assert len(detail.peers) == 1
        assert detail.peers[0].ip == "1.2.3.4:51413"
        assert detail.peers[0].client == "qBittorrent 5.1"
        assert detail.peers[0].progress == 0.42
        assert detail.peers[0].down_bps == 123456
        assert detail.peers[0].up_bps == 1000
        peer_requests = [
            r for r in transport.requests
            if r.url.path == "/api/v2/sync/torrentPeers"
        ]
        assert len(peer_requests) == 1
        assert peer_requests[0].url.params["hash"] == "abcd1234"
        assert peer_requests[0].url.params["rid"] == "0"
        client.close()

    # -- Files -------------------------------------------------------------

    def test_detail_fetches_files_with_priority_read_map(self):
        """qB priority read map: 0→0, 1→4, 6→7, 7→7, else→4."""
        file_data = [
            {"index": 0, "name": "skip.mkv", "size": 100, "progress": 0, "priority": 0},
            {"index": 1, "name": "normal.mkv", "size": 200, "progress": 0.5, "priority": 1},
            {"index": 2, "name": "high.mkv", "size": 300, "progress": 1, "priority": 6},
            {"index": 3, "name": "max.mkv", "size": 400, "progress": 1, "priority": 7},
            {"index": 4, "name": "other.mkv", "size": 50, "progress": 0, "priority": 2},
        ]
        def handler(request: httpx.Request) -> httpx.Response:
            if "/torrents/trackers" in request.url.path:
                return httpx.Response(200, json=[])
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=file_data)
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": {}})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        detail = client.detail("abcd1234")
        assert len(detail.files) == 5
        # The qB key is `name`; the contract field is `path`.
        assert [f.path for f in detail.files] == [
            "skip.mkv", "normal.mkv", "high.mkv", "max.mkv", "other.mkv",
        ]
        assert detail.files[0].priority == 0   # qB 0 → app 0
        assert detail.files[1].priority == 4   # qB 1 → app 4
        assert detail.files[2].priority == 7   # qB 6 → app 7
        assert detail.files[3].priority == 7   # qB 7 → app 7
        assert detail.files[4].priority == 4   # qB 2 → app 4 (default)
        file_requests = [
            r for r in transport.requests
            if r.url.path == "/api/v2/torrents/files"
        ]
        assert len(file_requests) == 1
        assert file_requests[0].url.params["hash"] == "abcd1234"
        client.close()

    # -- 403 re-login retry ------------------------------------------------

    def test_detail_403_relogins_and_retries(self):
        """A 403 on any of the 3 detail GETs triggers a re-login retry."""
        attempts = {"count": 0}
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/auth/login"):
                return httpx.Response(200, text="Ok.")
            if "/torrents/trackers" in request.url.path:
                attempts["count"] += 1
                if attempts["count"] == 1:
                    return httpx.Response(403, text="Forbidden")
                return httpx.Response(200, json=[])
            if "/torrents/files" in request.url.path:
                return httpx.Response(200, json=[])
            if "/sync/torrentPeers" in request.url.path:
                return httpx.Response(200, json={"peers": {}})
            return httpx.Response(200, text="Ok.")
        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        client.detail("abcd1234")
        # Should have retried the trackers call after re-login
        tracker_calls = [p for p in transport.paths() if "/torrents/trackers" in p]
        assert len(tracker_calls) == 2
        client.close()


# ===========================================================================
# 4. qBittorrent client — set_file_priority
# ===========================================================================

class TestQBSetFilePriority:
    """qB client set_file_priority: filePrio form data, priority write map."""

    def _make_client(self, transport) -> QBittorrentClient:
        return QBittorrentClient(
            "http://qb.example.com", "admin", "pass", transport=transport,
        )

    FILE_PRIO_PATH = "/api/v2/torrents/filePrio"

    def _file_prio_requests(self, transport) -> list[httpx.Request]:
        return [r for r in transport.requests if r.url.path == self.FILE_PRIO_PATH]

    @pytest.mark.parametrize(
        ("file_index", "app_priority", "qb_priority"),
        [
            (0, 0, 0),   # skip
            (5, 3, 1),   # low → qB normal
            (5, 5, 6),   # → qB high
            (5, 7, 7),   # → qB maximal
        ],
    )
    def test_filePrio_form_data(self, file_index, app_priority, qb_priority):
        """Every case posts the full form to /api/v2/torrents/filePrio."""
        transport = _RecordingTransport(
            lambda request: httpx.Response(200, text="Ok.")
        )
        client = self._make_client(transport)
        client.set_file_priority("abcd1234", file_index, app_priority)
        requests = self._file_prio_requests(transport)
        assert len(requests) == 1
        request = requests[0]
        assert request.method == "POST"
        assert request.url.path == self.FILE_PRIO_PATH
        assert parse_qs(request.content.decode("utf-8")) == {
            "hash": ["abcd1234"],
            "id": [str(file_index)],
            "priority": [str(qb_priority)],
        }
        client.close()

    @pytest.mark.parametrize("bad_priority", [-1, 8, 99])
    def test_priority_outside_0_to_7_raises_value_error(self, bad_priority):
        """_write_priority refuses a priority outside 0..7 instead of guessing."""
        transport = _RecordingTransport(
            lambda request: httpx.Response(200, text="Ok.")
        )
        client = self._make_client(transport)
        with pytest.raises(ValueError):
            client.set_file_priority("abcd1234", 0, bad_priority)
        assert self._file_prio_requests(transport) == []
        client.close()


# ===========================================================================
# 5. Route tests
# ===========================================================================

class TestRouteDetail:
    """GET /api/v1/downloads/{id}/detail."""

    def _use_qb_client(self, test_client, fake) -> None:
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def _use_engine_client(self, test_client, fake) -> None:
        test_client.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: fake
        )

    def _get_detail(self, test_client, download_id: int = 1):
        return test_client.get(f"/api/v1/downloads/{download_id}/detail")

    # -- success paths ----------------------------------------------------

    def test_detail_200_qbittorrent(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 200
        body = response.json()
        assert "trackers" in body
        assert "peers" in body
        assert "files" in body
        assert fake.details_called == ["abcd1234"]

    def test_detail_200_embedded(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=ENGINE, client_hash="abcd1234")
        transport = _RecordingTransport(lambda request: httpx.Response(200, json={
            "trackers": [], "peers": [], "files": [],
        }))
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(u, k, p, transport=transport)
        )

        response = self._get_detail(admin)

        assert response.status_code == 200
        body = response.json()
        assert body["trackers"] == []
        assert body["peers"] == []
        assert body["files"] == []
        assert transport.paths() == ["/engine/v1/torrents/abcd1234/detail"]

    def test_detail_200_exact_contract_keys(self, admin, session):
        """Every item carries exactly the contract's keys and values."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient(
            detail=TorrentDetail(
                trackers=[
                    TrackerInfo(
                        url="http://t.example/announce",
                        tier=0,
                        status="working",
                        message="ok",
                    ),
                ],
                peers=[
                    PeerInfo(
                        ip="1.2.3.4:51413",
                        client="qBittorrent 5.1",
                        progress=0.42,
                        down_bps=123456,
                        up_bps=1000,
                    ),
                ],
                files=[
                    FileInfo(
                        index=0,
                        path="Movie.mkv",
                        size=1048576,
                        progress=0.5,
                        priority=4,
                    ),
                ],
            )
        )
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 200
        body = response.json()
        # Top-level keys
        assert set(body.keys()) == {"trackers", "peers", "files"}

        (tracker,) = body["trackers"]
        assert set(tracker.keys()) == {"url", "tier", "status", "message"}
        assert tracker["url"] == "http://t.example/announce"

        (peer,) = body["peers"]
        assert set(peer.keys()) == {
            "ip", "country", "client", "progress", "down_bps", "up_bps",
        }
        assert peer["progress"] == 0.42
        assert peer["country"] is None

        (file,) = body["files"]
        assert set(file.keys()) == {
            "index", "path", "size", "progress", "priority",
        }
        assert file["path"] == "Movie.mkv"

    def test_detail_200_qbittorrent_peer_country_from_stub(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient(
            detail=TorrentDetail(
                trackers=[],
                peers=[
                    PeerInfo(
                        ip="1.2.3.4:51413",
                        client="qBittorrent 5.1",
                        progress=0.42,
                        down_bps=123456,
                        up_bps=1000,
                    ),
                    PeerInfo(
                        ip="5.6.7.8:51414",
                        client="qBittorrent 5.1",
                        progress=0.1,
                        down_bps=0,
                        up_bps=0,
                    ),
                ],
                files=[],
            )
        )
        self._use_qb_client(admin, fake)
        stub = _StubPeerCountries(
            {"1.2.3.4:51413": "DE", "5.6.7.8:51414": None}
        )
        admin.app.state.peer_countries = stub

        response = self._get_detail(admin)

        assert response.status_code == 200
        assert [peer["country"] for peer in response.json()["peers"]] == ["DE", None]
        # Each peer's own address is what reaches the stub.
        assert stub.calls == ["1.2.3.4:51413", "5.6.7.8:51414"]

    def test_detail_200_embedded_peer_country_from_stub(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=ENGINE, client_hash="abcd1234")
        transport = _RecordingTransport(lambda request: httpx.Response(200, json={
            "trackers": [],
            "peers": [
                {"ip": "1.2.3.4:51413", "client": "qBittorrent",
                 "progress": 0.42, "down_bps": 123456, "up_bps": 0},
                {"ip": "5.6.7.8:51414", "client": "qBittorrent",
                 "progress": 0.1, "down_bps": 0, "up_bps": 0},
            ],
            "files": [],
        }))
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(u, k, p, transport=transport)
        )
        stub = _StubPeerCountries(
            {"1.2.3.4:51413": "JP", "5.6.7.8:51414": None}
        )
        admin.app.state.peer_countries = stub

        response = self._get_detail(admin)

        assert response.status_code == 200
        assert [peer["country"] for peer in response.json()["peers"]] == ["JP", None]
        assert stub.calls == ["1.2.3.4:51413", "5.6.7.8:51414"]

    def test_detail_200_missing_geoip_file_returns_country_null(self, tmp_path):
        settings = Settings(
            config_dir=tmp_path / "config",
            data_dir=tmp_path / "data",
            geoip_path=tmp_path / "missing-country.mmdb",
        )
        with TestClient(create_app(settings)) as fresh_client:
            _login_as(fresh_client, Role.ADMIN, name="AdminGeoIP")
            _save_client_config(fresh_client, QB)
            with fresh_client.app.state.session_factory() as db_session:
                _make_download(db_session, state="downloading", client_hash="abcd1234")
            fake = _RecordingClient(
                detail=TorrentDetail(
                    trackers=[],
                    peers=[
                        PeerInfo(
                            ip="1.2.3.4:51413",
                            client="qBittorrent 5.1",
                            progress=0.42,
                            down_bps=123456,
                            up_bps=1000,
                        ),
                    ],
                    files=[],
                )
            )
            fresh_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
                lambda u, k, p: fake
            )

            response = fresh_client.get("/api/v1/downloads/1/detail")

        assert response.status_code == 200
        (peer,) = response.json()["peers"]
        assert peer["country"] is None

    # -- 404 / 409 / 502 --------------------------------------------------

    def test_detail_404_missing_download(self, admin, session):
        response = self._get_detail(admin, download_id=999)
        assert response.status_code == 404

    def test_detail_403_for_requester(self, admin, session):
        """Detail is manager-only, like the rest of the downloads router."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        _login_as(admin, Role.REQUESTER, name="ReqDetailE5")

        response = self._get_detail(admin)

        assert response.status_code == 403

    def test_detail_409_not_active(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="completed", client_hash="oldhash")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert "no longer in the download client" in response.json()["detail"]
        assert fake.details_called == []

    def test_detail_409_kind_mismatch(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=QB, client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert "different download client" in response.json()["detail"]
        assert fake.details_called == []

    def test_detail_502_with_error_kind(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        fake = _RecordingClient(
            detail_error=DownloadClientError(
                DownloadClientErrorKind.UNREACHABLE, "connection refused"
            )
        )
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unreachable"
        assert body["detail"] == "connection refused"

    # -- hash backfill ----------------------------------------------------

    def test_detail_hash_backfill_works(self, admin, session):
        _save_client_config(admin, QB)
        download = _make_download(
            session, state="downloading", client_hash="", client_tag="at-grab-1"
        )
        fake = _RecordingClient(by_tag=_status("resolvedhash"))
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 200
        assert fake.tag_lookups == ["at-grab-1"]
        assert fake.details_called == ["resolvedhash"]
        session.refresh(download)
        assert download.client_hash == "resolvedhash"


# ===========================================================================
# 6. Route tests — PUT file priority
# ===========================================================================

class TestRouteSetFilePriority:
    """PUT /api/v1/downloads/{id}/files/{index}."""

    def _use_qb_client(self, test_client, fake) -> None:
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def _put_priority(self, test_client, download_id: int = 1,
                      file_index: int = 0, priority: int = 4):
        return test_client.put(
            f"/api/v1/downloads/{download_id}/files/{file_index}",
            json={"priority": priority},
        )

    # -- success ----------------------------------------------------------

    def test_put_204(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin, priority=7)

        assert response.status_code == 204
        assert fake.priority_calls == [("abcd1234", 0, 7)]

    def test_put_204_asserts_hash_index_priority(self, admin, session):
        """Verify the fake got the right hash, index, and priority."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="myhash")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin, download_id=1, file_index=3, priority=0)

        assert response.status_code == 204
        assert fake.priority_calls == [("myhash", 3, 0)]

    # -- 422 ------------------------------------------------------------

    def test_put_422_bad_priority(self, admin, session):
        """Priority outside 0-7 range is rejected by Pydantic."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")

        response = self._put_priority(admin, priority=10)

        assert response.status_code == 422

    def test_put_422_bool_priority(self, admin, session):
        """A boolean priority must be rejected (not coerced to 0/1)."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")

        response = self._put_priority(admin, priority=True)

        assert response.status_code == 422

    def test_put_422_negative_file_index(self, admin, session):
        """File index is a non-negative path parameter."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin, file_index=-1)

        assert response.status_code == 422
        assert fake.priority_calls == []

    # -- 404 / 409 / 502 ------------------------------------------------

    def test_put_404_missing_download(self, admin, session):
        response = self._put_priority(admin, download_id=999)
        assert response.status_code == 404

    def test_put_409_not_active(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="completed")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin)

        assert response.status_code == 409

    def test_put_409_kind_mismatch(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=QB, client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin)

        assert response.status_code == 409

    def test_put_502_with_error_kind(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        fake = _RecordingClient(
            priority_error=DownloadClientError(
                DownloadClientErrorKind.UNREACHABLE, "connection refused"
            )
        )
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin)

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unreachable"

    def test_put_409_for_rejected(self, admin, session):
        """A REJECTED from set_file_priority (e.g. 'No metadata yet')
        returns 409 with the detail message."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient(
            priority_error=DownloadClientError(
                DownloadClientErrorKind.REJECTED, "No metadata yet"
            )
        )
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin)

        assert response.status_code == 409
        assert response.json()["detail"] == "No metadata yet"

    # -- 403 ------------------------------------------------------------

    def test_put_403_for_requester(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        _login_as(admin, Role.REQUESTER, name="ReqE5")

        response = self._put_priority(admin)

        assert response.status_code == 403


# ===========================================================================
# 7. Seeding gate — detail admits a completed seeding candidate, mutations do not
# ===========================================================================

class TestRouteSeedingGate:
    """GET /detail admits a completed seeding candidate; PUT priority does not."""

    def _use_qb_client(self, test_client, fake) -> None:
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def _get_detail(self, test_client, download_id: int = 1):
        return test_client.get(f"/api/v1/downloads/{download_id}/detail")

    def _put_priority(self, test_client, download_id: int = 1,
                      file_index: int = 0, priority: int = 4):
        return test_client.put(
            f"/api/v1/downloads/{download_id}/files/{file_index}",
            json={"priority": priority},
        )

    # -- 200: a seeding candidate is admitted -------------------------------

    def test_detail_200_seeding_candidate(self, admin, session):
        """A completed, imported, not-yet-done row with a hash is admitted."""
        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash="abcd1234",
            imported_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 200
        assert fake.details_called == ["abcd1234"]

    # -- 409: the candidate predicate excludes the row --------------------

    def test_detail_409_candidate_not_imported(self, admin, session):
        """A completed row with no imported_at is not a seeding candidate."""
        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash="abcd1234",
            imported_at=None,
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert "no longer in the download client" in response.json()["detail"]
        assert fake.details_called == []

    def test_detail_409_candidate_seeding_done(self, admin, session):
        """A completed row already marked seeding_done is not a candidate."""
        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash="abcd1234",
            imported_at=datetime.now(UTC),
            seeding_done_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert fake.details_called == []

    def test_detail_409_candidate_hash_none(self, admin, session):
        """A completed candidate with no client_hash is not admitted."""
        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash=None,
            imported_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert fake.details_called == []

    def test_detail_409_candidate_kind_mismatch(self, admin, session):
        """A candidate whose kind differs from the configured client is a conflict."""
        _save_client_config(admin, ENGINE)
        _make_download(
            session,
            state="completed",
            client_kind=QB,
            client_hash="abcd1234",
            imported_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._get_detail(admin)

        assert response.status_code == 409
        assert fake.details_called == []

    # -- 404: unknown id ---------------------------------------------------

    def test_detail_404_unknown_id(self, admin, session):
        response = self._get_detail(admin, download_id=999)
        assert response.status_code == 404

    # -- 409: mutating routes keep the default (no opt-in) ------------------

    def test_put_priority_409_seeding_candidate(self, admin, session):
        """PUT priority does not opt in, so a seeding candidate is a conflict."""
        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash="abcd1234",
            imported_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_qb_client(admin, fake)

        response = self._put_priority(admin)

        assert response.status_code == 409
        assert fake.priority_calls == []


# ===========================================================================
# 8. FilePriorityBody validation
# ===========================================================================

class TestFilePriorityBody:
    def test_accepts_valid_integers(self):
        for p in range(8):
            body = FilePriorityBody.model_validate({"priority": p})
            assert body.priority == p

    def test_rejects_bool(self):
        with pytest.raises(ValueError):
            FilePriorityBody.model_validate({"priority": True})

    def test_rejects_negative(self):
        with pytest.raises(ValueError):
            FilePriorityBody.model_validate({"priority": -1})

    def test_rejects_too_large(self):
        with pytest.raises(ValueError):
            FilePriorityBody.model_validate({"priority": 8})
