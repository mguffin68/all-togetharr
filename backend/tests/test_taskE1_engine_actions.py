"""Tests for EngineSession.action() and the /engine/v1/torrents/{hash}/actions API."""

import base64
import os
import time
from pathlib import Path

import libtorrent as lt
import pytest

from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.engine.session import EngineSession

# ---------------------------------------------------------------------------
# Helpers (copied from test_task87a_engine_session.py)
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


def _poll_state(
    session: EngineSession,
    hash: str,
    state: DownloadState,
    timeout: float = 10.0,
) -> DownloadStatus:
    """Poll until the torrent reaches *state*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = session.status(hash)
        if st is not None and st.state == state:
            return st
        time.sleep(0.1)
    raise AssertionError(f"Torrent did not reach {state}")


def _poll_not_state(
    session: EngineSession,
    hash: str,
    state: DownloadState,
    timeout: float = 10.0,
) -> DownloadStatus:
    """Poll until the torrent leaves *state*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = session.status(hash)
        if st is not None and st.state != state:
            return st
        time.sleep(0.1)
    raise AssertionError(f"Torrent stayed in {state}")


def _poll_completed(
    session: EngineSession,
    hash: str,
    timeout: float = 20.0,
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


def _poll_auto_managed(
    session: EngineSession,
    hash: str,
    *,
    expected: bool,
    timeout: float = 10.0,
) -> int:
    """Poll until the handle's auto_managed flag equals *expected*."""
    deadline = time.monotonic() + timeout
    flags = -1
    while time.monotonic() < deadline:
        handle = _handle_for(session, hash)
        if handle is not None:
            flags = handle.status().flags
            if bool(flags & lt.torrent_flags.auto_managed) is expected:
                return flags
        time.sleep(0.05)
    raise AssertionError(
        f"auto_managed is not {expected} for {hash} (flags={flags})"
    )


def _poll_queue_positions(
    session: EngineSession,
    expected: dict[str, int | None],
    timeout: float = 10.0,
) -> dict[str, int | None]:
    """Poll until queue positions match *expected* for every given hash."""
    deadline = time.monotonic() + timeout
    positions: dict[str, int | None] = {}
    while time.monotonic() < deadline:
        positions = session.queue_positions()
        if all(positions.get(h) == p for h, p in expected.items()):
            return positions
        time.sleep(0.05)
    raise AssertionError(f"queue positions {positions} != expected {expected}")


def _start_queue_session(
    tmp_path: Path, count: int = 3
) -> tuple[EngineSession, list[str]]:
    """Start a session whose torrents cannot complete and stay queued."""
    ses = EngineSession(
        state_dir=tmp_path / "engine_state",
        download_dir=tmp_path / "downloads",
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
            "active_downloads": 1,
            "active_limit": 1,
        },
    )
    ses.start()
    hashes = []
    for i in range(count):
        tp = _build_torrent_file(tmp_path / f"torrent_{i}")
        hashes.append(
            ses.add(
                torrent_bytes=(tp / "data.torrent").read_bytes(),
                category=f"cat_{i}",
                tag=f"q-{i}",
            )
        )
    return ses, hashes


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
def seeder_session(torrent_path: Path, tmp_path: Path) -> EngineSession:
    """An EngineSession that seeds the torrent."""
    ses = EngineSession(
        state_dir=tmp_path / "seeder_state",
        download_dir=torrent_path.parent,
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )
    ses.start()
    torrent_bytes = (torrent_path / "data.torrent").read_bytes()
    ses.add(torrent_bytes=torrent_bytes, category=torrent_path.name, tag="seed-1")
    handles = ses._handles()
    for handle in handles:
        handle.force_recheck()
    yield ses
    ses.shutdown()


# ---------------------------------------------------------------------------
# 1. Pause sticks
# ---------------------------------------------------------------------------


class TestPauseSticks:
    def test_pause_stays_paused(self, engine_session: EngineSession, torrent_path: Path):
        """A paused torrent stays PAUSED for at least 2 s; not auto-resumed."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="pause-test"
        )
        # Wait for it to be downloading (stalled since no seeder)
        _poll_state(engine_session, h, DownloadState.STALLED, timeout=10.0)

        # Pause via action
        assert engine_session.action(h, "pause") is True
        _poll_state(engine_session, h, DownloadState.PAUSED, timeout=5.0)

        # A manual pause must stick: PAUSED on every sample for 2 s.
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            st = engine_session.status(h)
            assert st is not None
            assert st.state == DownloadState.PAUSED, f"state={st.state}"
            time.sleep(0.05)


# ---------------------------------------------------------------------------
# 2. Resume
# ---------------------------------------------------------------------------


class TestResume:
    def test_resume_unpauses(self, engine_session: EngineSession, torrent_path: Path):
        """Resume a paused torrent → it leaves PAUSED state."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="resume-test"
        )
        _poll_state(engine_session, h, DownloadState.STALLED, timeout=10.0)
        engine_session.action(h, "pause")
        _poll_state(engine_session, h, DownloadState.PAUSED, timeout=5.0)

        # Resume
        assert engine_session.action(h, "resume") is True
        _poll_not_state(engine_session, h, DownloadState.PAUSED, timeout=10.0)
        # resume() sets auto_managed so the queue manages it again
        _poll_auto_managed(engine_session, h, expected=True)


