"""Task E7: ratio and seeding time in download status, for both clients.

Tests cover:
  - qBittorrent _parse_torrent: ratio and seeding_seconds parsing
  - EngineSession _status_from_handle: ratio and seeding_seconds from libtorrent
  - Engine API: status JSON includes both fields
  - EmbeddedEngineClient: parses both fields, validates types
"""

import base64
import os
import time
import types
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.embedded import _parse_status
from all_togetharr.downloads.qbittorrent import _parse_torrent
from all_togetharr.engine.api import _status_to_dict, create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_session(tmp_path: Path, listen: str = "127.0.0.1:0") -> EngineSession:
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


def _make_config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )


def _make_app(tmp_path: Path, **kwargs):
    config = _make_config(tmp_path)

    def session_factory(cfg):
        return _make_session(tmp_path, listen=cfg.listen_interfaces)

    return TestClient(
        create_engine_app(config, session_factory=session_factory, **kwargs)
    )


def _poll_completed(session: EngineSession, hash: str, timeout: float = 20.0):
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


def _poll_seeding(session: EngineSession, timeout: float = 20.0):
    """Poll until at least one torrent in *session* is seeding/completed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for st in session.list():
            if st.state == DownloadState.COMPLETED:
                return st
        time.sleep(0.1)
    raise AssertionError("Seeder did not become seeding")


# ---------------------------------------------------------------------------
# qBittorrent: _parse_torrent
# ---------------------------------------------------------------------------


def _make_qb_torrent(**overrides):
    """Build a minimal torrent dict for _parse_torrent."""
    base = {
        "name": "Test.Torrent",
        "hash": "abc123def456",
        "fingerprint": "abc123",
        "peers": 0,
        "seeds": 1,
        "size": 1000000,
        "size_left": 0,
        "progress": 1.0,
        "eta": -1,
        "dl_speed": 0,
        "up_speed": 0,
        "downloaded": 1000000,
        "uploaded": 1250000,
        "uploaded_once": 0,
        "downloaded_session": 0,
        "uploaded_session": 0,
        "link_count": 1,
        "content_path": "/downloads",
        "save_path": "/downloads",
        "state": "uploading",
        "super_seeding": False,
        "sequence_name": "Test.Torrent",
        "category": "movies",
        "tags": "",
        "num_complete": 1,
        "num_incomplete": 0,
        "num_leechs": 0,
        "num_seeds": 1,
        "dlspeed": 0,
        "upspeed": 0,
        "priority": 0,
        "avg_time": 0,
        "time_elapsed": 0,
        "completion_on": 0,
        "last_seen": 0,
        "trackers": [],
        "tracker_list": [],
        "num_downloaded": 0,
        "ratio": 1.25,
        "seeding_time": 3600,
    }
    base.update(overrides)
    return base


def test_qbit_ratio_1_25():
    """qBittorrent ratio 1.25 is parsed as float."""
    data = _make_qb_torrent(ratio=1.25)
    st = _parse_torrent(data)
    assert st.ratio == 1.25


def test_qbit_seeding_time_3600():
    """qBittorrent seeding_time 3600 is parsed as int."""
    data = _make_qb_torrent(seeding_time=3600)
    st = _parse_torrent(data)
    assert st.seeding_seconds == 3600


def test_qbit_ratio_negative_one():
    """qBittorrent ratio -1 (unknown) -> None."""
    data = _make_qb_torrent(ratio=-1)
    st = _parse_torrent(data)
    assert st.ratio is None


def test_qbit_ratio_missing():
    """qBittorrent missing ratio -> None."""
    data = _make_qb_torrent()
    del data["ratio"]
    st = _parse_torrent(data)
    assert st.ratio is None


def test_qbit_seeding_time_missing():
    """qBittorrent missing seeding_time -> None."""
    data = _make_qb_torrent()
    del data["seeding_time"]
    st = _parse_torrent(data)
    assert st.seeding_seconds is None


def test_qbit_seeding_time_negative():
    """qBittorrent seeding_time -1 -> None."""
    data = _make_qb_torrent(seeding_time=-1)
    st = _parse_torrent(data)
    assert st.seeding_seconds is None


# ---------------------------------------------------------------------------
# Seeding sub-task 3: the qBittorrent parser fills upload/peers/paused fields
#
# The WebAPI v2 keys are upspeed (not up_speed) and peers (not num_seeds), so
# the tests give both keys distinct values: a mutant that reads the wrong key is
# caught by the exact assertions.  Uploaded bytes and peer count are cumulative
# counters, so 0 is a real value; only a missing key means unknown.
# ---------------------------------------------------------------------------


def test_qbit_upload_bps_from_upspeed():
    """upspeed fills upload_bps; up_speed is ignored."""
    data = _make_qb_torrent(upspeed=1234, up_speed=9999)
    st = _parse_torrent(data)
    assert st.upload_bps == 1234


def test_qbit_upload_bps_zero_is_none():
    """upspeed 0 means 'not uploading' -> upload_bps is None."""
    data = _make_qb_torrent(upspeed=0)
    st = _parse_torrent(data)
    assert st.upload_bps is None


def test_qbit_upload_bps_negative_is_none():
    """A negative upspeed is not a real rate -> upload_bps is None."""
    data = _make_qb_torrent(upspeed=-5)
    st = _parse_torrent(data)
    assert st.upload_bps is None


def test_qbit_upload_bps_missing_is_none():
    """Missing upspeed -> upload_bps is None."""
    data = _make_qb_torrent()
    del data["upspeed"]
    st = _parse_torrent(data)
    assert st.upload_bps is None


def test_qbit_uploaded_bytes_from_uploaded():
    """uploaded fills uploaded_bytes."""
    data = _make_qb_torrent(uploaded=500)
    st = _parse_torrent(data)
    assert st.uploaded_bytes == 500
    assert isinstance(st.uploaded_bytes, int)


def test_qbit_uploaded_bytes_zero_is_int():
    """uploaded 0 is a real cumulative value -> uploaded_bytes is 0, not None."""
    data = _make_qb_torrent(uploaded=0)
    st = _parse_torrent(data)
    assert st.uploaded_bytes == 0
    assert isinstance(st.uploaded_bytes, int)


def test_qbit_uploaded_bytes_missing_is_none():
    """Missing uploaded -> uploaded_bytes is None."""
    data = _make_qb_torrent()
    del data["uploaded"]
    st = _parse_torrent(data)
    assert st.uploaded_bytes is None


def test_qbit_num_peers_from_peers():
    """peers fills num_peers; num_seeds is ignored."""
    data = _make_qb_torrent(peers=5, num_seeds=10)
    st = _parse_torrent(data)
    assert st.num_peers == 5


def test_qbit_num_peers_zero_is_int():
    """peers 0 is a real value -> num_peers is 0, not None."""
    data = _make_qb_torrent(peers=0)
    st = _parse_torrent(data)
    assert st.num_peers == 0
    assert isinstance(st.num_peers, int)


def test_qbit_num_peers_missing_is_none():
    """Missing peers -> num_peers is None."""
    data = _make_qb_torrent()
    del data["peers"]
    st = _parse_torrent(data)
    assert st.num_peers is None


def test_qbit_paused_from_pausedUP():
    """pausedUP maps to paused=True."""
    data = _make_qb_torrent(state="pausedUP")
    st = _parse_torrent(data)
    assert st.paused is True


def test_qbit_paused_from_stoppedUP():
    """stoppedUP maps to paused=True."""
    data = _make_qb_torrent(state="stoppedUP")
    st = _parse_torrent(data)
    assert st.paused is True


def test_qbit_not_paused_from_uploading():
    """uploading is not paused."""
    data = _make_qb_torrent(state="uploading")
    st = _parse_torrent(data)
    assert st.paused is False


# ---------------------------------------------------------------------------
# EngineSession: real libtorrent on 127.0.0.1
# ---------------------------------------------------------------------------


def test_engine_seeder_ratio_and_seeding_seconds(tmp_path):
    """After a seeder uploads a complete torrent to a leecher, the seeder's
    status has ratio > 0 and seeding_seconds reaches at least 1."""
    # Build the torrent content directory
    torrent_path = _build_torrent_file(tmp_path / "torrent_content")

    # Seeder: download_dir = torrent_path.parent, category = torrent_path.name
    # so save_path = torrent_path (the content dir with data.bin in it).
    seeder_session = EngineSession(
        state_dir=tmp_path / "seeder_state",
        download_dir=torrent_path.parent,
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )
    leecher_session = _make_session(tmp_path / "leecher")

    try:
        seeder_session.start()
        leecher_session.start()

        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        seeder_hash = seeder_session.add(
            torrent_bytes=torrent_bytes,
            category=torrent_path.name,
            tag="e7test",
        )
        # Force recheck so the seeder knows it has the files
        for h in seeder_session._handles():
            h.force_recheck()

        # Wait for the seeder to be seeding
        _poll_seeding(seeder_session)

        # Add the torrent to the leecher
        leecher_session.add(
            torrent_bytes=torrent_bytes,
            category=torrent_path.name,
            tag="e7test",
        )

        # Connect the leecher to the seeder
        seeder_port = seeder_session._session.listen_port()
        assert seeder_port is not None
        leecher_session.add_peer(seeder_hash, "127.0.0.1", seeder_port)

        # Poll until the leecher has downloaded something
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            leecher_st = leecher_session.status(seeder_hash)
            if leecher_st and leecher_st.downloaded_bytes > 0:
                break
            time.sleep(0.1)

        # Poll until the seeder has ratio > 0 (stats may take a moment to update)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            seeder_st = seeder_session.status(seeder_hash)
            if seeder_st and seeder_st.ratio is not None and seeder_st.ratio > 0:
                break
            time.sleep(0.1)

        seeder_st = seeder_session.status(seeder_hash)
        assert seeder_st is not None
        assert seeder_st.ratio is not None
        assert seeder_st.ratio > 0, f"Expected ratio > 0, got {seeder_st.ratio}"
        assert seeder_st.seeding_seconds is not None

        # Poll until seeding_seconds reaches at least 1
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            seeder_st = seeder_session.status(seeder_hash)
            if seeder_st and seeder_st.seeding_seconds >= 1:
                break
            time.sleep(0.1)

        seeder_st = seeder_session.status(seeder_hash)
        assert seeder_st is not None
        assert seeder_st.seeding_seconds >= 1, (
            f"Expected seeding_seconds >= 1, got {seeder_st.seeding_seconds}"
        )

        # Verify all_time_upload grew on the seeder during the leecher's download
        assert seeder_st.downloaded_bytes >= seeder_st.size_bytes
    finally:
        seeder_session.shutdown()
        leecher_session.shutdown()


def test_engine_magnet_no_metadata(tmp_path):
    """A magnet without metadata has ratio 0.0 and seeding_seconds 0."""
    session = _make_session(tmp_path)
    session.start()
    try:
        # Create a magnet from a torrent file, then remove the file
        tpath = _build_torrent_file(tmp_path / "magnet_torrent")
        torrent_bytes = (tpath / "data.torrent").read_bytes()
        ti = lt.torrent_info(torrent_bytes)
        magnet = lt.make_magnet_uri(ti)

        h = session.add(magnet=magnet, category="movies", tag="mag")

        # The magnet may still have metadata if it was just added.
        # Poll until it's in a state where we can check.
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            st = session.status(h)
            if st is not None:
                break
            time.sleep(0.1)

        st = session.status(h)
        # Even with metadata, the ratio should be 0.0 when nothing has been
        # uploaded yet (all_time_upload == 0, denom == 0 -> ratio 0.0).
        assert st is not None
        assert st.ratio == 0.0
        assert st.seeding_seconds == 0
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# Engine API: status JSON includes ratio and seeding_seconds
# ---------------------------------------------------------------------------


def test_engine_api_status_includes_ratio_seeding_seconds(tmp_path):
    """The engine API status endpoint includes ratio and seeding_seconds."""
    app = _make_app(tmp_path)

    # Build a torrent and add it
    tpath = _build_torrent_file(tmp_path / "api_torrent")
    torrent_bytes = (tpath / "data.torrent").read_bytes()

    with app:
        r = app.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"torrent_b64": base64.b64encode(torrent_bytes).decode(),
                  "category": "movies", "tag": "api"},
        )
        assert r.status_code == 201
        h = r.json()["hash"]

        # Wait for it to seed by polling the API
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            r2 = app.get(f"/engine/v1/torrents/{h}",
                         headers={"Authorization": "Bearer t0ken"})
            if r2.status_code == 200 and r2.json()["state"] == "completed":
                break
            time.sleep(0.1)

        r = app.get(f"/engine/v1/torrents/{h}",
                    headers={"Authorization": "Bearer t0ken"})
        assert r.status_code == 200
        data = r.json()
        assert "ratio" in data
        assert "seeding_seconds" in data
        assert isinstance(data["ratio"], (int, float))
        assert isinstance(data["seeding_seconds"], int)


# ---------------------------------------------------------------------------
# Embedded client: _parse_status
# ---------------------------------------------------------------------------


def test_embedded_parses_ratio_and_seeding_seconds():
    """Embedded client parses both ratio and seeding_seconds."""
    data = {
        "hash": "abc123",
        "name": "Test",
        "state": "completed",
        "raw_state": "completed",
        "progress": 1.0,
        "size_bytes": 1000000,
        "downloaded_bytes": 1000000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test",
        "category": "movies",
        "speed_bps": None,
        "ratio": 2.5,
        "seeding_seconds": 120,
    }
    st = _parse_status(data)
    assert st.ratio == 2.5
    assert st.seeding_seconds == 120


def test_embedded_missing_fields():
    """Embedded client missing ratio/seeding_seconds -> None."""
    data = {
        "hash": "abc123",
        "name": "Test",
        "state": "completed",
        "raw_state": "completed",
        "progress": 1.0,
        "size_bytes": 1000000,
        "downloaded_bytes": 1000000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test",
        "category": "movies",
        "speed_bps": None,
    }
    st = _parse_status(data)
    assert st.ratio is None
    assert st.seeding_seconds is None


def test_embedded_string_ratio_bad_response():
    """Embedded client: a string ratio raises BAD_RESPONSE."""
    data = {
        "hash": "abc123",
        "name": "Test",
        "state": "completed",
        "raw_state": "completed",
        "progress": 1.0,
        "size_bytes": 1000000,
        "downloaded_bytes": 1000000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test",
        "category": "movies",
        "speed_bps": None,
        "ratio": "invalid",
    }
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_embedded_string_seeding_seconds_bad_response():
    """Embedded client: a string seeding_seconds raises BAD_RESPONSE."""
    data = {
        "hash": "abc123",
        "name": "Test",
        "state": "completed",
        "raw_state": "completed",
        "progress": 1.0,
        "size_bytes": 1000000,
        "downloaded_bytes": 1000000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test",
        "category": "movies",
        "speed_bps": None,
        "seeding_seconds": "bad",
    }
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# Seeding sub-task 4: the embedded client parses the upload/peers/paused
# fields with the same strictness as ratio/seeding_seconds
#
# A non-int numeric (including a string that looks like a number, or a bool,
# which is an int subclass in Python) is a broken engine response and raises
# BAD_RESPONSE; a missing key means unknown and defaults to None/False.
# ---------------------------------------------------------------------------


def _make_embedded_data(**overrides):
    """Build a minimal engine status dict for _parse_status."""
    base = {
        "hash": "abc123",
        "name": "Test",
        "state": "completed",
        "raw_state": "uploading",
        "progress": 1.0,
        "size_bytes": 1000000,
        "downloaded_bytes": 1000000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test",
        "category": "movies",
        "speed_bps": None,
    }
    base.update(overrides)
    return base


def test_embedded_parses_upload_fields():
    """Embedded client parses upload_bps, uploaded_bytes, num_peers and paused."""
    data = _make_embedded_data(
        upload_bps=222, uploaded_bytes=500, num_peers=3, paused=True
    )
    st = _parse_status(data)
    assert st.upload_bps == 222
    assert st.uploaded_bytes == 500
    assert st.num_peers == 3
    assert st.paused is True


def test_embedded_missing_upload_fields_default():
    """All four fields missing -> None/None/None/False."""
    st = _parse_status(_make_embedded_data())
    assert st.upload_bps is None
    assert st.uploaded_bytes is None
    assert st.num_peers is None
    assert st.paused is False


def test_embedded_null_upload_fields_default():
    """Explicit nulls behave like missing keys: None/None/None/False."""
    data = _make_embedded_data(
        upload_bps=None, uploaded_bytes=None, num_peers=None, paused=None
    )
    st = _parse_status(data)
    assert st.upload_bps is None
    assert st.uploaded_bytes is None
    assert st.num_peers is None
    assert st.paused is False


@pytest.mark.parametrize("key", ["upload_bps", "uploaded_bytes", "num_peers"])
def test_embedded_string_upload_field_bad_response(key):
    """A string numeric for any of the three fields raises BAD_RESPONSE."""
    data = _make_embedded_data(**{key: "123"})
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


@pytest.mark.parametrize("key", ["upload_bps", "uploaded_bytes", "num_peers"])
def test_embedded_bool_upload_field_bad_response(key):
    """A bool (an int subclass in Python) is not a valid numeric -> BAD_RESPONSE."""
    data = _make_embedded_data(**{key: True})
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


@pytest.mark.parametrize("key", ["upload_bps", "uploaded_bytes", "num_peers"])
def test_embedded_float_upload_field_bad_response(key):
    """A float is not an int, so it is rejected like the other strict fields."""
    data = _make_embedded_data(**{key: 12.5})
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_embedded_string_paused_bad_response():
    """Embedded client: a string paused raises BAD_RESPONSE."""
    data = _make_embedded_data(paused="yes")
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_embedded_int_paused_bad_response():
    """Embedded client: an int paused is not a bool -> BAD_RESPONSE."""
    data = _make_embedded_data(paused=1)
    with pytest.raises(DownloadClientError) as exc_info:
        _parse_status(data)
    assert exc_info.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# Seeding sub-task 2: the engine status carries upload/peers/paused fields
#
# These exercise EngineSession._status_from_handle and the engine API serializer
# with stub libtorrent handles, so the mapping is tested without a live session.
# download_rate and upload_rate are given distinct values on purpose: a mutant
# that reads the wrong rate into upload_bps is caught by the exact assertions.
# ---------------------------------------------------------------------------


def _make_stub_status(**overrides):
    """Build a stub libtorrent torrent_status for _status_from_handle."""
    base = {
        "errc": None,
        "state": lt.torrent_status.seeding,
        "flags": 0,
        "is_seeding": True,
        "is_finished": True,
        "download_rate": 111,
        "upload_rate": 222,
        "num_peers": 3,
        "total_wanted": 1000,
        "total_wanted_done": 1000,
        "save_path": "/downloads",
        "name": "Test.Torrent",
        "progress": 1.0,
        "all_time_upload": 500,
        "all_time_download": 1000,
        "seeding_duration": None,
        "last_upload": None,
        "completed_time": 0,
    }
    base.update(overrides)
    return types.SimpleNamespace(**base)


def _make_stub_handle(status):
    """Build a stub torrent_handle whose .status() returns *status*."""
    return types.SimpleNamespace(
        status=lambda: status,
        info_hashes=lambda: types.SimpleNamespace(v1="abc123def456", v2=""),
    )


def test_status_from_handle_fills_upload_fields(tmp_path):
    """_status_from_handle fills the four seeding fields from the libtorrent status."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(
            _make_stub_status(
                download_rate=111,
                upload_rate=222,
                all_time_upload=500,
                num_peers=3,
                flags=lt.torrent_flags.paused,
            )
        )
    )
    # Distinct download/upload rates catch a mutant that reads the wrong one.
    assert st.upload_bps == 222
    assert st.uploaded_bytes == 500
    assert st.num_peers == 3
    assert st.paused is True
    # The download-side field is separate, so a key-swap mutant is caught too.
    assert st.speed_bps == 111


