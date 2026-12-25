"""Tests for the engine HTTP API (Task 87b)."""

import base64
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import libtorrent as lt
import pytest
from fastapi.testclient import TestClient

from all_togetharr import __version__
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession

# ---------------------------------------------------------------------------
# Helpers copied from test_task87a_engine_session.py
# ---------------------------------------------------------------------------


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


def _poll_state(session: EngineSession, hash: str, state: DownloadState, timeout: float = 10.0):
    """Poll until the torrent reaches *state*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = session.status(hash)
        if st is not None and st.state == state:
            return st
        time.sleep(0.1)
    raise AssertionError(f"Torrent did not reach {state}")


def _expected_status_keys() -> set[str]:
    """The exact engine status keys: DownloadStatus fields plus queue_position."""
    import dataclasses

    keys = {f.name for f in dataclasses.fields(DownloadStatus)}
    # queue_position is added by the engine API layer, not in DownloadStatus
    keys.add("queue_position")
    return keys


def _make_config(tmp_path: Path) -> EngineConfig:
    """Build an EngineConfig pointing at tmp_path dirs."""
    return EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )


def _make_app(tmp_path: Path, **kwargs):
    """Create a TestClient wrapping create_engine_app with test config."""
    config = _make_config(tmp_path)

    def session_factory(cfg):
        return _make_session(tmp_path, listen=cfg.listen_interfaces)

    return TestClient(
        create_engine_app(config, session_factory=session_factory, **kwargs)
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def app(tmp_path):
    """A TestClient with a real EngineSession (no mock transport)."""
    with _make_app(tmp_path) as client:
        yield client


@pytest.fixture()
def torrent_path(tmp_path):
    """Build a test torrent and return its path."""
    return _build_torrent_file(tmp_path / "torrent_data")


@pytest.fixture()
def torrent_b64(torrent_path):
    """Return the .torrent file as base64."""
    return base64.b64encode((torrent_path / "data.torrent").read_bytes()).decode()


# ---------------------------------------------------------------------------
# Auth and basics
# ---------------------------------------------------------------------------


def test_health_no_auth(app):
    """Health endpoint is public."""
    r = app.get("/engine/v1/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_health_with_auth(app):
    """Health also works with auth."""
    r = app.get("/engine/v1/health", headers={"Authorization": "Bearer t0ken"})
    assert r.status_code == 200


def test_version_no_auth(app):
    """Version endpoint requires auth."""
    r = app.get("/engine/v1/version")
    assert r.status_code == 401
    assert r.json() == {"detail": "Unauthorized"}


def test_version_with_auth(app):
    """Version returns version string with libtorrent."""
    r = app.get("/engine/v1/version", headers={"Authorization": "Bearer t0ken"})
    assert r.status_code == 200
    data = r.json()
    assert "version" in data
    assert f"all-togetharr-engine/{__version__}" in data["version"]
    assert "libtorrent/" in data["version"]


def test_torrents_no_auth(app):
    """Torrents endpoint requires auth."""
    r = app.get("/engine/v1/torrents")
    assert r.status_code == 401


def test_torrents_wrong_auth(app):
    """Wrong token gives 401."""
    r = app.get("/engine/v1/torrents", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401


def test_no_bearer_prefix(app):
    """Missing Bearer prefix gives 401."""
    r = app.get("/engine/v1/torrents", headers={"Authorization": "t0ken"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# Add and complete
# ---------------------------------------------------------------------------


def test_add_and_get_torrent(app, torrent_b64):
    """POST torrent_b64 → 201 with hash, then GET it back."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    assert r.status_code == 201
    data = r.json()
    assert "hash" in data
    h = data["hash"]

    r2 = app.get(f"/engine/v1/torrents/{h}", headers={"Authorization": "Bearer t0ken"})
    assert r2.status_code == 200
    assert r2.json()["hash"] == h
    assert r2.json()["category"] == "movies"


def test_add_and_list_by_tag(app, torrent_b64):
    """Add a torrent, then list with tag filter."""
    app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    r = app.get("/engine/v1/torrents?tag=test", headers={"Authorization": "Bearer t0ken"})
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 1
    assert items[0]["category"] == "movies"


