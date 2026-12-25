"""EngineSession: a libtorrent-based download engine.

Keeps its own state in ``state_dir`` (resume files and metadata JSON).
Never imports the app database.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import libtorrent as lt

from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.engine.settings import (
    EngineSettings,
    exists,
    load,
    save,
    to_lt,
)

logger = logging.getLogger("all_togetharr.engine")

_TAG_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")

# ---------------------------------------------------------------------------
# Per-torrent actions
# ---------------------------------------------------------------------------

ACTIONS: tuple[str, ...] = (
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


def _split_listen_interfaces(value: str) -> tuple[str, int | None]:
    """Split ``"host:port"`` into ``(host, port)``; port is None if unusable."""
    host, sep, port_text = value.rpartition(":")
    if not sep:
        return value, None
    try:
        return host, int(port_text)
    except ValueError:
        return host, None


def _hash_key(handle: lt.torrent_handle) -> str:
    """Return the meta/resume key (v1 infohash, or truncated v2) for *handle*."""
    ih = handle.info_hashes()
    return str(ih.v1) if ih.v1 else str(ih.v2)[:40]


def _find_handle(session: lt.session | None, hash: str) -> lt.torrent_handle | None:
    """Return the torrent_handle for *hash*, or None."""
    if session is None:
        return None
    for h in session.get_torrents():
        ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
        if ih == hash:
            return h
    return None


class DuplicateTorrentError(ValueError):
    """Raised when adding a torrent whose infohash is already tracked."""


# ---------------------------------------------------------------------------
# Tracker normalisation (pure functions, never raise on odd shapes)
# ---------------------------------------------------------------------------


def _int_or(value: Any, default: int = 0) -> int:
    """Best-effort ``int`` conversion; ``None`` and junk fall back to *default*."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _tracker_error_text(last_error: Any) -> str:
    """Return ``"<category> error <value>"`` for a libtorrent error dict.

    Empty string when there is no error or the shape is unusable.  The
    category is always included; refused connections (errno 111) get a
    human-readable suffix.
    """
    if not isinstance(last_error, dict):
        return ""
    value = _int_or(last_error.get("value"))
    if value == 0:
        return ""
    category = last_error.get("category")
    if isinstance(category, str) and category:
        text = f"{category} error {value}"
    else:
        text = f"error {value}"
    if value == 111:
        text += " (connection refused)"
    return text


def _tracker_to_dict(tracker: Any) -> dict[str, Any]:
    """Normalise one libtorrent tracker dict; never raises on odd shapes."""
    t = tracker if isinstance(tracker, dict) else {}

    url = t.get("url", "")
    if not isinstance(url, str):
        url = "" if url is None else str(url)

    fails = max(_int_or(t.get("fails", 0)), 0)
    # ``verified``/``updating`` may be any object; only truthiness matters.
    updating = bool(t.get("updating", False))
    err_text = _tracker_error_text(t.get("last_error"))

    if updating:
        status = "updating"
    elif err_text or fails > 0:
        status = "error"
    else:
        status = "working"

    message = t.get("message", "")
    if not isinstance(message, str):
        message = "" if message is None else str(message)
    # An error message survives while the tracker is (re)announcing.
    if err_text:
        message = f"{message}: {err_text}" if message else err_text
    elif status == "error" and not message:
        message = f"tracker failure after {fails} attempt(s)"

    return {
        "url": url,
        "tier": _int_or(t.get("tier", 0)),
        "status": status,
        "message": message,
    }


# ---------------------------------------------------------------------------
# State mapping (pure function, tested directly)
# ---------------------------------------------------------------------------


def _map_state(
    state: int,
    flags: int,
    is_seeding: bool,
    is_finished: bool,
    errc_value: int | None,
    download_rate: int,
    num_peers: int,
) -> DownloadState:
    """Return a :class:`DownloadState` from raw libtorrent status fields.

    First match wins, per the spec.

    libtorrent sets the auto_managed flag on torrents it is merely queueing,
    so a torrent that is paused AND auto_managed (but not finished) is queued,
    not paused.
    """
    if errc_value is not None and errc_value != 0:
        return DownloadState.ERROR
    paused = bool(flags & lt.torrent_flags.paused)
    auto_managed = bool(flags & lt.torrent_flags.auto_managed)
    if paused and not is_finished:
        if auto_managed:
            return DownloadState.QUEUED
        return DownloadState.PAUSED
    if is_seeding or is_finished:
        return DownloadState.COMPLETED
    if state in (
        lt.torrent_status.checking_files,
        lt.torrent_status.checking_resume_data,
        lt.torrent_status.downloading_metadata,
    ):
        return DownloadState.QUEUED
    if download_rate == 0 and num_peers == 0:
        return DownloadState.STALLED
    return DownloadState.DOWNLOADING