# ---------------------------------------------------------------------------
# 3. Force start
# ---------------------------------------------------------------------------


class TestForceStart:
    def test_force_start_clears_auto_managed(
        self, engine_session: EngineSession, torrent_path: Path
    ):
        """force_start on a paused torrent → not PAUSED, auto_managed cleared."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="fstart-test"
        )
        _poll_state(engine_session, h, DownloadState.STALLED, timeout=10.0)
        engine_session.action(h, "pause")
        _poll_state(engine_session, h, DownloadState.PAUSED, timeout=5.0)

        # Force start
        assert engine_session.action(h, "force_start") is True
        _poll_not_state(engine_session, h, DownloadState.PAUSED, timeout=10.0)

        # Verify auto_managed is cleared via the handle
        handle = _handle_for(engine_session, h)
        if handle is None:
            pytest.fail(f"Handle for {h} not found after force_start")
        assert not (handle.status().flags & lt.torrent_flags.auto_managed)
        _poll_auto_managed(engine_session, h, expected=False)


# ---------------------------------------------------------------------------
# 4. Recheck
# ---------------------------------------------------------------------------


class TestRecheck:
    def test_recheck_on_completed(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        """Recheck on a completed torrent → poll until COMPLETED again."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="recheck-test"
        )
        # Complete the torrent
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        _poll_completed(engine_session, h, timeout=20.0)

        # Recheck
        assert engine_session.action(h, "recheck") is True
        # Prove the recheck happened: the handle goes back to checking, or its
        # progress drops below 1.0, before it returns to COMPLETED.
        deadline = time.monotonic() + 5.0
        saw_recheck = False
        while time.monotonic() < deadline:
            handle = _handle_for(engine_session, h)
            if handle is not None:
                hst = handle.status()
                if (
                    hst.state
                    in (
                        lt.torrent_status.checking_files,
                        lt.torrent_status.checking_resume_data,
                    )
                    or hst.progress < 1.0
                ):
                    saw_recheck = True
                    break
            time.sleep(0.02)
        assert saw_recheck, "Recheck never entered a checking state"
        _poll_completed(engine_session, h, timeout=20.0)


def _poll_seeding(session: EngineSession, timeout: float = 20.0) -> DownloadStatus:
    """Poll until at least one torrent in *session* is seeding/completed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for st in session.list():
            if st.state == DownloadState.COMPLETED:
                return st
        time.sleep(0.1)
    raise AssertionError("Seeder did not become seeding")


# ---------------------------------------------------------------------------
# 5. Reannounce
# ---------------------------------------------------------------------------


class TestReannounce:
    def test_reannounce_returns_true(self, engine_session: EngineSession, torrent_path: Path):
        """reannounce returns True and does not raise."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="reannounce-test"
        )
        result = engine_session.action(h, "reannounce")
        assert result is True


# ---------------------------------------------------------------------------
# 6. Queue order
# ---------------------------------------------------------------------------


class TestQueueOrder:
    def test_queue_top_and_bottom(self, tmp_path: Path):
        """The last-added torrent goes to 0 on queue_top, back to n-1 on queue_bottom."""
        ses, hashes = _start_queue_session(tmp_path)
        try:
            n = len(hashes)
            # Positions follow add order while all three wait in the queue.
            _poll_queue_positions(ses, dict(zip(hashes, range(n), strict=True)))

            last = hashes[-1]
            assert ses.action(last, "queue_top") is True
            _poll_queue_positions(ses, {last: 0})

            assert ses.action(last, "queue_bottom") is True
            _poll_queue_positions(ses, {last: n - 1})
        finally:
            ses.shutdown()

    def test_queue_up_and_down(self, tmp_path: Path):
        """A torrent at 1 goes to 0 on queue_up; at 0 it goes to 1 on queue_down."""
        ses, hashes = _start_queue_session(tmp_path)
        try:
            first, second = hashes[0], hashes[1]
            _poll_queue_positions(ses, {first: 0, second: 1})

            assert ses.action(second, "queue_up") is True
            _poll_queue_positions(ses, {second: 0, first: 1})

            assert ses.action(second, "queue_down") is True
            _poll_queue_positions(ses, {second: 1, first: 0})
        finally:
            ses.shutdown()


# ---------------------------------------------------------------------------
# 7. Errors
# ---------------------------------------------------------------------------


class TestErrors:
    def test_unknown_hash_returns_false(self, engine_session: EngineSession):
        """action with unknown hash → False."""
        result = engine_session.action("0" * 40, "pause")
        assert result is False

    def test_unknown_action_raises(self, engine_session: EngineSession, torrent_path: Path):
        """action with unknown action name → ValueError."""
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="err-test"
        )
        with pytest.raises(ValueError, match="Unknown action"):
            engine_session.action(h, "bogus_action")


# ---------------------------------------------------------------------------
# 8. API tests
# ---------------------------------------------------------------------------