def test_add_and_complete(app, torrent_b64, torrent_path, tmp_path):
    """Add a torrent, connect a seeder, poll until completed."""
    engine = app.app.state.engine

    # Create a seeder that saves to the same directory as the original data.bin
    # so libtorrent verifies the pieces immediately.
    seeder = EngineSession(
        state_dir=tmp_path / "seeder_state",
        download_dir=torrent_path.parent,
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )
    seeder.start()
    try:
        # Use torrent_path.name as category so save_path = torrent_path
        seeder_hash = seeder.add(
            torrent_bytes=base64.b64decode(torrent_b64),
            category=torrent_path.name,
            tag="seed",
        )
        # Force recheck so libtorrent verifies the existing data.bin
        for h in seeder._handles():
            h.force_recheck()

        # Wait for seeder to be seeding
        _poll_state(seeder, seeder_hash, DownloadState.COMPLETED, timeout=10.0)

        # Now add via the API (app session) with the same category
        r = app.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"torrent_b64": torrent_b64, "category": torrent_path.name, "tag": "test"},
        )
        assert r.status_code == 201
        h = r.json()["hash"]

        # Connect app session to seeder session
        lt_session = seeder._session
        if lt_session is not None:
            port = lt_session.listen_port()
            if port:
                engine.add_peer(h, "127.0.0.1", port)

        # Also connect seeder to app
        app_lt_session = engine._session
        if app_lt_session is not None:
            app_port = app_lt_session.listen_port()
            if app_port:
                seeder.add_peer(seeder_hash, "127.0.0.1", app_port)

        # Poll until completed
        _poll_completed(engine, h, timeout=20.0)

        # The exact key set must hold for a completed (unqueued) torrent too:
        # libtorrent reports queue position -1, which the API maps to null.
        r2 = app.get(f"/engine/v1/torrents/{h}", headers={"Authorization": "Bearer t0ken"})
        assert r2.status_code == 200
        completed = r2.json()
        assert set(completed.keys()) == _expected_status_keys()
        assert completed["queue_position"] is None

        r3 = app.get("/engine/v1/torrents", headers={"Authorization": "Bearer t0ken"})
        assert r3.status_code == 200
        listed = {item["hash"]: item for item in r3.json()["items"]}[h]
        assert set(listed.keys()) == _expected_status_keys()
        assert listed["queue_position"] is None
    finally:
        seeder.shutdown()


def test_add_magnet(app, tmp_path):
    """Add via magnet URI."""
    # Build a torrent, get its magnet URI
    tpath = _build_torrent_file(tmp_path / "magnet_torrent")
    torrent_bytes = (tpath / "data.torrent").read_bytes()
    ti = lt.torrent_info(torrent_bytes)
    info_hash = ti.info_hashes()
    magnet = lt.make_magnet_uri(ti)

    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"magnet": magnet, "category": "movies", "tag": "mag"},
    )
    assert r.status_code == 201
    assert r.json()["hash"] == str(info_hash.v1)


# ---------------------------------------------------------------------------
# Duplicates and validation
# ---------------------------------------------------------------------------


def test_duplicate_add(app, torrent_b64):
    """Adding the same torrent twice → 409."""
    app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "Torrent already added"


def test_two_sources_422(app):
    """Two sources → 422."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={
            "torrent_b64": "dGVzdA==",
            "magnet": "magnet:?xt=abc",
            "category": "movies",
            "tag": "test",
        },
    )
    assert r.status_code == 422


def test_no_source_422(app):
    """No source → 422."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"category": "movies", "tag": "test"},
    )
    assert r.status_code == 422


def test_bad_tag_422(app):
    """Bad tag → 422."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": "dGVzdA==", "category": "movies", "tag": "bad tag!"},
    )
    assert r.status_code == 422


def test_bad_category_422(app):
    """Bad category → 422."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": "dGVzdA==", "category": "bad cat!", "tag": "test"},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# URL adds
# ---------------------------------------------------------------------------


def _mock_torrent_transport(torrent_path: Path):
    """Return an httpx.MockTransport that serves .torrent bytes on any URL."""
    torrent_bytes = (torrent_path / "data.torrent").read_bytes()

    def handler(request):
        return httpx.Response(200, content=torrent_bytes)

    return httpx.MockTransport(handler)


def _mock_magnet_redirect_transport(magnet_uri: str):
    """Return a MockTransport that 302-redirects to a magnet URI."""
    def handler(request):
        return httpx.Response(302, headers={"Location": magnet_uri})

    return httpx.MockTransport(handler)


def _mock_500_transport():
    """Return a MockTransport that returns 500."""
    def handler(request):
        return httpx.Response(500)

    return httpx.MockTransport(handler)


def test_url_add_200(app, tmp_path, torrent_path):
    """URL with 200 .torrent bytes → 201."""
    transport = _mock_torrent_transport(torrent_path)
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/torrent.torrent", "category": "movies", "tag": "url"},
        )
        assert r.status_code == 201
        assert "hash" in r.json()


