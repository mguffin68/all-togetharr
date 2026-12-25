"""Tests for Task 99a: engine BitTorrent options (#26 part 1).

Covers:
- Settings -> libtorrent mapping for each new field (incl. KiB -> bytes)
- Queueing off: auto_managed cleared on existing and new torrents, set back on
- PeX applied at construction; restart_required flips when it changes
- Loading an old settings.json missing the new keys keeps the old values
- A corrupt file still falls back to defaults
- PUT rejects missing/unknown/out-of-range fields
- The app passthrough returns and accepts the new fields
"""

import json
import os
import socket
import struct
import time
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

from all_togetharr.downloads.routes import get_embedded_factory
from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession
from all_togetharr.engine.settings import EngineSettings, load, save, to_lt
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

TOKEN = "t0ken"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PASSWORD = "correct horse battery"
ENGINE_TOKEN = "super-secret-engine-token"

#: Constructor overrides that keep test sessions quiet on the network.
QUIET = {
    "enable_dht": False,
    "enable_lsd": False,
    "allow_multiple_connections_per_ip": True,
}

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: Constructor overrides that give a test session an ephemeral listening
# port: extra_settings always win over the persisted listen_port (6881
# default), so several engine sessions can coexist without colliding.
EPHEMERAL = {**QUIET, "listen_interfaces": "127.0.0.1:0"}


def _settings(**overrides) -> EngineSettings:
    """Build a full EngineSettings, defaults with *overrides* applied."""
    return EngineSettings(**{**EngineSettings.defaults().model_dump(), **overrides})


def _body(**overrides) -> dict:
    """Build a full PUT body, defaults with *overrides* applied."""
    return {**EngineSettings.defaults().model_dump(), **overrides}


def _state_dir(tmp_path: Path) -> Path:
    return tmp_path / "engine_state"


def _make_session(
    tmp_path: Path,
    listen: str = "127.0.0.1:0",
    extra: dict | None = None,
) -> EngineSession:
    """Create an EngineSession; *extra* defaults to the quiet overrides."""
    return EngineSession(
        state_dir=_state_dir(tmp_path),
        download_dir=tmp_path / "downloads",
        listen_interfaces=listen,
        extra_settings=dict(QUIET) if extra is None else extra,
    )


def _make_app(
    tmp_path: Path,
    extra: dict | None = None,
    listen: str = "127.0.0.1:0",
):
    """Build an engine app whose session uses *extra* constructor overrides."""
    config = EngineConfig(
        token=TOKEN,
        port=0,
        listen_interfaces=listen,
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(_state_dir(tmp_path)),
    )

    def session_factory(cfg):
        return _make_session(tmp_path, listen=cfg.listen_interfaces, extra=extra)

    return create_engine_app(config, session_factory=session_factory)


def _build_torrent_file(path: Path) -> Path:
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


def _handle_for(session: EngineSession, hash: str):
    """Return the raw libtorrent handle for *hash*, or None."""
    with session._lock:
        handles = session._handles()
    for handle in handles:
        ih = handle.info_hashes()
        if (str(ih.v1) if ih.v1 else str(ih.v2)[:40]) == hash:
            return handle
    return None


def _auto_managed(handle) -> bool:
    return bool(handle.status().flags & lt.torrent_flags.auto_managed)


def _paused(handle) -> bool:
    return bool(handle.status().flags & lt.torrent_flags.paused)


