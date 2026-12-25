"""Tests for EngineSession.detail(), set_file_priority(), and the detail/priority API.

Uses real libtorrent on 127.0.0.1 with seeder + downloader sessions.
"""

import hashlib
import os
import time
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession, _tracker_to_dict

# ---------------------------------------------------------------------------
# Helpers (borrowed from test_taskE1_engine_actions.py)
# ---------------------------------------------------------------------------


def _build_torrent_file(path: Path) -> Path:
    """Create a single-file torrent (16 KiB) in *path* and return the path."""
    path.mkdir(parents=True, exist_ok=True)
    test_file = path / "data.bin"
    test_file.write_bytes(os.urandom(16 * 1024))
    ct = lt.create_torrent(
        [lt.create_file_entry("data.bin", 16 * 1024)], piece_size=16 * 16
    )
    ct.add_tracker("http://127.0.0.1:1/announce")
    lt.set_piece_hashes(ct, str(path))
    torrent_bytes = lt.bencode(ct.generate())
    (path / "data.torrent").write_bytes(torrent_bytes)
    return path


def _make_session(tmp_path: Path, listen: str = "127.0.0.1:0") -> EngineSession:
    """Create an EngineSession with DHT/LSD disabled for testing."""
    return EngineSession(
        state_dir=tmp_path / "engine_state",
        download_dir=tmp_path / "downloads",
        listen_interfaces=listen,
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )


def _api_client(session: EngineSession) -> TestClient:
    """Build a TestClient bound to an existing EngineSession."""
    config = EngineConfig(
        state_dir=session._state_dir,
        download_dir=session._download_dir,
        listen_interfaces="127.0.0.1:0",
        token="test-token",
    )
    return TestClient(create_engine_app(config, session_factory=lambda c: session))


def _build_torrent_bytes(root: Path, files: list[tuple[str, int]]) -> bytes:
    """Write *files* (relative path, size) under *root* and return torrent bytes.

    ``create_torrent`` has no ``set_name``; for a multi-file torrent the name
    is the common top-level directory of the entries (e.g. ``multi``), so the
    resulting paths are ``multi/<file>``.
    """
    root.mkdir(parents=True, exist_ok=True)
    entries = []
    for rel, size in files:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(os.urandom(size) if size else b"")
        entries.append(lt.create_file_entry(rel, size))
    ct = lt.create_torrent(entries, piece_size=16 * 1024)
    ct.add_tracker("http://127.0.0.1:1/announce")
    lt.set_piece_hashes(ct, str(root))
    data = lt.bencode(ct.generate())
    (root / "content.torrent").write_bytes(data)
    return data


def _poll_completed(
    session: EngineSession,
    hash: str,
    timeout: float = 30.0,
) -> DownloadStatus:
    """Poll until the torrent reaches COMPLETED."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = session.status(hash)
        if st is not None and st.state == DownloadState.COMPLETED:
            return st
        time.sleep(0.1)
    st = session.status(hash)
    if st is None:
        raise AssertionError("Torrent disappeared during poll")
    assert st.state == DownloadState.COMPLETED, f"state={st.state}"
    return st


def _handle_for(session: EngineSession, hash: str) -> lt.torrent_handle | None:
    """Return the raw libtorrent handle for *hash*, or None."""
    with session._lock:
        handles = session._handles()
    for handle in handles:
        ih = handle.info_hashes()
        if (str(ih.v1) if ih.v1 else str(ih.v2)[:40]) == hash:
            return handle
    return None


def _poll_tracker_error(
    session: EngineSession,
    hash: str,
    timeout: float = 30.0,
) -> dict:
    """Poll until at least one tracker shows an error status."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        d = session.detail(hash)
        if d is not None:
            for t in d["trackers"]:
                if t["status"] == "error":
                    return d
        time.sleep(0.1)
    return session.detail(hash) or {}