def test_url_add_302_to_magnet(app, tmp_path, torrent_path):
    """URL 302 to magnet → 201 with magnet hash."""
    # Build a torrent, get its infohash
    _build_torrent_file(tmp_path / "magnet_torrent")
    torrent_bytes = (tmp_path / "magnet_torrent" / "data.torrent").read_bytes()
    ti = lt.torrent_info(torrent_bytes)
    info_hash = str(ti.info_hashes().v1)
    magnet_uri = f"magnet:?xt=urn:btih:{info_hash}"

    transport = _mock_magnet_redirect_transport(magnet_uri)
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/redirect", "category": "movies", "tag": "url"},
        )
        assert r.status_code == 201
        assert r.json()["hash"] == info_hash


def test_url_add_500(app, tmp_path):
    """URL with 500 → 502, detail does not contain the URL."""
    transport = _mock_500_transport()
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={
                "url": "http://example.com/secret-passkey-here/torrent.torrent",
                "category": "movies",
                "tag": "url",
            },
        )
        assert r.status_code == 502
        detail = r.json().get("detail", "")
        assert "example.com" not in detail
        assert "secret-passkey" not in detail


def test_url_add_ftp_422(app):
    """FTP URL → 422."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"url": "ftp://example.com/torrent.torrent", "category": "movies", "tag": "url"},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Delete and lookup
# ---------------------------------------------------------------------------


def test_delete_unknown_hash(app):
    """DELETE an unknown hash → 404."""
    r = app.delete(
        "/engine/v1/torrents/0000000000000000000000000000000000000000",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 404


def test_delete_with_files(app, torrent_b64, tmp_path):
    """DELETE with delete_files=true → 204, then GET returns 404."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    assert r.status_code == 201
    h = r.json()["hash"]

    r = app.delete(
        f"/engine/v1/torrents/{h}?delete_files=true",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 204

    r2 = app.get(
        f"/engine/v1/torrents/{h}",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r2.status_code == 404


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def test_create_category(app, tmp_path):
    """PUT a good category creates the directory."""
    cat_name = "new_category"
    r = app.put(
        f"/engine/v1/categories/{cat_name}",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 204
    cat_dir = tmp_path / "downloads" / cat_name
    assert cat_dir.exists()


def test_create_bad_category(app):
    """PUT a bad category name → 422."""
    r = app.put(
        "/engine/v1/categories/bad cat!",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# Pause and resume
# ---------------------------------------------------------------------------


def test_pause_resume_all(app, torrent_b64, tmp_path):
    """Pause-all then resume-all → 204, state changes."""
    # Add a torrent that won't complete (no seeder)
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "test"},
    )
    assert r.status_code == 201
    h = r.json()["hash"]

    # Wait for it to be downloading (stalled since no seeder)
    engine = app.app.state.engine
    _poll_state(engine, h, DownloadState.STALLED, timeout=10.0)

    # Pause all
    r = app.post(
        "/engine/v1/torrents/pause-all",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 204

    # State should be PAUSED
    _poll_state(engine, h, DownloadState.PAUSED, timeout=5.0)

    # Resume all
    r = app.post(
        "/engine/v1/torrents/resume-all",
        headers={"Authorization": "Bearer t0ken"},
    )
    assert r.status_code == 204

    # State should be back to downloading or stalled
    _poll_state(engine, h, DownloadState.STALLED, timeout=10.0)


# ---------------------------------------------------------------------------
# Startup without a token
# ---------------------------------------------------------------------------


def test_no_token_exits_1():
    """ENGINE_TOKEN="" causes exit code 1."""
    env = os.environ.copy()
    env["ENGINE_TOKEN"] = ""
    env["ENGINE_PORT"] = "8081"
    backend_dir = Path(__file__).resolve().parent.parent
    result = subprocess.run(
        [sys.executable, "-m", "all_togetharr.engine"],
        cwd=str(backend_dir),
        env=env,
        capture_output=True,
        timeout=20,
    )
    assert result.returncode == 1
    assert "ENGINE_TOKEN" in result.stderr.decode()


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


def test_docs_redoc_openapi_404(app):
    """Documentation endpoints are disabled and return 404 without a token."""
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = app.get(path)
        assert r.status_code == 404, f"{path} returned {r.status_code}"


def test_url_add_redirect_unreachable_502(app, tmp_path, torrent_path):
    """A 302 to an unreachable http URL returns 502 with no URL in detail."""

    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "http://example.com/torrent.torrent"})
        raise httpx.ConnectError("unreachable")

    transport = httpx.MockTransport(handler)
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={
                "url": "http://example.com/redirect",
                "category": "movies",
                "tag": "url",
            },
        )
        assert r.status_code == 502
        detail = r.json().get("detail", "")
        assert "example.com" not in detail


def test_url_add_redirect_ftp_502(app, tmp_path):
    """A 302 to ftp:// returns 502."""

    def handler(request):
        return httpx.Response(302, headers={"Location": "ftp://example.com/torrent.torrent"})

    transport = httpx.MockTransport(handler)
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/redirect", "category": "movies", "tag": "url"},
        )
        assert r.status_code == 502