def _wait_flag(handle, flag, expected: bool, timeout: float = 5.0) -> bool:
    """Poll *handle* until *flag* matches *expected*; True on success."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if bool(handle.status().flags & flag) == expected:
            return True
        time.sleep(0.05)
    return False


def _add_torrent(session, tmp_path, name: str) -> str:
    """Build and add a distinct single-file torrent; returns its hash."""
    path = _build_torrent_file(tmp_path / f"torrent_content_{name}")
    torrent_bytes = (path / "data.torrent").read_bytes()
    return session.add(torrent_bytes=torrent_bytes, category="movies", tag="q-test")


def _probe_advertised_extensions(session, hash: str) -> list[str]:
    """Return the extension names *session* advertises in its BEP-10
    extended handshake (`m` dict), via a raw handshake on its port.

    Retries while the engine is still setting up the torrent: incoming
    peers can be dropped during file checking.
    """
    deadline = time.monotonic() + 20.0
    last_error: BaseException = RuntimeError("never attempted")
    while time.monotonic() < deadline:
        try:
            return _probe_once(session, hash)
        except Exception as exc:  # noqa: BLE001 - retry on any probe failure
            last_error = exc
            time.sleep(0.25)
    raise AssertionError(f"no extended handshake received: {last_error}")


def _probe_once(session, hash: str) -> list[str]:
    port = session.listen_port()
    assert port is not None
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        s.settimeout(5)
        reserved = b"\x00" * 5 + b"\x10" + b"\x00" * 2  # BEP 10 extension bit
        s.sendall(
            b"\x13BitTorrent protocol"
            + reserved
            + bytes.fromhex(hash)
            + b"-probe0001-0123456789"
        )
        resp = b""
        while len(resp) < 68:
            chunk = s.recv(68 - len(resp))
            assert chunk, "connection closed during handshake"
            resp += chunk
        payload = lt.bencode({"m": {"BTHaveNone": {"p": 254}}, "p": 3, "v": "probe"})
        msg = bytes([20, 0]) + payload  # extended message, ext id 0
        s.sendall(struct.pack("!I", len(msg)) + msg)
        probe_deadline = time.monotonic() + 5.0
        while time.monotonic() < probe_deadline:
            hdr = s.recv(4)
            if len(hdr) < 4:
                break
            length = struct.unpack("!I", hdr)[0]
            buf = b""
            while len(buf) < length:
                chunk = s.recv(length - len(buf))
                if not chunk:
                    break
                buf += chunk
            if length == 0:  # keep-alive
                continue
            if len(buf) > 1 and buf[0] == 20 and buf[1] == 0:
                handshake = lt.bdecode(buf[2:])
                m = handshake.get(b"m", {})
                return sorted(key.decode() for key in m)
    except TimeoutError:
        pass
    finally:
        s.close()
    raise AssertionError("no extended handshake message received")


# ---------------------------------------------------------------------------
# 1. Mapping: each new field reaches libtorrent
# ---------------------------------------------------------------------------


def test_mapping_max_active_checking():
    """max_active_checking maps to active_checking."""
    lt_dict = to_lt(_settings(max_active_checking=7), "0.0.0.0")
    assert lt_dict["active_checking"] == 7


def test_mapping_dont_count_slow_torrents():
    """dont_count_slow_torrents maps to the libtorrent key of the same name."""
    lt_dict = to_lt(_settings(dont_count_slow_torrents=True), "0.0.0.0")
    assert lt_dict["dont_count_slow_torrents"] is True


def test_mapping_slow_download_kib_to_bytes():
    """slow_download_kib is converted to bytes/s (x1024)."""
    lt_dict = to_lt(_settings(slow_download_kib=10), "0.0.0.0")
    assert lt_dict["inactive_down_rate"] == 10240


def test_mapping_slow_upload_kib_to_bytes():
    """slow_upload_kib is converted to bytes/s (x1024)."""
    lt_dict = to_lt(_settings(slow_upload_kib=10), "0.0.0.0")
    assert lt_dict["inactive_up_rate"] == 10240


def test_mapping_inactivity_timer_seconds():
    """inactivity_timer_seconds maps to auto_manage_startup."""
    lt_dict = to_lt(_settings(inactivity_timer_seconds=120), "0.0.0.0")
    assert lt_dict["auto_manage_startup"] == 120


def test_mapping_pex_not_in_lt_settings():
    """PeX is applied at session construction, never through apply_settings."""
    lt_dict = to_lt(_settings(pex=True), "0.0.0.0")
    assert "pex" not in lt_dict
    assert "disable_pex" not in lt_dict


def test_mapping_queueing_off_omits_active_limits():
    """Queueing off: the active_* limits are not enforced (not passed)."""
    lt_dict = to_lt(_settings(queueing_enabled=False), "0.0.0.0")
    assert "active_downloads" not in lt_dict
    assert "active_seeds" not in lt_dict
    assert "active_checking" not in lt_dict
    assert "active_limit" not in lt_dict


def test_mapping_queueing_on_includes_active_limits():
    """Queueing on: every active_* limit is passed with the configured value."""
    lt_dict = to_lt(
        _settings(
            max_active_downloads=7,
            max_active_seeds=9,
            max_active_checking=3,
            max_active_torrents=42,
        ),
        "0.0.0.0",
    )
    assert lt_dict["active_downloads"] == 7
    assert lt_dict["active_seeds"] == 9
    assert lt_dict["active_checking"] == 3
    assert lt_dict["active_limit"] == 42


# ---------------------------------------------------------------------------
# 2. Queueing off: auto_managed cleared on existing and new torrents
# ---------------------------------------------------------------------------


def test_queueing_off_clears_auto_managed_on_existing(tmp_path):
    """Switching queueing off clears auto_managed on every existing torrent."""
    session = _make_session(tmp_path)
    session.start()
    try:
        torrent_path = _build_torrent_file(tmp_path / "torrent_content")
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = session.add(torrent_bytes=torrent_bytes, category="movies", tag="q-test")
        handle = _handle_for(session, h)
        assert handle is not None
        assert _auto_managed(handle) is True

        session.update_engine_settings(_settings(queueing_enabled=False))

        handle = _handle_for(session, h)
        assert handle is not None
        assert _auto_managed(handle) is False
    finally:
        session.shutdown()


def test_queueing_on_sets_auto_managed_on_existing(tmp_path):
    """Switching queueing back on sets auto_managed on every existing torrent."""
    session = _make_session(tmp_path)
    session.start()
    try:
        torrent_path = _build_torrent_file(tmp_path / "torrent_content")
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = session.add(torrent_bytes=torrent_bytes, category="movies", tag="q-test")

        session.update_engine_settings(_settings(queueing_enabled=False))
        handle = _handle_for(session, h)
        assert handle is not None
        assert _auto_managed(handle) is False

        session.update_engine_settings(_settings(queueing_enabled=True))
        handle = _handle_for(session, h)
        assert handle is not None
        assert _auto_managed(handle) is True
    finally:
        session.shutdown()


def test_queueing_off_clears_auto_managed_on_new_torrent(tmp_path):
    """A torrent added while queueing is off is not auto-managed."""
    session = _make_session(tmp_path)
    session.start()
    try:
        session.update_engine_settings(_settings(queueing_enabled=False))
        torrent_path = _build_torrent_file(tmp_path / "torrent_content")
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = session.add(torrent_bytes=torrent_bytes, category="movies", tag="q-test")

        handle = _handle_for(session, h)
        assert handle is not None
        assert _auto_managed(handle) is False
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 2b. User-paused torrents: stay paused across queueing switches, PUTs and
#     engine restarts; resume/force_start clear the marker
# ---------------------------------------------------------------------------


def test_user_paused_stays_paused_when_queueing_switched_off(tmp_path):
    """Switching queueing off must not resume a torrent the user paused."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        b = _add_torrent(session, tmp_path, "b")
        assert session.action(h, "pause") is True
        handle = _handle_for(session, h)
        assert _wait_flag(handle, lt.torrent_flags.paused, True)

        session.update_engine_settings(_settings(queueing_enabled=False))

        handle = _handle_for(session, h)
        other = _handle_for(session, b)
        assert _wait_flag(handle, lt.torrent_flags.paused, True)
        assert _auto_managed(handle) is False
        # The non-paused torrent follows the queueing-off rule: not
        # auto-managed but running.
        assert _auto_managed(other) is False
        assert _wait_flag(other, lt.torrent_flags.paused, False)
    finally:
        session.shutdown()