# ---------------------------------------------------------------------------
# EngineSession
# ---------------------------------------------------------------------------


class EngineSession:
    """Thin wrapper around a libtorrent session with resume-data persistence."""

    def __init__(
        self,
        *,
        state_dir: Path,
        download_dir: Path,
        listen_interfaces: str = "0.0.0.0:6881",
        resume_interval: float = 300,
        extra_settings: dict[str, Any] | None = None,
    ) -> None:
        self._state_dir = state_dir
        self._download_dir = download_dir
        self._listen_interfaces = listen_interfaces
        # The host always comes from the configured listen_interfaces (e.g.
        # "0.0.0.0"); its port is only used while no settings file exists.
        self._listen_host, self._configured_listen_port = (
            _split_listen_interfaces(self._listen_interfaces)
        )
        self._resume_interval = resume_interval
        self._extra_settings = extra_settings or {}
        self._session: lt.session | None = None
        self._lock = threading.Lock()
        self._alert_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._meta: dict[str, dict[str, str]] = {}  # hash -> {"tag", "category"}
        self._removed_hashes: set[str] = set()
        self._pending_resume_saves: set[str] = set()
        self._last_periodic_save = 0.0
        self._engine_settings: EngineSettings = EngineSettings.defaults()
        # The PeX value the running session was built with.  PeX can only be
        # set at session construction time, so it is stored here and compared
        # against the saved value to report restart_required.
        self._pex_at_start: bool = True

    # -- lifecycle -----------------------------------------------------------

    def start(self) -> None:
        """Create the session, restore from disk, and start the alert loop."""
        resume_dir = self._state_dir / "resume"
        meta_dir = self._state_dir / "meta"
        resume_dir.mkdir(parents=True, exist_ok=True)
        meta_dir.mkdir(parents=True, exist_ok=True)

        # Base libtorrent session settings
        settings: dict[str, Any] = {
            "enable_upnp": False,
            "enable_natpmp": False,
            "alert_mask": (
                lt.alert.category_t.status_notification
                | lt.alert.category_t.error_notification
                | lt.alert.category_t.storage_notification
            ),
        }

        # Apply engine settings (loaded from disk), then extra_settings on top
        # so that test overrides always win.
        engine_settings = load(self._state_dir)
        applied = engine_settings
        if not exists(self._state_dir) and self._configured_listen_port is not None:
            # No settings file yet: the configured listen_interfaces port is
            # what actually gets bound, so report it too -- otherwise the
            # settings panel would PUT the 6881 default back and silently
            # rebind. Once a settings file exists, its listen_port wins.
            configured_port = self._configured_listen_port
            if 1024 <= configured_port <= 65535:
                engine_settings = EngineSettings.model_validate(
                    {**engine_settings.model_dump(), "listen_port": configured_port}
                )
            # Bind the raw configured port even when it is not a valid
            # user-facing value (e.g. 0 for an ephemeral test port). This
            # unvalidated variant is applied to libtorrent only; it is never
            # reported nor persisted.
            applied = engine_settings.model_copy(
                update={"listen_port": configured_port}
            )
        settings.update(self._lt_settings_for(applied))
        # libtorrent 2.1.3: lt.session(settings_dict) defaults to flags=1
        # (add_default_plugins), which already loads ut_pex, ut_metadata and
        # smart_ban -- pex=false would then be a no-op and pex=true would
        # add ut_pex a second time.  Build the session WITHOUT default
        # plugins and add the extensions explicitly: ut_metadata and
        # smart_ban are always needed (magnet metadata exchange, banning
        # misbehaving peers); ut_pex only when PeX is enabled.  PeX can only
        # be set at session construction time, so a change takes effect only
        # after an engine restart (see get_engine_status).
        self._session = lt.session(settings, 0)
        self._session.add_extension("ut_metadata")
        self._session.add_extension("smart_ban")
        if applied.pex:
            self._session.add_extension("ut_pex")
        with self._lock:
            self._engine_settings = engine_settings
            self._pex_at_start = applied.pex

        # Restore torrents from resume files
        self._load_meta()
        for resume_file in resume_dir.glob("*.resume"):
            try:
                with open(resume_file, "rb") as f:
                    rd = lt.read_resume_data(f.read())
            except Exception:
                logger.warning("Skipping corrupt resume file: %s", resume_file.name)
                continue

            ih = rd.info_hashes
            h = str(ih.v1) if ih.v1 else str(ih.v2)[:40]

            with self._lock:
                meta = self._meta.get(h)
            if not meta or "category" not in meta or "tag" not in meta:
                logger.warning(
                    "Skipping resume file %s: missing or incomplete meta", resume_file.name
                )
                continue

            rd.save_path = os.path.join(self._download_dir, meta["category"])

            try:
                handle = self._session.add_torrent(rd)
            except Exception:
                logger.warning("Failed to restore torrent %s", h)
                continue

            # Apply the queueing rule to restored torrents: a torrent the
            # user paused stays paused (and not auto-managed) whatever the
            # queueing setting; with queueing off the others are not
            # auto-managed (clearing the flag pauses them, so resume after).
            try:
                if meta.get("user_paused"):
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.pause()
                elif not applied.queueing_enabled:
                    handle.unset_flags(lt.torrent_flags.auto_managed)
                    handle.resume()
            except Exception:
                logger.warning("Failed to apply queueing flags to %s", h)

        self._last_periodic_save = time.monotonic()

        # Start alert thread
        self._stop_event.clear()
        self._alert_thread = threading.Thread(target=self._alert_loop, daemon=True)
        self._alert_thread.start()

    def shutdown(self, timeout: float = 10) -> None:
        """Pause, flush resume data, stop the alert thread. Safe to call twice."""
        if self._session is None:
            return

        self._session.pause()

        # Request resume data for every torrent
        for h in self._handles():
            self._request_resume_save(h)

        # Wait until all requested resume saves have been written
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._lock:
                if not self._pending_resume_saves:
                    break
            time.sleep(0.05)

        # Signal alert thread to stop
        self._stop_event.set()
        if self._alert_thread is not None:
            self._alert_thread.join(timeout=2)
            self._alert_thread = None

        self._session = None

    # -- alert loop ----------------------------------------------------------

    def _alert_loop(self) -> None:
        """Background thread: pop alerts every 0.5 s and handle them."""
        while not self._stop_event.is_set():
            if self._session is None:
                break
            for alert in self._session.pop_alerts():
                self._handle_alert(alert)

            if self._stop_event.is_set():
                break

            now = time.monotonic()
            if now - self._last_periodic_save >= self._resume_interval:
                self._last_periodic_save = now
                self._request_resume_save_all()

            time.sleep(0.5)

    def _handle_alert(self, alert: lt.alert) -> None:
        """Dispatch alert types to the right handler."""
        if isinstance(alert, lt.save_resume_data_alert):
            self._handle_save_resume_data(alert)
        elif isinstance(alert, lt.save_resume_data_failed_alert):
            logger.warning("save_resume_data_failed: %s", alert.message())
        elif isinstance(alert, lt.torrent_finished_alert):
            self._request_resume_save(alert.handle)
        elif isinstance(alert, lt.metadata_received_alert):
            self._request_resume_save(alert.handle)
        elif isinstance(alert, lt.torrent_error_alert):
            name = alert.handle.name if hasattr(alert.handle, "name") else "unknown"
            logger.error("torrent_error: %s (%s)", alert.what(), name)
        elif isinstance(alert, lt.file_error_alert):
            msg = alert.msg if hasattr(alert, "msg") else "unknown"
            logger.error("file_error: %s (%s)", alert.what(), msg)

    def _handle_save_resume_data(self, alert: lt.save_resume_data_alert) -> None:
        """Write resume data atomically."""
        ih = alert.params.info_hashes
        h = str(ih.v1) if ih.v1 else str(ih.v2)[:40]

        with self._lock:
            self._pending_resume_saves.discard(h)
            if h in self._removed_hashes:
                return

        buf = lt.write_resume_data_buf(alert.params)
        resume_path = self._state_dir / "resume" / f"{h}.resume"
        tmp_path = resume_path.with_suffix(".tmp")
        try:
            with open(tmp_path, "wb") as f:
                f.write(buf)
            os.replace(tmp_path, resume_path)
        except Exception:
            logger.exception("Failed to write resume data for %s", h)

    def _request_resume_save(self, handle: lt.torrent_handle) -> None:
        """Ask libtorrent to emit save_resume_data_alert for a torrent."""
        try:
            ih = handle.info_hashes()
            h = str(ih.v1) if ih.v1 else str(ih.v2)[:40]
            with self._lock:
                self._pending_resume_saves.add(h)
            handle.save_resume_data(lt.torrent_handle.save_info_dict)
        except Exception:
            with self._lock:
                self._pending_resume_saves.discard(h)

    def _request_resume_save_all(self) -> None:
        """Request resume data for all torrents."""
        if self._session is None:
            return
        for h in self._handles():
            self._request_resume_save(h)

    # -- helpers -------------------------------------------------------------

    def _handles(self) -> list[lt.torrent_handle]:
        """Return all torrent handles from the session."""
        if self._session is None:
            return []
        return list(self._session.get_torrents())

    def _load_meta(self) -> None:
        """Load meta/<hash>.json files into self._meta."""
        meta_dir = self._state_dir / "meta"
        if not meta_dir.exists():
            return
        with self._lock:
            self._meta = {}
            for meta_file in meta_dir.glob("*.json"):
                try:
                    with open(meta_file) as f:
                        data = json.load(f)
                    self._meta[meta_file.stem] = data
                except Exception:
                    logger.warning("Skipping corrupt meta file: %s", meta_file.name)

    def _save_meta(
        self,
        info_hash: str,
        tag: str,
        category: str,
        user_paused: bool | None = None,
    ) -> None:
        """Write meta/<hash>.json atomically.

        *user_paused* persists the "paused by the user" marker across engine
        restarts; ``None`` keeps the value already stored for the torrent.
        """
        meta_dir = self._state_dir / "meta"
        meta_dir.mkdir(parents=True, exist_ok=True)
        meta_file = meta_dir / f"{info_hash}.json"
        tmp_file = meta_file.with_suffix(".tmp")
        with self._lock:
            if user_paused is None:
                existing = self._meta.get(info_hash) or {}
                user_paused = bool(existing.get("user_paused", False))
            data = {
                "tag": tag,
                "category": category,
                "user_paused": bool(user_paused),
            }
        with open(tmp_file, "w") as f:
            json.dump(data, f)
        os.replace(tmp_file, meta_file)
        with self._lock:
            self._meta[info_hash] = data
            self._removed_hashes.discard(info_hash)

    def _set_user_paused(self, info_hash: str, user_paused: bool) -> None:
        """Persist the user_paused marker on an existing torrent's meta.

        No-op when the torrent has no meta file; tag/category keep their
        stored values.
        """
        with self._lock:
            meta = self._meta.get(info_hash)
            if meta is None:
                return
            tag = meta.get("tag", "")
            category = meta.get("category", "")
        self._save_meta(info_hash, tag, category, user_paused=user_paused)

    def _is_user_paused(self, info_hash: str) -> bool:
        """Return True when the user paused this torrent (and not since)."""
        with self._lock:
            meta = self._meta.get(info_hash)
        return bool(meta and meta.get("user_paused"))

    def _delete_meta(self, info_hash: str) -> None:
        """Remove meta/<hash>.json and internal cache entry."""
        meta_file = self._state_dir / "meta" / f"{info_hash}.json"
        try:
            meta_file.unlink(missing_ok=True)
        except Exception:
            pass
        with self._lock:
            self._meta.pop(info_hash, None)

    def _delete_resume(self, info_hash: str) -> None:
        """Remove resume/<hash>.resume."""
        resume_file = self._state_dir / "resume" / f"{info_hash}.resume"
        try:
            resume_file.unlink(missing_ok=True)
        except Exception:
            pass

    # -- public API ----------------------------------------------------------

    def add(
        self,
        *,
        torrent_bytes: bytes | None = None,
        magnet: str | None = None,
        category: str,
        tag: str,
    ) -> str:
        """Add a torrent by bytes or magnet. Returns the v1 infohash hex."""
        # Exactly one source
        sources = sum(1 for v in (torrent_bytes, magnet) if v is not None)
        if sources != 1:
            raise ValueError("Exactly one of torrent_bytes or magnet must be set")

        # Validate category and tag
        if not _TAG_RE.match(category):
            raise ValueError(f"Invalid category: {category!r}")
        if not _TAG_RE.match(tag):
            raise ValueError(f"Invalid tag: {tag!r}")

        # Determine save path
        save_path = os.path.join(self._download_dir, category)
        os.makedirs(save_path, exist_ok=True)

        if torrent_bytes is not None:
            try:
                ti = lt.torrent_info(torrent_bytes)
            except Exception:
                raise ValueError("Invalid torrent") from None
            info_hash = ti.info_hashes()
            params = lt.add_torrent_params()
            params.ti = ti
            params.save_path = save_path
        else:
            try:
                parsed = lt.parse_magnet_uri(magnet)
                parsed.save_path = save_path
                params = parsed
                info_hash = params.info_hashes
            except Exception:
                raise ValueError("Invalid torrent") from None

        # Check for duplicates
        existing = self._handles()
        for h in existing:
            if h.info_hashes() == info_hash:
                raise DuplicateTorrentError("Torrent already exists")

        try:
            handle = self._session.add_torrent(params)
        except RuntimeError as e:
            if "duplicate torrent" in str(e).lower() or "already have" in str(e).lower():
                raise DuplicateTorrentError("Torrent already exists") from e
            raise

        # When queueing is off, torrents are not auto-managed: clear the
        # flag libtorrent sets on newly added torrents.  Clearing the flag
        # pauses the torrent, so it is resumed right after.
        with self._lock:
            queueing_enabled = self._engine_settings.queueing_enabled
        if not queueing_enabled:
            handle.unset_flags(lt.torrent_flags.auto_managed)
            handle.resume()

        if info_hash.v1:
            hex_hash = str(info_hash.v1)
        else:
            hex_hash = str(info_hash.v2)[:40]

        # Save metadata
        self._save_meta(hex_hash, tag, category)

        # Request resume data right away
        self._request_resume_save(handle)

        return hex_hash

    def status(self, hash: str) -> DownloadStatus | None:
        """Return status for a single torrent by infohash."""
        with self._lock:
            handles = self._handles()
            meta_copy = dict(self._meta)
        for h in handles:
            ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
            if ih == hash:
                return self._status_from_handle(h, meta_copy.get(ih))
        return None

    def find_by_tag(self, tag: str) -> DownloadStatus | None:
        """Return status for the first torrent with the given tag."""
        with self._lock:
            handles = self._handles()
            meta_copy = dict(self._meta)

        for h in handles:
            ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
            meta = meta_copy.get(ih)
            if meta and meta.get("tag") == tag:
                return self._status_from_handle(h, meta)
        return None

    def list(self) -> list[DownloadStatus]:
        """Return status for all torrents."""
        with self._lock:
            handles = self._handles()
            meta_copy = dict(self._meta)

        results = []
        for h in handles:
            ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
            results.append(self._status_from_handle(h, meta_copy.get(ih)))
        return results

    def _status_from_handle(
        self,
        handle: lt.torrent_handle,
        meta: dict[str, str] | None = None,
    ) -> DownloadStatus:
        """Build a DownloadStatus from a torrent_handle."""
        st = handle.status()
        errc = st.errc
        errc_value = errc.value() if errc else None

        state = _map_state(
            state=st.state,
            flags=st.flags,
            is_seeding=st.is_seeding,
            is_finished=st.is_finished,
            errc_value=errc_value,
            download_rate=st.download_rate,
            num_peers=st.num_peers,
        )

        download_rate = st.download_rate
        total_wanted = st.total_wanted
        total_wanted_done = st.total_wanted_done

        if download_rate > 0:
            eta_seconds = (total_wanted - total_wanted_done) // download_rate
            speed_bps = download_rate
        else:
            eta_seconds = None
            speed_bps = None

        save_path = st.save_path
        content_path = os.path.join(save_path, st.name) if save_path else ""

        category = meta.get("category", "") if meta else ""

        # Ratio: all_time_upload / max(all_time_download, total_wanted_done)
        all_time_upload = st.all_time_upload
        all_time_download = st.all_time_download
        total_wanted_done = st.total_wanted_done
        denom = max(all_time_download, total_wanted_done)
        if denom == 0:
            ratio = 0.0
        else:
            ratio = round(all_time_upload / denom, 3)

        # Seeding seconds from seeding_duration (timedelta)
        seeding_duration = st.seeding_duration
        if seeding_duration is not None:
            seeding_seconds = int(seeding_duration.total_seconds())
        else:
            seeding_seconds = 0

        # Inactive seconds: seconds since the last upload. If the torrent
        # never uploaded, fall back to the time since it finished so it still
        # counts as inactive.
        last_upload = st.last_upload
        if last_upload is not None:
            if last_upload.tzinfo is not None:
                now = datetime.now(last_upload.tzinfo)
            else:
                now = datetime.now()
            inactive_seconds = max(0, int((now - last_upload).total_seconds()))
        elif st.completed_time > 0:
            inactive_seconds = max(0, int(time.time() - st.completed_time))
        else:
            inactive_seconds = None

        # Upload stats and the pause flag, read from the same libtorrent
        # status.  Upload speed mirrors the download-speed handling: 0 means
        # "not uploading" and is reported as None.  Uploaded bytes and peer
        # count are cumulative counters, so 0 is a real value.  "paused" comes
        # from the torrent flags, never from the mapped state: a finished and
        # paused torrent still maps to COMPLETED, so the paused flag is what
        # tells a caller it is not actually seeding.
        upload_rate = st.upload_rate
        upload_bps = upload_rate if upload_rate > 0 else None
        uploaded_bytes = int(all_time_upload)
        num_peers = int(st.num_peers)
        paused = bool(st.flags & lt.torrent_flags.paused)

        ih = handle.info_hashes()
        hash_hex = str(ih.v1) if ih.v1 else str(ih.v2)[:40]
        return DownloadStatus(
            hash=hash_hex,
            name=st.name,
            state=state,
            raw_state=str(st.state),
            progress=st.progress,
            size_bytes=total_wanted,
            downloaded_bytes=total_wanted_done,
            eta_seconds=eta_seconds,
            speed_bps=speed_bps,
            save_path=save_path,
            content_path=content_path,
            category=category,
            ratio=ratio,
            seeding_seconds=seeding_seconds,
            inactive_seconds=inactive_seconds,
            upload_bps=upload_bps,
            uploaded_bytes=uploaded_bytes,
            num_peers=num_peers,
            paused=paused,
        )

    def remove(self, hash: str, *, delete_files: bool = False) -> bool:
        """Remove a torrent. Returns False if unknown."""
        with self._lock:
            handles = self._handles()
            self._removed_hashes.add(hash)

        for h in handles:
            ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
            if ih == hash:
                flags = lt.session.delete_files if delete_files else 0
                self._session.remove_torrent(h, flags)
                self._delete_meta(hash)
                self._delete_resume(hash)
                return True

        with self._lock:
            self._removed_hashes.discard(hash)
        return False

    def ensure_category(self, name: str) -> Path:
        """Validate and create a category directory. Returns the Path."""
        if not _TAG_RE.match(name):
            raise ValueError(f"Invalid category name: {name!r}")
        cat_dir = self._download_dir / name
        cat_dir.mkdir(parents=True, exist_ok=True)
        return cat_dir

    def queue_position(self, hash: str) -> int | None:
        """Return the queue position for *hash*.

        Returns ``None`` when the hash is unknown (or the session is not
        running) and when libtorrent reports -1, i.e. the torrent is not
        queued (seeding or finished).
        """
        with self._lock:
            h = _find_handle(self._session, hash)
        if h is None:
            return None
        qp = h.queue_position()
        return None if qp == -1 else qp

    def queue_positions(self) -> dict[str, int | None]:
        """Return ``{hash: queue_position}`` for all torrents in one scan."""
        with self._lock:
            handles = self._handles()
        positions: dict[str, int | None] = {}
        for h in handles:
            ih = h.info_hashes()
            qp = h.queue_position()
            positions[str(ih.v1) if ih.v1 else str(ih.v2)[:40]] = None if qp == -1 else qp
        return positions

    def action(self, hash: str, action: str) -> bool:
        """Perform a single action on a torrent.

        Returns ``False`` when the hash is unknown; libtorrent failures are
        propagated so callers can report them instead of silently ignoring
        them. Raises ``ValueError`` for an unknown action name.
        """
        if action not in ACTIONS:
            raise ValueError(f"Unknown action: {action!r}")

        with self._lock:
            h = _find_handle(self._session, hash)
        if h is None:
            return False

        if action == "pause":
            h.pause()
            h.unset_flags(lt.torrent_flags.auto_managed)
            self._set_user_paused(_hash_key(h), True)
        elif action == "resume":
            with self._lock:
                queueing = self._engine_settings.queueing_enabled
            if queueing:
                h.set_flags(lt.torrent_flags.auto_managed)
            else:
                # Queueing is off: auto_managed would put this torrent back
                # under the (disabled) queue manager, so resume it directly.
                h.unset_flags(lt.torrent_flags.auto_managed)
            h.resume()
            self._set_user_paused(_hash_key(h), False)
        elif action == "force_start":
            h.unset_flags(lt.torrent_flags.auto_managed)
            h.resume()
            self._set_user_paused(_hash_key(h), False)
        elif action == "recheck":
            h.force_recheck()
        elif action == "reannounce":
            # The installed signature is force_reannounce(seconds, flags).
            h.force_reannounce(0)
        elif action == "queue_top":
            h.queue_position_top()
        elif action == "queue_up":
            h.queue_position_up()
        elif action == "queue_down":
            h.queue_position_down()
        elif action == "queue_bottom":
            h.queue_position_bottom()
        return True

    def pause_all(self) -> None:
        """Pause all torrents and clear auto_managed so they stay paused."""
        for h in self._handles():
            try:
                h.pause()
                h.unset_flags(lt.torrent_flags.auto_managed)
                self._set_user_paused(_hash_key(h), True)
            except Exception:
                pass

    def resume_all(self) -> None:
        """Resume all paused torrents (auto_managed only while queueing is on)."""
        with self._lock:
            queueing = self._engine_settings.queueing_enabled
        for h in self._handles():
            try:
                h.resume()
                if queueing:
                    h.set_flags(lt.torrent_flags.auto_managed)
                else:
                    # Same rule as the resume action: with queueing off,
                    # torrents are resumed directly, not auto-managed.
                    h.unset_flags(lt.torrent_flags.auto_managed)
                self._set_user_paused(_hash_key(h), False)
            except Exception:
                pass

    def add_peer(self, hash: str, host: str, port: int) -> None:
        """Connect an explicit peer to a torrent."""
        with self._lock:
            handles = self._handles()
        for h in handles:
            ih = str(h.info_hashes().v1) if h.info_hashes().v1 else str(h.info_hashes().v2)[:40]
            if ih == hash:
                h.connect_peer((host, port))
                return
        raise ValueError(f"No torrent found with hash {hash}")

    # -- engine settings -----------------------------------------------------

    def listen_port(self) -> int | None:
        """Return the bound listening port, or None when not started.

        Unlike the ``listen_interfaces`` reported by libtorrent's
        ``get_settings()`` (the requested string, e.g. ``"127.0.0.1:0"``),
        this is the port the session is actually listening on.
        """
        if self._session is None:
            return None
        return self._session.listen_port()

    def get_engine_settings(self) -> EngineSettings:
        """Return the current engine settings (the persisted values)."""
        with self._lock:
            return self._engine_settings

    def update_engine_settings(self, new: EngineSettings) -> EngineSettings:
        """Save *new* settings, apply them live, and return them."""
        save(self._state_dir, new)
        with self._lock:
            lt_settings = self._lt_settings_for(new)
            session = self._session
            old = self._engine_settings
        if session is not None:
            # apply_settings can block briefly (it may rebind listen sockets),
            # so it runs outside self._lock; nothing it touches is guarded.
            session.apply_settings(lt_settings)
            # Switching queueing off: torrents are not auto-managed.  Clear
            # the flag on every existing torrent (clearing pauses the
            # torrent, so resume it right after).  Switching it back on:
            # set the flag again so the queue manages them.  Torrents the
            # user paused stay paused in both directions: their flag stays
            # cleared and they are never resumed.
            if new.queueing_enabled != old.queueing_enabled:
                for handle in self._handles():
                    try:
                        if self._is_user_paused(_hash_key(handle)):
                            handle.unset_flags(lt.torrent_flags.auto_managed)
                        elif new.queueing_enabled:
                            handle.set_flags(lt.torrent_flags.auto_managed)
                        else:
                            handle.unset_flags(lt.torrent_flags.auto_managed)
                            handle.resume()
                    except Exception:
                        pass
        with self._lock:
            self._engine_settings = new
        return new

    def get_engine_status(self) -> bool:
        """Return True when the saved pex differs from the running session's.

        PeX can only be set when the session is created, so a saved pex that
        differs from the one the running session was built with means an
        engine restart is required for it to take effect.
        """
        with self._lock:
            return self._engine_settings.pex != self._pex_at_start

    def _lt_settings_for(self, engine_settings: EngineSettings) -> dict[str, Any]:
        """Map *engine_settings* to libtorrent, with extra_settings on top.

        ``extra_settings`` (constructor/test overrides) always win: at
        ``start()`` and after every ``update_engine_settings()``, so both
        paths agree.
        """
        lt_settings = to_lt(engine_settings, self._listen_host)
        lt_settings.update(self._extra_settings)
        return lt_settings

    # -- detail / file priority ----------------------------------------------

    def detail(self, hash: str) -> dict[str, Any] | None:
        """Return detail dict for *hash* (trackers, peers, files), or None."""
        with self._lock:
            h = _find_handle(self._session, hash)
        if h is None:
            return None

        # Trackers
        trackers = [_tracker_to_dict(t) for t in h.trackers()]

        # Peers
        peers: list[dict[str, Any]] = []
        for p in h.get_peer_info():
            host, port = p.ip
            client = p.client
            if isinstance(client, bytes):
                client = client.decode("utf-8", errors="replace")
            peers.append({
                "ip": f"{host}:{port}",
                "client": str(client) if client else "",
                "progress": float(p.progress) if p.progress is not None else 0.0,
                "down_bps": int(p.down_speed) if p.down_speed is not None else 0,
                "up_bps": int(p.up_speed) if p.up_speed is not None else 0,
            })

        # Files
        files: list[dict[str, Any]] = []
        ti = h.torrent_file()
        if ti is not None:
            try:
                L = ti.layout()
                num = L.num_files()
            except Exception:
                num = 0
            fp = h.file_progress()
            fp_list = list(fp) if fp else []
            priorities = h.get_file_priorities()
            priorities_list = list(priorities) if priorities else []
            for i in range(num):
                size = L.file_size(i)
                done = fp_list[i] if i < len(fp_list) else 0
                prio = priorities_list[i] if i < len(priorities_list) else 4
                if size == 0:
                    prog = 1.0
                else:
                    prog = done / size if done is not None else 0.0
                files.append({
                    "index": i,
                    "path": L.file_path(i),
                    "size": size,
                    "progress": float(prog),
                    "priority": prio,
                })

        return {
            "trackers": trackers,
            "peers": peers,
            "files": files,
        }

    def set_file_priority(
        self, hash: str, index: int, priority: int
    ) -> bool:
        """Set file priority for *index* in torrent *hash*.

        Returns ``False`` for an unknown hash (whatever the priority is).
        Raises ``ValueError`` when the torrent has no metadata yet, when
        *index* is out of range, or when *priority* is not 0..7.
        """
        with self._lock:
            h = _find_handle(self._session, hash)
        if h is None:
            return False

        if isinstance(priority, bool) or not isinstance(priority, int):
            raise ValueError(f"Priority must be an integer, got {priority!r}")
        if priority < 0 or priority > 7:
            raise ValueError(f"Priority must be 0..7, got {priority}")

        ti = h.torrent_file()
        if ti is None:
            # Known torrent, metadata not received yet: a client error (422),
            # not an unknown hash (404).
            raise ValueError("No metadata yet")

        try:
            layout = ti.layout()
            num = layout.num_files()
        except Exception:
            raise ValueError("No metadata yet") from None

        if index < 0 or index >= num:
            raise ValueError(
                f"File index {index} out of range (0..{num - 1})"
            )

        h.file_priority(index, priority)
        return True