def test_url_add_too_large_502(app, tmp_path):
    """A 200 body larger than 10 MiB returns 502."""
    from all_togetharr.engine.api import MAX_TORRENT_BYTES

    huge = bytes(MAX_TORRENT_BYTES + 1)

    def handler(request):
        return httpx.Response(200, content=huge)

    transport = httpx.MockTransport(handler)
    with _make_app(tmp_path, http_transport=transport) as client:
        r = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/torrent.torrent", "category": "movies", "tag": "url"},
        )
        assert r.status_code == 502


def test_url_add_duplicate_bytes_then_url(app, tmp_path, torrent_b64, torrent_path):
    """Adding by bytes then the same torrent by URL returns 409."""
    # Add by b64 first
    with _make_app(tmp_path) as client:
        r1 = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"torrent_b64": torrent_b64, "category": "movies", "tag": "dup"},
        )
        assert r1.status_code == 201

    transport = _mock_torrent_transport(torrent_path)
    with _make_app(tmp_path, http_transport=transport) as client:
        r2 = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/torrent.torrent", "category": "movies", "tag": "dup"},
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "Torrent already added"


def test_url_add_duplicate_magnet_then_redirect(app, tmp_path, torrent_path):
    """Adding by magnet then a URL redirecting to the same magnet returns 409."""
    torrent_bytes = (torrent_path / "data.torrent").read_bytes()
    ti = lt.torrent_info(torrent_bytes)
    info_hash = str(ti.info_hashes().v1)
    magnet_uri = f"magnet:?xt=urn:btih:{info_hash}"

    with _make_app(tmp_path) as client:
        r1 = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"magnet": magnet_uri, "category": "movies", "tag": "dup"},
        )
        assert r1.status_code == 201

    transport = _mock_magnet_redirect_transport(magnet_uri)
    with _make_app(tmp_path, http_transport=transport) as client:
        r2 = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"url": "http://example.com/redirect", "category": "movies", "tag": "dup"},
        )
        assert r2.status_code == 409
        assert r2.json()["detail"] == "Torrent already added"


def test_log_level_env_alias():
    """LOG_LEVEL is honored without the ENGINE_ prefix."""
    import importlib

    from all_togetharr.engine import config as config_module

    env = os.environ.copy()
    env["LOG_LEVEL"] = "DEBUG"
    env.pop("ENGINE_LOG_LEVEL", None)
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("LOG_LEVEL", "DEBUG")
        mp.delenv("ENGINE_LOG_LEVEL", raising=False)
        importlib.reload(config_module)
        cfg = config_module.EngineConfig()
        assert cfg.log_level == "DEBUG"
    importlib.reload(config_module)


def test_status_has_all_fields(app, torrent_b64):
    """A status reply includes every DownloadStatus field with state as a string."""
    r = app.post(
        "/engine/v1/torrents",
        headers={"Authorization": "Bearer t0ken"},
        json={"torrent_b64": torrent_b64, "category": "movies", "tag": "fields"},
    )
    assert r.status_code == 201
    h = r.json()["hash"]

    r = app.get(f"/engine/v1/torrents/{h}", headers={"Authorization": "Bearer t0ken"})
    assert r.status_code == 200
    data = r.json()
    assert set(data.keys()) == _expected_status_keys()
    assert isinstance(data["state"], str)

    # Unfiltered list should include the torrent
    r2 = app.get("/engine/v1/torrents", headers={"Authorization": "Bearer t0ken"})
    assert r2.status_code == 200
    hashes = {item["hash"] for item in r2.json()["items"]}
    assert h in hashes


def test_default_session_factory_uses_path_dirs(tmp_path, torrent_b64):
    """create_engine_app(config) without session_factory works when dirs are strings."""
    config = EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )
    with TestClient(create_engine_app(config)) as client:
        r = client.get("/engine/v1/health")
        assert r.status_code == 200

        r2 = client.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"torrent_b64": torrent_b64, "category": "movies", "tag": "default"},
        )
        assert r2.status_code == 201
        h = r2.json()["hash"]

    # Lifespan shutdown should have flushed resume/meta files under the state dir.
    state_files = list((tmp_path / "engine_state").rglob("*"))
    assert state_files, "Expected files to be created under state_dir"
    assert (tmp_path / "engine_state" / "meta" / f"{h}.json").exists()


def test_entrypoint_syntax():
    """docker/entrypoint.sh passes shell syntax check."""
    entrypoint = Path(__file__).resolve().parent.parent.parent / "docker" / "entrypoint.sh"
    result = subprocess.run(
        ["sh", "-n", str(entrypoint)],
        capture_output=True,
    )
    assert result.returncode == 0, f"Syntax error: {result.stderr.decode()}"