def _poll_priority(
    session: EngineSession,
    hash: str,
    index: int,
    expected_prio: int,
    timeout: float = 20.0,
) -> dict:
    """Poll until the detail shows *expected_prio* for file *index*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        d = session.detail(hash)
        if d is not None:
            for f in d["files"]:
                if f["index"] == index and f["priority"] == expected_prio:
                    return d
        time.sleep(0.1)
    return session.detail(hash) or {}


def _poll_seeding(session: EngineSession, timeout: float = 30.0) -> DownloadStatus:
    """Poll until at least one torrent in *session* is seeding/completed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for st in session.list():
            if st.state == DownloadState.COMPLETED:
                return st
        time.sleep(0.1)
    raise AssertionError("Seeder did not become seeding")


def _make_seeder_and_downloader(
    tmp_path: Path,
    torrent_bytes: bytes,
    category: str,
    content_dir: Path | None = None,
) -> tuple[EngineSession, EngineSession, str]:
    """Build a seeder + downloader pair and return (seeder, dl, dl_hash).

    The downloader's torrent is completed before returning.
    If *content_dir* is given, the seeder uses it as download_dir so the
    actual data files are found at the expected save path.
    """
    if content_dir is None:
        content_dir = tmp_path / category
    seeder = EngineSession(
        state_dir=tmp_path / "seeder_state",
        download_dir=content_dir.parent,
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )
    seeder.start()
    seeder.add(torrent_bytes=torrent_bytes, category=category, tag="seed-1")
    _poll_seeding(seeder)

    seeder_port = seeder._session.listen_port()

    dl_session = _make_session(tmp_path)
    dl_session.start()
    dl_hash = dl_session.add(
        torrent_bytes=torrent_bytes, category=category, tag="dl-1"
    )

    # Connect peer and wait for completion
    dl_handle = _handle_for(dl_session, dl_hash)
    if dl_handle is not None and seeder_port is not None:
        dl_handle.connect_peer(("127.0.0.1", seeder_port))
    _poll_completed(dl_session, dl_hash, timeout=60.0)

    return seeder, dl_session, dl_hash


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def engine_session(tmp_path: Path) -> EngineSession:
    """A standalone EngineSession for testing."""
    ses = _make_session(tmp_path)
    ses.start()
    yield ses
    ses.shutdown()


@pytest.fixture()
def torrent_path(tmp_path: Path) -> Path:
    """Build a single-file torrent and return the content directory."""
    return _build_torrent_file(tmp_path / "torrent_content")


@pytest.fixture()
def torrent_bytes(torrent_path: Path) -> bytes:
    """Return the raw torrent file bytes."""
    return (torrent_path / "data.torrent").read_bytes()


@pytest.fixture()
def completed_pair(
    torrent_path: Path, tmp_path: Path
) -> tuple[EngineSession, EngineSession, str]:
    """A seeder + completed downloader pair; both sessions are shut down."""
    torrent_bytes = (torrent_path / "data.torrent").read_bytes()
    seeder, dl_session, dl_hash = _make_seeder_and_downloader(
        tmp_path, torrent_bytes, torrent_path.name, torrent_path
    )
    yield seeder, dl_session, dl_hash
    dl_session.shutdown()
    seeder.shutdown()



# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestDetailMethod:
    """Tests for EngineSession.detail()."""

    def test_detail_unknown_hash(self, engine_session: EngineSession):
        """Unknown hash returns None."""
        assert engine_session.detail("0" * 40) is None

    def test_detail_completed_torrent(
        self, completed_pair: tuple[EngineSession, EngineSession, str]
    ):
        """Detail of a completed torrent has files, trackers, peers."""
        seeder, session, hash_val = completed_pair
        d = session.detail(hash_val)
        assert d is not None
        assert "trackers" in d
        assert "peers" in d
        assert "files" in d
        # Files: at least one file
        assert len(d["files"]) >= 1
        f = d["files"][0]
        assert f["index"] == 0
        assert f["path"] == "data.bin"
        assert f["size"] == 16 * 1024
        assert f["progress"] == pytest.approx(1.0, abs=0.01)
        assert f["priority"] == 4
        # Trackers: at least one
        assert len(d["trackers"]) >= 1
        t = d["trackers"][0]
        assert t["url"] == "http://127.0.0.1:1/announce"
        assert "tier" in t
        assert "status" in t
        assert "message" in t

    def test_detail_tracker_status_error(
        self, completed_pair: tuple[EngineSession, EngineSession, str]
    ):
        """Tracker to 127.0.0.1:1 should eventually show error."""
        seeder, session, hash_val = completed_pair
        d = _poll_tracker_error(session, hash_val)
        found = False
        for t in d["trackers"]:
            if t["url"] == "http://127.0.0.1:1/announce":
                assert t["status"] == "error"
                # The message carries the category and the errno, not just a
                # bare number; errno 111 is ECONNREFUSED on Linux.
                assert "system error 111" in t["message"], t["message"]
                assert "connection refused" in t["message"], t["message"]
                found = True
                break
        assert found, "Tracker for 127.0.0.1:1 not found"

    def test_detail_peers_while_downloading(self, tmp_path: Path):
        """While a leecher downloads from a local seeder, the leecher's
        detail eventually lists the seeder as a peer at 127.0.0.1:<port>.

        A 64 MiB torrent is used: on loopback 2 MiB completes in about 0.2 s
        and 64 MiB in about 0.5 s, and rate limits do not slow it down, so a
        small torrent can finish before a handshaken peer is visible. The
        seeder stays alive, polling starts before the peer is dialled, and
        the poll runs every 20 ms.
        """
        content = tmp_path / "big"
        torrent_bytes = _build_torrent_bytes(
            content, [("big.bin", 64 * 1024 * 1024)]
        )

        seeder = EngineSession(
            state_dir=tmp_path / "seeder_big_state",
            download_dir=content.parent,
            listen_interfaces="127.0.0.1:0",
            extra_settings={
                "enable_dht": False,
                "enable_lsd": False,
                "allow_multiple_connections_per_ip": True,
            },
        )
        seeder.start()
        seeder.add(torrent_bytes=torrent_bytes, category=content.name, tag="seed-big")
        _poll_seeding(seeder, timeout=60.0)
        seeder_port = seeder._session.listen_port()
        assert seeder_port is not None

        dl_session = _make_session(tmp_path)
        dl_session.start()
        dl_hash = dl_session.add(
            torrent_bytes=torrent_bytes, category=content.name, tag="dl-big"
        )
        try:
            handle = _handle_for(dl_session, dl_hash)
            assert handle is not None
            wanted_ip = f"127.0.0.1:{seeder_port}"
            peer: dict | None = None
            dialed = False
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                detail = dl_session.detail(dl_hash)
                assert detail is not None
                for candidate in detail["peers"]:
                    if (
                        candidate["ip"] == wanted_ip
                        and candidate["client"]
                        and candidate["progress"] > 0
                    ):
                        peer = candidate
                        break
                if peer is not None:
                    break
                if not dialed:
                    # Polling is already running when the peer is dialled, so
                    # a peer that handshakes quickly cannot be missed.
                    handle.connect_peer(("127.0.0.1", seeder_port))
                    dialed = True
                time.sleep(0.02)

            assert peer is not None, f"seeder peer {wanted_ip} never appeared"
            assert dialed, "peer was never dialled"
            assert peer["ip"] == wanted_ip
            assert peer["client"].startswith("libtorrent"), peer["client"]
            assert 0 < peer["progress"] <= 1.0
            assert isinstance(peer["down_bps"], int)
            assert isinstance(peer["up_bps"], int)
        finally:
            dl_session.shutdown()
            seeder.shutdown()

    def test_detail_multi_file_with_empty_file(self, tmp_path: Path):
        """A multi-file torrent keeps 'name/path' paths; a 0-byte file is 1.0.

        ``create_torrent`` has no ``set_name``: the torrent name is the common
        top-level directory of its entries, which is asserted here.
        """
        content = tmp_path / "multi_cat"
        torrent_bytes = _build_torrent_bytes(
            content, [("multi/a.bin", 64 * 1024), ("multi/empty.bin", 0)]
        )
        assert lt.torrent_info(torrent_bytes).name() == "multi"

        seeder, dl_session, dl_hash = _make_seeder_and_downloader(
            tmp_path, torrent_bytes, content.name, content
        )
        try:
            detail = dl_session.detail(dl_hash)
            assert detail is not None
            files = detail["files"]
            assert [f["index"] for f in files] == [0, 1]
            assert [f["path"] for f in files] == ["multi/a.bin", "multi/empty.bin"]
            assert [f["size"] for f in files] == [64 * 1024, 0]
            assert [f["priority"] for f in files] == [4, 4]
            assert files[0]["progress"] == pytest.approx(1.0)
            assert files[1]["progress"] == 1.0
        finally:
            dl_session.shutdown()
            seeder.shutdown()

    def test_detail_magnet_no_metadata(self, engine_session: EngineSession):
        """A real-looking magnet without metadata gives empty detail lists."""
        info_hash = hashlib.sha1(b"x").hexdigest()
        h = engine_session.add(
            magnet=f"magnet:?xt=urn:btih:{info_hash}",
            category="magnet-cat",
            tag="magnet-tag",
        )
        assert h == info_hash
        assert engine_session.detail(h) == {"trackers": [], "peers": [], "files": []}
        # A known torrent without metadata is a client error (422), not 404.
        with pytest.raises(ValueError, match="No metadata yet"):
            engine_session.set_file_priority(h, 0, 4)