def test_user_paused_stays_paused_when_queueing_switched_on(tmp_path):
    """Switching queueing back on must not un-pause a user-paused torrent."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        b = _add_torrent(session, tmp_path, "b")
        assert session.action(h, "pause") is True
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)

        session.update_engine_settings(_settings(queueing_enabled=False))
        session.update_engine_settings(_settings(queueing_enabled=True))

        handle = _handle_for(session, h)
        other = _handle_for(session, b)
        assert _wait_flag(handle, lt.torrent_flags.paused, True)
        assert _auto_managed(handle) is False
        # The non-paused torrent is managed by the queue again.
        assert _auto_managed(other) is True
    finally:
        session.shutdown()


def test_settings_put_without_queueing_flip_keeps_user_pause(tmp_path):
    """A plain engine settings PUT leaves a user-paused torrent paused."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        assert session.action(h, "pause") is True
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)

        session.update_engine_settings(_settings(download_limit_kib=500))
        session.update_engine_settings(
            _settings(download_limit_kib=400, queueing_enabled=False)
        )
        session.update_engine_settings(
            _settings(download_limit_kib=300, queueing_enabled=True)
        )

        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)
    finally:
        session.shutdown()


def test_user_paused_survives_engine_restart(tmp_path):
    """After a restart a user-paused torrent stays paused and unmanaged."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        b = _add_torrent(session, tmp_path, "b")
        assert session.action(h, "pause") is True
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)
    finally:
        session.shutdown()

    # A fresh EngineSession on the same state dir (engine restart).
    session2 = _make_session(tmp_path)
    session2.start()
    try:
        handle = _handle_for(session2, h)
        other = _handle_for(session2, b)
        assert handle is not None and other is not None
        # The marker survived through the meta file.
        assert session2._is_user_paused(h) is True
        assert session2._is_user_paused(b) is False
        assert _wait_flag(handle, lt.torrent_flags.paused, True)
        assert _auto_managed(handle) is False
        assert _wait_flag(other, lt.torrent_flags.paused, False)

        # And it keeps staying paused across queueing switches after the
        # restart.
        session2.update_engine_settings(_settings(queueing_enabled=False))
        session2.update_engine_settings(_settings(queueing_enabled=True))
        assert _paused(_handle_for(session2, h)) is True
        assert _auto_managed(_handle_for(session2, h)) is False
    finally:
        session2.shutdown()


def test_queueing_off_applies_to_restored_torrents(tmp_path):
    """Restored torrents follow queueing_enabled=false after a restart."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        session.update_engine_settings(_settings(queueing_enabled=False))
    finally:
        session.shutdown()

    session2 = _make_session(tmp_path)
    session2.start()
    try:
        handle = _handle_for(session2, h)
        assert handle is not None
        # Not auto-managed after the restart, but running (never paused).
        assert _auto_managed(handle) is False
        assert _wait_flag(handle, lt.torrent_flags.paused, False)
    finally:
        session2.shutdown()