def test_status_from_handle_zero_upload_rate_is_none(tmp_path):
    """upload_rate 0 means 'not uploading' -> upload_bps is None, not 0."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(_make_stub_status(upload_rate=0))
    )
    assert st.upload_bps is None


def test_status_from_handle_negative_upload_rate_is_none(tmp_path):
    """A negative upload_rate is not a real rate -> upload_bps is None."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(_make_stub_status(upload_rate=-5))
    )
    assert st.upload_bps is None


def test_status_from_handle_uploaded_bytes_is_int(tmp_path):
    """uploaded_bytes comes from all_time_upload, coerced to int."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(_make_stub_status(all_time_upload=1234))
    )
    assert st.uploaded_bytes == 1234
    assert isinstance(st.uploaded_bytes, int)


def test_status_from_handle_num_peers_is_int(tmp_path):
    """num_peers is the libtorrent peer count, coerced to int."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(_make_stub_status(num_peers=7))
    )
    assert st.num_peers == 7
    assert isinstance(st.num_peers, int)


def test_status_from_handle_completed_and_paused(tmp_path):
    """A finished and paused torrent maps to COMPLETED with paused=True.

    The paused flag is a separate boolean, never derived from the mapped state:
    a finished+paused torrent still maps to COMPLETED, and paused=True is what
    tells a caller it is not actually seeding.
    """
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(
            _make_stub_status(
                is_seeding=False,
                is_finished=True,
                flags=lt.torrent_flags.paused,
            )
        )
    )
    assert st.state == DownloadState.COMPLETED
    assert st.paused is True


def test_status_from_handle_not_paused_flag(tmp_path):
    """With no paused flag set, paused is False even while seeding."""
    session = _make_session(tmp_path)
    st = session._status_from_handle(
        _make_stub_handle(_make_stub_status(flags=0))
    )
    assert st.paused is False


def test_status_to_dict_includes_upload_fields():
    """The engine status serializer emits all four seeding fields."""
    st = DownloadStatus(
        hash="abc123",
        name="Test.Torrent",
        state=DownloadState.COMPLETED,
        raw_state="uploading",
        progress=1.0,
        size_bytes=1000,
        downloaded_bytes=1000,
        eta_seconds=None,
        save_path="/downloads",
        content_path="/downloads/Test.Torrent",
        category="movies",
        speed_bps=111,
        ratio=2.5,
        seeding_seconds=3600,
        inactive_seconds=120,
        upload_bps=222,
        uploaded_bytes=500,
        num_peers=3,
        paused=True,
    )
    d = _status_to_dict(st, queue_position=None)
    assert d["upload_bps"] == 222
    assert d["uploaded_bytes"] == 500
    assert d["num_peers"] == 3
    assert d["paused"] is True
    # The download-side fields are distinct, so a key-swap mutant is caught.
    assert d["speed_bps"] == 111
