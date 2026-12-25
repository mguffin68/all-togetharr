"""Tests for EngineSettings persistence, mapping, precedence, and API (Task E10).

Coverage:
- Persistence: defaults, save/load round-trip, corrupt/partial file
- Mapping: to_lt KiB->bytes, active counts, encryption, port + host
- Applied on start (every mapped key reaches libtorrent)
- Applied live (every mapped key, plus a live listen_port change)
- Precedence: configured port while no file exists, saved port after, and
  extra_settings winning at start and after every update
- API: GET defaults, full-body PUT round-trip, full-body requirement,
  unknown keys, strict types, range/literal validation, no token
"""

import logging
import socket
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession
from all_togetharr.engine.settings import EngineSettings, load, save, to_lt

TOKEN = "t0ken"
AUTH = {"Authorization": f"Bearer {TOKEN}"}

#: Constructor overrides that keep test sessions quiet on the network.
QUIET = {
    "enable_dht": False,
    "enable_lsd": False,
    "allow_multiple_connections_per_ip": True,
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _settings(**overrides) -> EngineSettings:
    """Build a full EngineSettings, defaults with *overrides* applied."""
    return EngineSettings(**{**EngineSettings.defaults().model_dump(), **overrides})


def _body(**overrides) -> dict:
    """Build a full PUT body, defaults with *overrides* applied."""
    return {**EngineSettings.defaults().model_dump(), **overrides}


def _state_dir(tmp_path: Path) -> Path:
    return tmp_path / "engine_state"


def _free_port() -> int:
    """Return a currently free TCP port >= 1024 on 127.0.0.1."""
    for _ in range(20):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        if port >= 1024:
            return port
    raise AssertionError("could not find a free port >= 1024")


def _poll_until(predicate, timeout: float = 10.0, interval: float = 0.05):
    """Poll *predicate* until it is truthy, with a monotonic deadline."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError("condition not met before the deadline")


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


# ---------------------------------------------------------------------------
# 1. Persistence: defaults when no file exists
# ---------------------------------------------------------------------------


def test_persistence_defaults(tmp_path):
    """With no settings file, load() returns the documented defaults."""
    settings = load(_state_dir(tmp_path))
    assert settings.download_limit_kib == 0
    assert settings.upload_limit_kib == 0
    assert settings.max_active_downloads == 3
    assert settings.max_active_seeds == 50
    assert settings.max_active_torrents == 50
    assert settings.listen_port == 6881
    assert settings.dht is True
    assert settings.lsd is True
    assert settings.encryption == "prefer"
    assert settings == EngineSettings.defaults()


# ---------------------------------------------------------------------------
# 2. Persistence: save then load round-trips
# ---------------------------------------------------------------------------


def test_persistence_roundtrip(tmp_path):
    """Saving and loading the same settings gives back the original values."""
    original = _settings(
        download_limit_kib=500,
        upload_limit_kib=200,
        max_active_downloads=10,
        max_active_seeds=20,
        max_active_torrents=100,
        listen_port=7000,
        dht=False,
        lsd=False,
        encryption="require",
    )
    save(_state_dir(tmp_path), original)
    assert load(_state_dir(tmp_path)) == original


# ---------------------------------------------------------------------------
# 3. Persistence: corrupt or partial file gives defaults and a log line
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [
        "{not valid json!!!}",
        '["not", "an", "object"]',
        '{"download_limit_kib": "not-a-number"}',
        '{"download_limit_kib": 10, "bogus_key": 1}',
    ],
)
def test_persistence_corrupt(tmp_path, caplog, content):
    """A corrupt settings file yields defaults and logs a warning."""
    state_dir = _state_dir(tmp_path)
    state_dir.mkdir(parents=True)
    (state_dir / "settings.json").write_text(content)

    with caplog.at_level(logging.WARNING, logger="all_togetharr.engine"):
        settings = load(state_dir)

    assert settings == EngineSettings.defaults()
    assert any("Corrupt engine settings" in rec.message for rec in caplog.records)


def test_persistence_partial_file_filled_from_defaults(tmp_path):
    """A partial file keeps its known values and fills the rest from defaults."""
    state_dir = _state_dir(tmp_path)
    state_dir.mkdir(parents=True)
    (state_dir / "settings.json").write_text('{"download_limit_kib": 10}')

    settings = load(state_dir)

    assert settings.download_limit_kib == 10
    assert settings.upload_limit_kib == 0
    assert settings.max_active_seeds == 50
    assert settings.pex is True
    assert settings.queueing_enabled is True


# ---------------------------------------------------------------------------
# 4. Mapping: KiB -> bytes
# ---------------------------------------------------------------------------


def test_mapping_kib_to_bytes():
    """to_lt converts KiB limits to bytes (x1024)."""
    lt_dict = to_lt(_settings(download_limit_kib=100, upload_limit_kib=50), "0.0.0.0")
    assert lt_dict["download_rate_limit"] == 102400
    assert lt_dict["upload_rate_limit"] == 51200


# ---------------------------------------------------------------------------
# 5. Mapping: active counts and toggles
# ---------------------------------------------------------------------------


def test_mapping_active_counts_and_toggles():
    """to_lt maps the active counts and the DHT/LSD toggles."""
    lt_dict = to_lt(
        _settings(
            max_active_downloads=7,
            max_active_seeds=9,
            max_active_torrents=42,
            dht=False,
            lsd=False,
        ),
        "0.0.0.0",
    )
    assert lt_dict["active_downloads"] == 7
    assert lt_dict["active_seeds"] == 9
    assert lt_dict["active_limit"] == 42
    assert lt_dict["enable_dht"] is False
    assert lt_dict["enable_lsd"] is False


# ---------------------------------------------------------------------------
# 6. Mapping: encryption modes
# ---------------------------------------------------------------------------


def test_mapping_encryption_modes():
    """to_lt maps encryption strings to the correct libtorrent policies."""
    expected = {
        "prefer": (1, 1),
        "require": (0, 0),
        "disable": (2, 2),
    }
    for enc, (out, inp) in expected.items():
        lt_dict = to_lt(_settings(encryption=enc), "0.0.0.0")
        assert lt_dict["out_enc_policy"] == out, f"{enc} out_enc_policy"
        assert lt_dict["in_enc_policy"] == inp, f"{enc} in_enc_policy"


# ---------------------------------------------------------------------------
# 7. Mapping: port with host preserved
# ---------------------------------------------------------------------------


def test_mapping_port_with_host():
    """to_lt keeps the host from listen_host and uses the user-set port."""
    settings = _settings(listen_port=7777)
    assert to_lt(settings, "0.0.0.0")["listen_interfaces"] == "0.0.0.0:7777"
    assert to_lt(settings, "127.0.0.1")["listen_interfaces"] == "127.0.0.1:7777"


# ---------------------------------------------------------------------------
# 8. Applied on start: every mapped key reaches libtorrent
# ---------------------------------------------------------------------------


def test_applied_on_start_all_keys(tmp_path):
    """A saved settings file is applied to libtorrent at start()."""
    saved_port = _free_port()
    save(
        _state_dir(tmp_path),
        _settings(
            download_limit_kib=100,
            upload_limit_kib=50,
            max_active_downloads=7,
            max_active_seeds=9,
            max_active_torrents=42,
            dht=False,
            lsd=False,
            encryption="disable",
            listen_port=saved_port,
        ),
    )

    # An extra listen_interfaces override keeps the test off a fixed port.
    session = _make_session(tmp_path, extra={"listen_interfaces": "127.0.0.1:0"})
    session.start()
    try:
        lt_settings = session._session.get_settings()
        assert lt_settings["download_rate_limit"] == 102400
        assert lt_settings["upload_rate_limit"] == 51200
        assert lt_settings["active_downloads"] == 7
        assert lt_settings["active_seeds"] == 9
        assert lt_settings["active_limit"] == 42
        assert lt_settings["enable_dht"] is False
        assert lt_settings["enable_lsd"] is False
        assert lt_settings["out_enc_policy"] == 2
        assert lt_settings["in_enc_policy"] == 2
        # The extra_settings port override beat the saved listen_port.
        assert session.listen_port() != saved_port
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 9. Precedence: configured port while no file exists; saved port after
# ---------------------------------------------------------------------------


def test_configured_port_used_when_no_settings_file(tmp_path):
    """With no settings file, the configured listen_interfaces port is used."""
    configured_port = _free_port()
    assert configured_port != 6881
    session = _make_session(
        tmp_path, listen=f"127.0.0.1:{configured_port}", extra=dict(QUIET)
    )
    session.start()
    try:
        assert session.listen_port() == configured_port
        # The reported settings name the same port, so a PUT of the GET body
        # cannot silently rebind to 6881.
        assert session.get_engine_settings().listen_port == configured_port
    finally:
        session.shutdown()


def test_configured_port_reported_and_kept_by_put(tmp_path):
    """GET reports the configured port; PUTting it back keeps that bound port."""
    configured_port = _free_port()
    assert configured_port != 6881
    app = _make_app(tmp_path, listen=f"127.0.0.1:{configured_port}")

    with TestClient(app) as client:
        session = app.state.engine
        resp = client.get("/engine/v1/settings", headers=AUTH)
        assert resp.status_code == 200
        body = resp.json()
        assert body["listen_port"] == configured_port
        _poll_until(lambda: session.listen_port() == configured_port)

        # The settings panel saves the GET body unchanged: no rebind to 6881.
        put = client.put("/engine/v1/settings", json=body, headers=AUTH)
        assert put.status_code == 200
        assert put.json()["listen_port"] == configured_port
        _poll_until(lambda: session.listen_port() == configured_port)
        assert load(_state_dir(tmp_path)).listen_port == configured_port


def test_no_settings_file_keeps_ephemeral_port(tmp_path):
    """listen_interfaces ``127.0.0.1:0`` binds ephemeral, reports 6881."""
    session = _make_session(tmp_path)
    session.start()
    try:
        bound = session.listen_port()
        assert bound not in (0, 6881)
        # An out-of-range configured port is not a valid user-facing value,
        # so the reported settings keep the default; the bound port is
        # untouched by that.
        assert session.get_engine_settings().listen_port == 6881
    finally:
        session.shutdown()


def test_saved_port_wins_once_file_exists(tmp_path):
    """Once a settings file exists, its saved listen_port wins over the config."""
    saved_port = _free_port()
    save(_state_dir(tmp_path), _settings(listen_port=saved_port))

    session = _make_session(tmp_path, listen="127.0.0.1:0", extra=dict(QUIET))
    session.start()
    try:
        assert session.listen_port() == saved_port
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 10. Test overrides win (start)
# ---------------------------------------------------------------------------


def test_test_overrides_win(tmp_path):
    """extra_settings beat the saved settings, at start(), non-vacuously."""
    session = _make_session(
        tmp_path,
        extra={
            "download_rate_limit": 0,
            "listen_interfaces": "127.0.0.1:0",
        },
    )
    # A real settings file in the session's own state_dir, so it is loaded.
    save(
        _state_dir(tmp_path),
        _settings(download_limit_kib=100, listen_port=7000),
    )
    session.start()
    try:
        lt_settings = session._session.get_settings()
        # Saved file says 102400 bytes/s; the override says unlimited.
        assert lt_settings["download_rate_limit"] == 0
        # Saved file says 7000; the override binds an ephemeral port instead.
        assert session.listen_port() != 7000
        # The persisted (API-facing) settings are still the saved ones.
        assert session.get_engine_settings().download_limit_kib == 100
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 11. Applied live: every mapped key
# ---------------------------------------------------------------------------


def test_live_update_applies_every_mapped_key(tmp_path):
    """update_engine_settings re-applies every mapped key to libtorrent."""
    save(_state_dir(tmp_path), _settings())
    session = _make_session(tmp_path, extra={"listen_interfaces": "127.0.0.1:0"})
    session.start()
    try:
        before = session._session.get_settings()
        assert before["enable_dht"] is True

        new = _settings(
            download_limit_kib=200,
            upload_limit_kib=60,
            max_active_downloads=4,
            max_active_seeds=6,
            max_active_torrents=123,
            dht=False,
            lsd=False,
            encryption="require",
        )
        assert session.update_engine_settings(new) == new

        lt_settings = session._session.get_settings()
        assert lt_settings["download_rate_limit"] == 204800
        assert lt_settings["upload_rate_limit"] == 61440
        assert lt_settings["active_downloads"] == 4
        assert lt_settings["active_seeds"] == 6
        assert lt_settings["active_limit"] == 123
        assert lt_settings["enable_dht"] is False
        assert lt_settings["enable_lsd"] is False
        assert lt_settings["out_enc_policy"] == 0
        assert lt_settings["in_enc_policy"] == 0
        assert session.get_engine_settings() == new
    finally:
        session.shutdown()


# ---------------------------------------------------------------------------
# 12. Applied live: listen_port really rebinds
# ---------------------------------------------------------------------------


def test_live_update_changes_bound_listen_port(tmp_path):
    """A live listen_port change moves the bound port (session.listen_port())."""
    port_a = _free_port()
    port_b = _free_port()
    while port_b == port_a:
        port_b = _free_port()

    save(_state_dir(tmp_path), _settings(listen_port=port_a))
    session = _make_session(tmp_path, extra=dict(QUIET))
    session.start()
    try:
        _poll_until(lambda: session.listen_port() == port_a)

        session.update_engine_settings(_settings(listen_port=port_b))
        _poll_until(lambda: session.listen_port() == port_b)
    finally:
        session.shutdown()

    # The new port was persisted for the next start.
    assert load(_state_dir(tmp_path)).listen_port == port_b


# ---------------------------------------------------------------------------
# 13. Test overrides win after a live update too
# ---------------------------------------------------------------------------


def test_update_reapplies_extra_settings(tmp_path):
    """PUT cannot override extra_settings: DHT stays off after dht=True."""
    app = _make_app(
        tmp_path,
        extra={
            "enable_dht": False,
            "enable_lsd": False,
            "listen_interfaces": "127.0.0.1:0",
        },
    )
    with TestClient(app) as client:
        resp = client.put("/engine/v1/settings", json=_body(dht=True), headers=AUTH)
        assert resp.status_code == 200
        # The saved value is reported back...
        assert resp.json()["dht"] is True
        # ...but the constructor override still wins in libtorrent.
        session = app.state.engine
        assert session._session.get_settings()["enable_dht"] is False


# ---------------------------------------------------------------------------
# 14. API: GET returns defaults
# ---------------------------------------------------------------------------


def test_api_get_defaults(tmp_path):
    """GET /engine/v1/settings returns the default settings."""
    client = TestClient(_make_app(tmp_path))
    resp = client.get("/engine/v1/settings", headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == EngineSettings.defaults().model_dump()


# ---------------------------------------------------------------------------
# 15. API: PUT round-trips
# ---------------------------------------------------------------------------


def test_api_put_roundtrip(tmp_path):
    """PUT /engine/v1/settings with the full model returns 200 and persists."""
    client = TestClient(_make_app(tmp_path))
    body = _body(
        download_limit_kib=500,
        upload_limit_kib=200,
        max_active_downloads=10,
        max_active_seeds=20,
        max_active_torrents=100,
        listen_port=7000,
        dht=False,
        lsd=False,
        encryption="require",
    )
    resp = client.put("/engine/v1/settings", json=body, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == body

    resp2 = client.get("/engine/v1/settings", headers=AUTH)
    assert resp2.status_code == 200
    assert resp2.json() == body
    assert load(_state_dir(tmp_path)).download_limit_kib == 500


# ---------------------------------------------------------------------------
# 16. API: PUT requires the FULL model (no silent reset of omitted fields)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "partial",
    [
        {},
        {"download_limit_kib": 5},
        {k: v for k, v in EngineSettings.defaults().model_dump().items() if k != "dht"},
    ],
)
def test_api_put_requires_full_model(tmp_path, partial):
    """A PUT body with any field missing is a 422, never a silent reset."""
    client = TestClient(_make_app(tmp_path))
    resp = client.put("/engine/v1/settings", json=partial, headers=AUTH)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 17. API: unknown keys are rejected
# ---------------------------------------------------------------------------


def test_api_put_rejects_unknown_key(tmp_path):
    """An unknown key in the PUT body is a 422 (extra='forbid')."""
    client = TestClient(_make_app(tmp_path))
    body = _body(download_limit_kib=5)
    body["max_active_download"] = 3  # typo for max_active_downloads
    resp = client.put("/engine/v1/settings", json=body, headers=AUTH)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 18. API: strict types
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("max_active_downloads", True),  # bool is not an int
        ("download_limit_kib", "100"),   # numeric string is not an int
        ("listen_port", 6881.0),         # float is not an int
        ("dht", 1),                      # int is not a bool
        ("lsd", "false"),                # string is not a bool
    ],
)
def test_api_put_strict_types(tmp_path, field, value):
    """Loose types (true for an int field, '100', 1 for a bool) are 422."""
    client = TestClient(_make_app(tmp_path))
    resp = client.put(
        "/engine/v1/settings", json=_body(**{field: value}), headers=AUTH
    )
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 19. API: range and literal validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"listen_port": 80},
        {"download_limit_kib": -1},
        {"upload_limit_kib": 1_000_001},
        {"max_active_downloads": 0},
        {"max_active_seeds": 1001},
        {"max_active_torrents": 5001},
        {"encryption": "bogus"},
    ],
)
def test_api_put_validation_errors(tmp_path, overrides):
    """Out-of-range values and unknown encryption modes are 422."""
    client = TestClient(_make_app(tmp_path))
    resp = client.put("/engine/v1/settings", json=_body(**overrides), headers=AUTH)
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# 20. API: no token -> 401
# ---------------------------------------------------------------------------


def test_api_no_token(tmp_path):
    """GET/PUT without a token returns 401."""
    client = TestClient(_make_app(tmp_path))

    assert client.get("/engine/v1/settings").status_code == 401
    assert client.put("/engine/v1/settings", json=_body()).status_code == 401