def test_resume_and_force_start_clear_user_paused_marker(tmp_path):
    """The resume and force_start actions clear the user_paused marker."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        b = _add_torrent(session, tmp_path, "b")
        assert session.action(h, "pause") is True
        assert session.action(b, "pause") is True
        assert session._is_user_paused(h) is True
        assert session._is_user_paused(b) is True

        assert session.action(h, "resume") is True
        assert session.action(b, "force_start") is True
        assert session._is_user_paused(h) is False
        assert session._is_user_paused(b) is False

        # With the marker cleared, both torrents are queue-managed again.
        session.update_engine_settings(_settings(queueing_enabled=False))
        session.update_engine_settings(_settings(queueing_enabled=True))
        assert _wait_flag(
            _handle_for(session, h), lt.torrent_flags.auto_managed, True
        )
        assert _wait_flag(
            _handle_for(session, b), lt.torrent_flags.auto_managed, True
        )
    finally:
        session.shutdown()


def test_user_paused_marker_is_persisted_in_meta_file(tmp_path):
    """The meta/<hash>.json file carries the user_paused marker."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        meta_file = _state_dir(tmp_path) / "meta" / f"{h}.json"
        assert json.loads(meta_file.read_text())["user_paused"] is False

        session.action(h, "pause")
        assert json.loads(meta_file.read_text())["user_paused"] is True

        session.action(h, "resume")
        assert json.loads(meta_file.read_text())["user_paused"] is False
    finally:
        session.shutdown()


def test_resume_with_queueing_on_sets_auto_managed(tmp_path):
    """With queueing on, the resume action re-enables auto_managed."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        assert session.action(h, "pause") is True
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)

        assert session.action(h, "resume") is True
        handle = _handle_for(session, h)
        assert _wait_flag(handle, lt.torrent_flags.paused, False)
        assert _auto_managed(handle) is True
    finally:
        session.shutdown()


def test_resume_with_queueing_off_keeps_torrent_out_of_the_queue(tmp_path):
    """With queueing off, resume runs the torrent without auto_managed."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        assert session.action(h, "pause") is True
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)

        session.update_engine_settings(_settings(queueing_enabled=False))
        assert session.action(h, "resume") is True

        handle = _handle_for(session, h)
        assert _wait_flag(handle, lt.torrent_flags.paused, False)
        # The queue stays off for this torrent: resume must not set
        # auto_managed back while queueing_enabled is false.
        assert _auto_managed(handle) is False
        assert session._is_user_paused(h) is False
    finally:
        session.shutdown()