class TestTrackerNormalisation:
    """Pure-function tests: odd tracker dicts must never raise."""

    def test_odd_shapes_do_not_raise(self):
        odd = [
            None,
            "junk",
            [],
            {},
            {"fails": None},
            {"fails": "x", "verified": None, "updating": None},
            {"last_error": "boom", "message": 5, "tier": "high"},
            {"last_error": {"value": None, "category": None}},
            {"last_error": {"value": 111, "category": "system"}},
            {"url": 42, "fails": -3},
        ]
        for raw in odd:
            d = _tracker_to_dict(raw)
            assert set(d) == {"url", "tier", "status", "message"}, raw
            assert isinstance(d["url"], str), raw
            assert isinstance(d["tier"], int), raw
            assert d["status"] in {"working", "error", "updating"}, raw
            assert isinstance(d["message"], str), raw

    def test_fails_none_is_not_an_error(self):
        d = _tracker_to_dict({"url": "http://t/announce", "fails": None})
        assert d["status"] == "working"
        assert d["message"] == ""

    def test_working_tracker(self):
        d = _tracker_to_dict(
            {"url": "http://t/announce", "verified": True, "fails": 0}
        )
        assert d == {
            "url": "http://t/announce",
            "tier": 0,
            "status": "working",
            "message": "",
        }

    def test_error_message_has_category_and_errno(self):
        d = _tracker_to_dict(
            {
                "url": "http://127.0.0.1:1/announce",
                "last_error": {"value": 111, "category": "system"},
                "fails": 1,
            }
        )
        assert d["status"] == "error"
        assert "system error 111" in d["message"]
        assert "connection refused" in d["message"]

    def test_error_without_category(self):
        d = _tracker_to_dict(
            {"url": "u", "last_error": {"value": 3, "category": ""}}
        )
        assert d["status"] == "error"
        assert d["message"] == "error 3"

    def test_updating_keeps_error_message(self):
        d = _tracker_to_dict(
            {
                "url": "http://t/announce",
                "updating": True,
                "last_error": {"value": 111, "category": "system"},
                "fails": 2,
            }
        )
        assert d["status"] == "updating"
        assert "system error 111" in d["message"]
        assert "connection refused" in d["message"]

    def test_tracker_message_plus_error(self):
        d = _tracker_to_dict(
            {
                "url": "u",
                "message": "timed out",
                "last_error": {"value": 111, "category": "system"},
            }
        )
        assert "timed out" in d["message"]
        assert "system error 111" in d["message"]


