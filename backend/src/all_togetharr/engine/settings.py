"""Engine settings: pydantic model, persistence, and libtorrent mapping.

Settings are stored in ``state_dir/settings.json`` and applied to the
libtorrent session via ``session.apply_settings()``.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
)

logger = logging.getLogger("all_togetharr.engine")

# Note: PeX is NOT included in the libtorrent settings dict below. libtorrent
# 2.x only toggles PeX at session construction time, not through
# apply_settings(). The session is built with flags=0 (no default plugins,
# which would always include ut_pex) and start() adds ut_metadata and
# smart_ban always, plus ``add_extension("ut_pex")`` only when PeX is on.

# ---------------------------------------------------------------------------
# Encryption helpers
# ---------------------------------------------------------------------------

_ENCRYPTION_MAP: dict[str, tuple[int, int, int]] = {
    "prefer": (1, 1, 3),   # out_enc_policy, in_enc_policy, allowed_enc_level
    "require": (0, 0, 3),
    "disable": (2, 2, 3),
}


def _encryption_to_lt(encryption: str) -> tuple[int, int, int]:
    """Return (out_enc_policy, in_enc_policy, allowed_enc_level)."""
    return _ENCRYPTION_MAP[encryption]


# ---------------------------------------------------------------------------
# Pydantic model
# ---------------------------------------------------------------------------

DEFAULTS: dict[str, Any] = {
    "download_limit_kib": 0,
    "upload_limit_kib": 0,
    "max_active_downloads": 3,
    "max_active_seeds": 50,
    "max_active_torrents": 50,
    "listen_port": 6881,
    "dht": True,
    "lsd": True,
    "encryption": "prefer",
    "pex": True,
    "max_active_checking": 1,
    "queueing_enabled": True,
    "dont_count_slow_torrents": False,
    "slow_download_kib": 2,
    "slow_upload_kib": 2,
    "inactivity_timer_seconds": 60,
}


class EngineSettings(BaseModel):
    """Settings for the embedded torrent engine.

    Every field is required, types are strict, and unknown keys are rejected,
    so ``PUT /engine/v1/settings`` cannot silently reset an omitted field or
    coerce ``true`` / ``"100"`` into a number.  Use :meth:`defaults` for the
    default set.
    """

    model_config = ConfigDict(extra="forbid")

    download_limit_kib: StrictInt = Field(
        ge=0, le=1_000_000,
        description="Download rate limit in KiB/s. 0 = unlimited.",
    )
    upload_limit_kib: StrictInt = Field(
        ge=0, le=1_000_000,
        description="Upload rate limit in KiB/s. 0 = unlimited.",
    )
    max_active_downloads: StrictInt = Field(
        ge=1, le=100,
        description="Maximum number of active downloads.",
    )
    max_active_seeds: StrictInt = Field(
        ge=0, le=1000,
        description="Maximum number of active seeds.",
    )
    max_active_torrents: StrictInt = Field(
        ge=1, le=5000,
        description="Maximum number of active torrents.",
    )
    listen_port: StrictInt = Field(
        ge=1024, le=65535,
        description="Listening port for incoming connections.",
    )
    dht: StrictBool = Field(description="Enable DHT.")
    lsd: StrictBool = Field(description="Enable Local Service Discovery.")
    encryption: Literal["prefer", "require", "disable"] = Field(
        description="Encryption mode: prefer, require, or disable.",
    )
    pex: StrictBool = Field(
        description=(
            "Enable PeX (peer exchange). Can only be set when the session is "
            "created; changing it is saved and takes effect after an engine "
            "restart."
        ),
    )
    max_active_checking: StrictInt = Field(
        ge=1, le=100,
        description="Maximum number of active checking torrents.",
    )
    queueing_enabled: StrictBool = Field(
        description=(
            "Enable torrent queueing. When false, torrents are not "
            "auto-managed and the active_* limits are not enforced."
        ),
    )
    dont_count_slow_torrents: StrictBool = Field(
        description="Do not count slow torrents toward the active limits.",
    )
    slow_download_kib: StrictInt = Field(
        ge=0, le=100_000,
        description="Slow download rate in KiB/s.",
    )
    slow_upload_kib: StrictInt = Field(
        ge=0, le=100_000,
        description="Slow upload rate in KiB/s.",
    )
    inactivity_timer_seconds: StrictInt = Field(
        ge=1, le=3600,
        description="Inactivity timer in seconds.",
    )

    @classmethod
    def defaults(cls) -> EngineSettings:
        """Return the default settings."""
        return cls(**DEFAULTS)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

_SETTINGS_FILE = "settings.json"


def settings_path(state_dir: str | Path) -> Path:
    """Return the path to the settings JSON file."""
    return Path(state_dir) / _SETTINGS_FILE


def exists(state_dir: str | Path) -> bool:
    """Return True when a settings file has been saved in *state_dir*."""
    return settings_path(state_dir).exists()


def save(state_dir: str | Path, settings: EngineSettings) -> None:
    """Atomically write *settings* to ``state_dir/settings.json``.

    Writes to a ``.tmp`` file first, then ``os.replace`` for atomicity.
    """
    target = settings_path(state_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    with open(tmp, "w") as f:
        json.dump(settings.model_dump(), f)
    os.replace(tmp, target)


def load(state_dir: str | Path) -> EngineSettings:
    """Load settings from ``state_dir/settings.json``.

    Reads the JSON; if it is a dict, fills only the MISSING known keys from
    DEFAULTS (keeping every other key as-is) and validates.  A file that is
    still invalid -- bad types/values, unknown keys -- keeps today's behaviour:
    log a warning and return defaults.  Never raises.
    """
    target = settings_path(state_dir)
    if not target.exists():
        return EngineSettings.defaults()
    try:
        with open(target) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("settings file is not a JSON object")
        # Fill only missing known keys from DEFAULTS; keep everything else.
        merged = {**DEFAULTS, **data}
        return EngineSettings.model_validate(merged)
    except (OSError, ValueError, ValidationError) as exc:
        # OSError: unreadable file; ValueError: bad JSON (JSONDecodeError) or
        # bad text encoding; ValidationError: wrong shape/values.
        logger.warning(
            "Corrupt engine settings file %s (%s); using defaults", target, exc
        )
        return EngineSettings.defaults()


# ---------------------------------------------------------------------------
# Mapping to libtorrent settings dict
# ---------------------------------------------------------------------------


def to_lt(settings: EngineSettings, listen_host: str) -> dict[str, Any]:
    """Map an :class:`EngineSettings` to a libtorrent settings dict.

    The *listen_host* is extracted from the configured
    ``listen_interfaces`` (e.g. ``"0.0.0.0"``); only the port is
    user-set.

    When ``queueing_enabled`` is false the active_* limits are not enforced:
    they are not passed to libtorrent at all.  Torrents are also not
    auto-managed in that case (see ``EngineSession.add`` /
    ``update_engine_settings``), so the queue does not manage them.
    """
    out_enc, in_enc, allowed = _encryption_to_lt(settings.encryption)

    lt_settings: dict[str, Any] = {
        "download_rate_limit": settings.download_limit_kib * 1024,
        "upload_rate_limit": settings.upload_limit_kib * 1024,
        "listen_interfaces": f"{listen_host}:{settings.listen_port}",
        "enable_dht": settings.dht,
        "enable_lsd": settings.lsd,
        "out_enc_policy": out_enc,
        "in_enc_policy": in_enc,
        "allowed_enc_level": allowed,
        "dont_count_slow_torrents": settings.dont_count_slow_torrents,
        "inactive_down_rate": settings.slow_download_kib * 1024,
        "inactive_up_rate": settings.slow_upload_kib * 1024,
        "auto_manage_startup": settings.inactivity_timer_seconds,
    }
    if settings.queueing_enabled:
        lt_settings["active_downloads"] = settings.max_active_downloads
        lt_settings["active_seeds"] = settings.max_active_seeds
        lt_settings["active_checking"] = settings.max_active_checking
        lt_settings["active_limit"] = settings.max_active_torrents
    return lt_settings