def test_resume_all_with_queueing_off_does_not_re_enable_the_queue(tmp_path):
    """resume_all with queueing off resumes torrents but leaves them unmanaged."""
    session = _make_session(tmp_path)
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "a")
        session.pause_all()
        assert _wait_flag(_handle_for(session, h), lt.torrent_flags.paused, True)

        session.update_engine_settings(_settings(queueing_enabled=False))
        session.resume_all()

        handle = _handle_for(session, h)
        assert _wait_flag(handle, lt.torrent_flags.paused, False)
        assert _auto_managed(handle) is False
        assert session._is_user_paused(h) is False

        # The marker is gone, so switching queueing on re-manages it.
        session.update_engine_settings(_settings(queueing_enabled=True))
        assert _wait_flag(
            _handle_for(session, h), lt.torrent_flags.auto_managed, True
        )
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 3. PeX: applied at construction, restart_required flips when it changes
# ---------------------------------------------------------------------------


def test_pex_applied_at_construction(tmp_path, monkeypatch):
    """A session built with pex=True loads the ut_pex extension."""
    calls: list[str] = []
    original = lt.session.add_extension

    def spy(self, extension):
        calls.append(extension)
        return original(self, extension)

    monkeypatch.setattr(lt.session, "add_extension", spy)
    session = _make_session(tmp_path)
    session.start()
    try:
        assert "ut_pex" in calls
    finally:
        session.shutdown()


def test_pex_not_applied_at_construction_when_disabled(tmp_path, monkeypatch):
    """A session built with pex=False does not load the ut_pex extension."""
    calls: list[str] = []
    original = lt.session.add_extension

    def spy(self, extension):
        calls.append(extension)
        return original(self, extension)

    monkeypatch.setattr(lt.session, "add_extension", spy)
    save(_state_dir(tmp_path), _settings(pex=False))
    session = _make_session(tmp_path)
    session.start()
    try:
        assert "ut_pex" not in calls
    finally:
        session.shutdown()


def test_restart_required_flips_when_pex_changes(tmp_path):
    """restart_required is true when the saved pex differs from the running session's."""
    session = _make_session(tmp_path)
    session.start()
    try:
        assert session.get_engine_status() is False
        session.update_engine_settings(_settings(pex=False))
        assert session.get_engine_status() is True
        session.update_engine_settings(_settings(pex=True))
        assert session.get_engine_status() is False
    finally:
        session.shutdown()


def test_restart_required_false_when_pex_unchanged(tmp_path):
    """restart_required stays false when a non-pex field changes."""
    session = _make_session(tmp_path)
    session.start()
    try:
        session.update_engine_settings(_settings(download_limit_kib=500))
        assert session.get_engine_status() is False
    finally:
        session.shutdown()


def test_pex_off_not_advertised_in_extension_handshake(tmp_path):
    """A session built with pex=False does not advertise ut_pex (BEP 10).

    With the old construction (lt.session(settings), flags=1) libtorrent's
    add_default_plugins loads ut_pex unconditionally, so this probe sees it
    despite pex=False -- this test fails on that code.
    """
    save(_state_dir(tmp_path), _settings(pex=False))
    session = _make_session(tmp_path, extra=dict(EPHEMERAL))
    session.start()
    try:
        h = _add_torrent(session, tmp_path, "pexoff")
        exts = _probe_advertised_extensions(session, h)
        assert "ut_pex" not in exts
        # ut_metadata must still be loaded for magnet metadata exchange.
        assert "ut_metadata" in exts
    finally:
        session.shutdown()


def test_pex_on_advertises_ut_pex_exactly_once(tmp_path, monkeypatch):
    """A session built with pex=True advertises ut_pex, added exactly once."""
    calls: list[str] = []
    original = lt.session.add_extension

    def spy(self, extension):
        calls.append(extension)
        return original(self, extension)

    monkeypatch.setattr(lt.session, "add_extension", spy)
    session = _make_session(tmp_path, extra=dict(EPHEMERAL))
    session.start()
    try:
        assert calls.count("ut_pex") == 1  # no second add on top of defaults
        h = _add_torrent(session, tmp_path, "pexon")
        exts = _probe_advertised_extensions(session, h)
        assert "ut_pex" in exts
        assert exts.count("ut_pex") == 1
    finally:
        session.shutdown()