@pytest.fixture()
def app(tmp_path: Path):
    """A TestClient with a real EngineSession (no mock transport)."""
    from fastapi.testclient import TestClient

    from all_togetharr.engine.api import create_engine_app
    from all_togetharr.engine.config import EngineConfig

    config = EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )

    def session_factory(cfg):
        return _make_session(tmp_path, listen=cfg.listen_interfaces)

    with TestClient(
        create_engine_app(config, session_factory=session_factory)
    ) as client:
        yield client


def _build_torrent_file_for_api(path: Path) -> Path:
    """Create a single-file torrent (16 KiB) in *path* and return the path."""
    path.mkdir(parents=True, exist_ok=True)
    test_file = path / "data.bin"
    test_file.write_bytes(os.urandom(16 * 1024))
    ct = lt.create_torrent(
        [lt.create_file_entry("data.bin", 16 * 1024)], piece_size=16 * 1024
    )
    ct.add_tracker("http://127.0.0.1:1/announce")
    lt.set_piece_hashes(ct, str(path))
    torrent_bytes = lt.bencode(ct.generate())
    (path / "data.torrent").write_bytes(torrent_bytes)
    return path


class TestAPI:
    def _add_torrent(self, app, tmp_path: Path) -> str:
        """Add a torrent via the API and return its hash."""
        tp = _build_torrent_file_for_api(tmp_path / "api_torrent")
        torrent_bytes = (tp / "data.torrent").read_bytes()
        r = app.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={
                "torrent_b64": __import__("base64").b64encode(torrent_bytes).decode(),
                "category": "movies",
                "tag": "api-test",
            },
        )
        assert r.status_code == 201
        return r.json()["hash"]

    def test_action_pause_204(self, app, tmp_path: Path):
        """POST action pause → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "pause"},
        )
        assert r.status_code == 204

    def test_action_resume_204(self, app, tmp_path: Path):
        """POST action resume → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "resume"},
        )
        assert r.status_code == 204

    def test_action_force_start_204(self, app, tmp_path: Path):
        """POST action force_start → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "force_start"},
        )
        assert r.status_code == 204

    def test_action_recheck_204(self, app, tmp_path: Path):
        """POST action recheck → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "recheck"},
        )
        assert r.status_code == 204

    def test_action_reannounce_204(self, app, tmp_path: Path):
        """POST action reannounce → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "reannounce"},
        )
        assert r.status_code == 204

    def test_action_queue_top_204(self, app, tmp_path: Path):
        """POST action queue_top → 204."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "queue_top"},
        )
        assert r.status_code == 204

    def test_unknown_hash_404(self, app):
        """Unknown hash → 404."""
        r = app.post(
            "/engine/v1/torrents/0000000000000000000000000000000000000000/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "pause"},
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "Torrent not found"

    def test_unknown_action_422(self, app, tmp_path: Path):
        """Unknown action → 422."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            headers={"Authorization": "Bearer t0ken"},
            json={"action": "nonexistent"},
        )
        assert r.status_code == 422

    def test_no_token_401(self, app, tmp_path: Path):
        """No auth token → 401."""
        h = self._add_torrent(app, tmp_path)
        r = app.post(
            f"/engine/v1/torrents/{h}/actions",
            json={"action": "pause"},
        )
        assert r.status_code == 401

    def test_queue_position_in_get(self, app, tmp_path: Path):
        """GET /torrents/{hash} includes queue_position."""
        h = self._add_torrent(app, tmp_path)
        r = app.get(
            f"/engine/v1/torrents/{h}",
            headers={"Authorization": "Bearer t0ken"},
        )
        assert r.status_code == 200
        data = r.json()
        assert "queue_position" in data

    def test_completed_queue_position_is_null(self, app, tmp_path: Path):
        """A COMPLETED torrent reports "queue_position": null in get and list."""
        tp = _build_torrent_file_for_api(tmp_path / "done_torrent")
        # Pre-place the payload so the torrent completes on its initial check.
        dest = tmp_path / "downloads" / "movies" / "data.bin"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes((tp / "data.bin").read_bytes())

        torrent_bytes = (tp / "data.torrent").read_bytes()
        r = app.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={
                "torrent_b64": base64.b64encode(torrent_bytes).decode(),
                "category": "movies",
                "tag": "done-test",
            },
        )
        assert r.status_code == 201
        h = r.json()["hash"]

        deadline = time.monotonic() + 20.0
        data: dict = {}
        while time.monotonic() < deadline:
            r = app.get(
                f"/engine/v1/torrents/{h}",
                headers={"Authorization": "Bearer t0ken"},
            )
            assert r.status_code == 200
            data = r.json()
            if data["state"] == DownloadState.COMPLETED.value:
                break
            time.sleep(0.05)
        assert data["state"] == DownloadState.COMPLETED.value, data
        assert "queue_position" in data
        assert data["queue_position"] is None

        r2 = app.get("/engine/v1/torrents", headers={"Authorization": "Bearer t0ken"})
        assert r2.status_code == 200
        items = {item["hash"]: item for item in r2.json()["items"]}
        assert h in items
        assert "queue_position" in items[h]
        assert items[h]["queue_position"] is None