class TestSetFilePriority:
    """Tests for EngineSession.set_file_priority()."""

    def test_set_priority_unknown_hash(self, engine_session: EngineSession):
        """Unknown hash returns False, even with an invalid priority."""
        assert engine_session.set_file_priority("0" * 40, 0, 0) is False
        assert engine_session.set_file_priority("0" * 40, 0, 99) is False
        assert engine_session.set_file_priority("0" * 40, 999, 99) is False

    def test_set_priority_bad_index(self, completed_pair):
        """Index out of range raises ValueError."""
        seeder, session, hash_val = completed_pair
        with pytest.raises(ValueError, match="out of range"):
            session.set_file_priority(hash_val, 999, 1)

    def test_set_priority_bad_priority(self, completed_pair):
        """Priority outside 0..7 raises ValueError."""
        seeder, session, hash_val = completed_pair
        with pytest.raises(ValueError, match="must be 0..7"):
            session.set_file_priority(hash_val, 0, 8)
        with pytest.raises(ValueError, match="must be 0..7"):
            session.set_file_priority(hash_val, 0, -1)

    def test_set_priority_skip(self, completed_pair):
        """Setting priority 0 (skip) eventually shows in detail."""
        seeder, session, hash_val = completed_pair
        result = session.set_file_priority(hash_val, 0, 0)
        assert result is True
        d = _poll_priority(session, hash_val, 0, 0)
        for f in d["files"]:
            if f["index"] == 0:
                assert f["priority"] == 0
                break
        else:
            pytest.fail("File 0 not found in detail")

    def test_set_priority_normal(self, completed_pair):
        """Setting priority 1 (normal) eventually shows in detail."""
        seeder, session, hash_val = completed_pair
        result = session.set_file_priority(hash_val, 0, 1)
        assert result is True
        d = _poll_priority(session, hash_val, 0, 1)
        for f in d["files"]:
            if f["index"] == 0:
                assert f["priority"] == 1
                break
        else:
            pytest.fail("File 0 not found in detail")


class TestApiDetail:
    """Tests for the /engine/v1/torrents/{hash}/detail API."""

    def test_detail_200(self, completed_pair):
        """GET /detail returns 200 with detail dict."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.get(
            f"/engine/v1/torrents/{hash_val}/detail",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "trackers" in data
        assert "peers" in data
        assert "files" in data

    def test_detail_404(self, engine_session: EngineSession):
        """GET /detail for unknown hash returns 404."""

        client = _api_client(engine_session)

        resp = client.get(
            "/engine/v1/torrents/0000000000000000000000000000000000000000/detail",
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 404

    def test_detail_no_token(self, engine_session: EngineSession):
        """No auth token returns 401."""

        client = _api_client(engine_session)

        resp = client.get("/engine/v1/torrents/somehash/detail")
        assert resp.status_code == 401


class TestApiFilePriority:
    """Tests for the /engine/v1/torrents/{hash}/files/{index}/priority API."""

    def test_priority_204(self, completed_pair):
        """PUT priority returns 204."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/0/priority",
            json={"priority": 0},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 204

    def test_priority_404_unknown_hash(self, engine_session: EngineSession):
        """PUT priority for unknown hash returns 404."""

        client = _api_client(engine_session)

        resp = client.put(
            "/engine/v1/torrents/0000000000000000000000000000000000000000/files/0/priority",
            json={"priority": 0},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 404

    def test_priority_422_bad_priority(self, completed_pair):
        """PUT priority with bad value returns 422."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/0/priority",
            json={"priority": 8},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 422

    def test_priority_422_negative_priority(self, completed_pair):
        """PUT priority with negative value returns 422."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/0/priority",
            json={"priority": -1},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 422

    def test_priority_422_bad_index(self, completed_pair):
        """PUT priority with bad index returns 422 via ValueError."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/999/priority",
            json={"priority": 1},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 422

    def test_priority_422_bool_priority(self, completed_pair):
        """PUT priority rejects booleans (bool is an int subclass)."""
        seeder, session, hash_val = completed_pair
        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/0/priority",
            json={"priority": True},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 422

    def test_priority_422_no_metadata(self, engine_session: EngineSession):
        """A known torrent without metadata returns 422, not 404."""
        info_hash = hashlib.sha1(b"y").hexdigest()
        h = engine_session.add(
            magnet=f"magnet:?xt=urn:btih:{info_hash}",
            category="magnet-cat",
            tag="magnet-api",
        )
        client = _api_client(engine_session)

        resp = client.put(
            f"/engine/v1/torrents/{h}/files/0/priority",
            json={"priority": 4},
            headers={"Authorization": "Bearer test-token"},
        )
        assert resp.status_code == 422
        assert "metadata" in resp.json()["detail"].lower()

    def test_priority_no_token(self, completed_pair):
        """No auth token returns 401."""
        seeder, session, hash_val = completed_pair

        client = _api_client(session)

        resp = client.put(
            f"/engine/v1/torrents/{hash_val}/files/0/priority",
            json={"priority": 0},
        )
        assert resp.status_code == 401