def test_magnet_metadata_still_received_after_construction_change(tmp_path):
    """ut_metadata is added explicitly, so magnet metadata still arrives."""
    seed = _make_session(tmp_path / "seedside", extra=dict(EPHEMERAL))
    seed.start()
    try:
        h = _add_torrent(seed, tmp_path / "seedside", "mag")
        seed_port = seed.listen_port()
        assert seed_port is not None

        peer = _make_session(tmp_path / "peerside", extra=dict(EPHEMERAL))
        peer.start()
        try:
            hp = peer.add(
                magnet=f"magnet:?xt=urn:btih:{h}", category="movies", tag="mag"
            )
            peer.add_peer(hp, "127.0.0.1", seed_port)

            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                handle = _handle_for(peer, hp)
                assert handle is not None
                if handle.status().has_metadata:
                    break
                time.sleep(0.2)
            else:
                pytest.fail("magnet metadata was not received via ut_metadata")
        finally:
            peer.shutdown()
    finally:
        seed.shutdown()


# ---------------------------------------------------------------------------
# 4. Loading an old settings.json missing the new keys
# ---------------------------------------------------------------------------


def test_loading_old_settings_json_keeps_old_values(tmp_path):
    """An old settings.json keeps its values and fills the new keys from defaults."""
    state_dir = _state_dir(tmp_path)
    state_dir.mkdir(parents=True)
    # A settings.json saved before the new fields existed.
    (state_dir / "settings.json").write_text(json.dumps({
        "download_limit_kib": 500,
        "upload_limit_kib": 200,
        "max_active_downloads": 10,
        "max_active_seeds": 20,
        "max_active_torrents": 100,
        "listen_port": 7000,
        "dht": False,
        "lsd": False,
        "encryption": "require",
    }))

    settings = load(state_dir)

    assert settings.download_limit_kib == 500
    assert settings.upload_limit_kib == 200
    assert settings.max_active_downloads == 10
    assert settings.max_active_seeds == 20
    assert settings.max_active_torrents == 100
    assert settings.listen_port == 7000
    assert settings.dht is False
    assert settings.lsd is False
    assert settings.encryption == "require"
    # New keys filled from defaults.
    assert settings.pex is True
    assert settings.max_active_checking == 1
    assert settings.queueing_enabled is True
    assert settings.dont_count_slow_torrents is False
    assert settings.slow_download_kib == 2
    assert settings.slow_upload_kib == 2
    assert settings.inactivity_timer_seconds == 60


def test_loading_corrupt_file_falls_back_to_defaults(tmp_path):
    """A corrupt settings.json falls back to defaults."""
    state_dir = _state_dir(tmp_path)
    state_dir.mkdir(parents=True)
    (state_dir / "settings.json").write_text("{not valid json!!!}")

    settings = load(state_dir)

    assert settings == EngineSettings.defaults()


# ---------------------------------------------------------------------------
# 5. PUT rejects missing/unknown/out-of-range fields
# ---------------------------------------------------------------------------


def test_put_rejects_missing_new_field(tmp_path):
    """A PUT body missing a new required field is a 422."""
    client = TestClient(_make_app(tmp_path))
    body = _body()
    del body["pex"]
    resp = client.put("/engine/v1/settings", json=body, headers=AUTH)
    assert resp.status_code == 422


def test_put_rejects_unknown_key(tmp_path):
    """A PUT body with an unknown key is a 422."""
    client = TestClient(_make_app(tmp_path))
    body = _body()
    body["bogus"] = 1
    resp = client.put("/engine/v1/settings", json=body, headers=AUTH)
    assert resp.status_code == 422


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_active_checking": 0},
        {"max_active_checking": 101},
        {"slow_download_kib": -1},
        {"slow_download_kib": 100_001},
        {"slow_upload_kib": -1},
        {"slow_upload_kib": 100_001},
        {"inactivity_timer_seconds": 0},
        {"inactivity_timer_seconds": 3601},
    ],
)
def test_put_rejects_out_of_range(tmp_path, overrides):
    """Out-of-range new fields are a 422."""
    client = TestClient(_make_app(tmp_path))
    resp = client.put("/engine/v1/settings", json=_body(**overrides), headers=AUTH)
    assert resp.status_code == 422


def test_put_round_trips_new_fields(tmp_path):
    """A full PUT body with the new fields returns 200 and persists."""
    client = TestClient(_make_app(tmp_path))
    body = _body(
        pex=False,
        max_active_checking=7,
        queueing_enabled=False,
        dont_count_slow_torrents=True,
        slow_download_kib=10,
        slow_upload_kib=20,
        inactivity_timer_seconds=120,
    )
    resp = client.put("/engine/v1/settings", json=body, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == body

    resp2 = client.get("/engine/v1/settings", headers=AUTH)
    assert resp2.status_code == 200
    assert resp2.json() == body


# ---------------------------------------------------------------------------
# 6. App passthrough: returns and accepts the new fields
# ---------------------------------------------------------------------------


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
    _login_as(client, Role.ADMIN, name="Admin99a")
    return client


@pytest.fixture(autouse=True)
def _clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


class _RecordingClient:
    """A minimal EmbeddedEngineClient stand-in for route tests."""

    def __init__(
        self,
        *,
        settings: EngineSettings | None = None,
        restart_required: bool = False,
    ) -> None:
        self.settings_received: EngineSettings | None = None
        self._settings = settings
        self._restart_required = restart_required
        self.closed = False

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def get_engine_settings(self) -> EngineSettings:
        if self._settings is None:
            return EngineSettings.defaults()
        return self._settings

    def get_engine_status(self) -> bool:
        return self._restart_required

    def put_engine_settings(self, settings: EngineSettings) -> EngineSettings:
        self.settings_received = settings
        if self._settings is None:
            return EngineSettings.defaults()
        return self._settings


def _save_embedded_config(test_client):
    response = test_client.put(
        "/api/v1/download-client",
        json={
            "base_url": "http://engine:8080",
            "kind": "embedded",
            "username": "",
            "password": ENGINE_TOKEN,
            "enabled": True,
        },
    )
    assert response.status_code == 200


def _use_engine_client(test_client, fake):
    test_client.app.dependency_overrides[get_embedded_factory] = lambda: (
        lambda u, k, p: fake
    )


def test_app_passthrough_get_returns_new_fields(admin):
    """GET /api/v1/download-client/engine-settings returns the new fields."""
    _save_embedded_config(admin)
    fake = _RecordingClient(settings=_settings())
    _use_engine_client(admin, fake)

    response = admin.get("/api/v1/download-client/engine-settings")

    assert response.status_code == 200
    body = response.json()
    assert body["pex"] is True
    assert body["max_active_checking"] == 1
    assert body["queueing_enabled"] is True
    assert body["dont_count_slow_torrents"] is False
    assert body["slow_download_kib"] == 2
    assert body["slow_upload_kib"] == 2
    assert body["inactivity_timer_seconds"] == 60
    assert body["restart_required"] is False
    assert fake.closed


def test_app_passthrough_get_exposes_restart_flag(admin):
    """GET /api/v1/download-client/engine-settings exposes the restart flag."""
    _save_embedded_config(admin)
    fake = _RecordingClient(settings=_settings(), restart_required=True)
    _use_engine_client(admin, fake)

    response = admin.get("/api/v1/download-client/engine-settings")

    assert response.status_code == 200
    assert response.json()["restart_required"] is True


def test_app_passthrough_put_accepts_new_fields(admin):
    """PUT /api/v1/download-client/engine-settings accepts the new fields."""
    _save_embedded_config(admin)
    custom = _settings(
        pex=False,
        max_active_checking=7,
        queueing_enabled=False,
        dont_count_slow_torrents=True,
        slow_download_kib=10,
        slow_upload_kib=20,
        inactivity_timer_seconds=120,
    )
    fake = _RecordingClient(settings=custom)
    _use_engine_client(admin, fake)

    response = admin.put(
        "/api/v1/download-client/engine-settings",
        json=custom.model_dump(),
    )

    assert response.status_code == 200
    assert fake.settings_received == custom
    assert response.json()["pex"] is False
    assert response.json()["restart_required"] is False


def test_app_passthrough_put_422_missing_new_field(admin):
    """PUT /api/v1/download-client/engine-settings rejects a missing new field."""
    _save_embedded_config(admin)
    body = _body()
    del body["pex"]

    response = admin.put(
        "/api/v1/download-client/engine-settings",
        json=body,
    )

    assert response.status_code == 422
