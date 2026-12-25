"""Downloaded Cardigann definition store (refresh, cache, lookup).

The store keeps a flat cache of ``<version>/<file>.yml`` definitions under
``<config_dir>/definitions/<version>/``, a cached catalogue and manifest at
``<config_dir>/definitions/``, and a custom directory at
``<config_dir>/definitions/custom/`` (written by the custom-definitions slice).

Refresh is guarded by a non-blocking lock: a second concurrent refresh is
skipped rather than queued. On any failure the cached files and
``catalogue.json`` are left untouched; only the manifest's
``last_attempt_at`` moves.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import tempfile
import threading
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from all_togetharr.indexers.cardigann import (
    CardigannDefinition,
    DefinitionError,
    load_definition,
    load_definition_text,
)

FILE_RE = re.compile(r"[A-Za-z0-9._-]+")
MAX_ENTRY_BYTES = 1_000_000
MAX_TOTAL_BYTES = 50_000_000
MAX_PACKAGE_BYTES = 50_000_000

_ENTRY_CHUNK = 64 * 1024

# (stat key of catalogue.json, entries, file -> id)
_CatalogueCache = tuple[tuple[int, int] | None, list[dict], dict[str, str]]

__all__ = [
    "FILE_RE",
    "MAX_ENTRY_BYTES",
    "MAX_TOTAL_BYTES",
    "MAX_PACKAGE_BYTES",
    "blob_sha",
    "RefreshResult",
    "DefinitionStore",
]


def blob_sha(data: bytes) -> str:
    """Return the git blob SHA-1 of *data*."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: dict) -> None:
    _atomic_write(path, json.dumps(payload, indent=2).encode("utf-8"))


@dataclass
class RefreshResult:
    ok: bool
    skipped: bool = False  # another refresh was running
    updated: int = 0
    unchanged: int = 0
    refused: list[str] = field(default_factory=list)  # file names
    error: str | None = None


class DefinitionStore:
    def __init__(
        self,
        config_dir: Path,
        *,
        base_url: str = "https://indexers.prowlarr.com",
        branch: str = "master",
        version: str = "11",
        transport: Any = None,
        proxy: str | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._config_dir = Path(config_dir)
        self._base_url = base_url
        self._branch = branch
        self._version = version
        self._transport = transport
        self._proxy = proxy
        self._clock = clock
        self._lock = threading.Lock()
        self._catalogue_cache: _CatalogueCache | None = None

    def configure(self, *, branch: str, version: str, proxy: str | None) -> None:
        """Apply the stored branch, version and proxy before a refresh."""
        self._branch = branch
        self._version = version
        self._proxy = proxy

    # -- paths -------------------------------------------------------------

    @property
    def root(self) -> Path:
        return self._config_dir / "definitions"

    @property
    def cache_dir(self) -> Path:
        return self.root / self._version

    @property
    def custom_dir(self) -> Path:
        return self.root / "custom"

    @property
    def catalogue_path(self) -> Path:
        return self.root / "catalogue.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    def _catalogue_url(self) -> str:
        return f"{self._base_url}/{self._branch}/{self._version}"

    def _package_url(self) -> str:
        return f"{self._base_url}/{self._branch}/{self._version}/package.zip"

    # -- cached reads --------------------------------------------------------

    def catalogue(self) -> list[dict]:
        """Return the cached catalogue, re-parsed only when catalogue.json changes."""
        return self._catalogue_cached()[0]

    def _catalogue_cached(self) -> tuple[list[dict], dict[str, str]]:
        """Return ``(entries, file -> id)`` cached on catalogue.json's stat key."""
        try:
            stat = self.catalogue_path.stat()
            key: tuple[int, int] | None = (stat.st_mtime_ns, stat.st_size)
        except OSError:
            key = None
        cache = self._catalogue_cache
        if cache is not None and cache[0] == key:
            return cache[1], cache[2]
        entries = self._read_catalogue()
        file_to_id: dict[str, str] = {}
        for item in entries:
            if not isinstance(item, dict):
                continue
            file = item.get("file")
            item_id = item.get("id")
            if (
                isinstance(file, str)
                and isinstance(item_id, str)
                and item_id
                and file not in file_to_id
            ):
                file_to_id[file] = item_id
        self._catalogue_cache = (key, entries, file_to_id)
        return entries, file_to_id

    def _read_catalogue(self) -> list[dict]:
        try:
            data = json.loads(self.catalogue_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []

    def manifest(self) -> dict:
        try:
            data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def last_success_at(self) -> datetime | None:
        raw = self.manifest().get("last_success_at")
        if not isinstance(raw, str) or not raw:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None

    def is_due(self, hours: float) -> bool:
        raw = self.manifest().get("last_attempt_at")
        if not isinstance(raw, str) or not raw:
            return True
        try:
            last = datetime.fromisoformat(raw)
        except ValueError:
            return True
        return (self._clock() - last) > timedelta(hours=hours)

    # -- refresh -------------------------------------------------------------

    def refresh(self) -> RefreshResult:
        if self._base_url == "":
            return RefreshResult(ok=False, error="definition updates are off")
        if not self._lock.acquire(blocking=False):
            return RefreshResult(ok=False, skipped=True)
        try:
            return self._refresh_locked()
        finally:
            self._lock.release()

    def _refresh_locked(self) -> RefreshResult:
        now = self._clock()
        iso = now.isoformat()
        try:
            client = httpx.Client(
                transport=self._transport,
                proxy=self._proxy,
                timeout=30,
                follow_redirects=True,
            )
        except (ValueError, httpx.InvalidURL):
            return self._fail("proxy: unsupported or invalid", iso)
        try:
            with client:
                return self._refresh_with_client(client, now, iso)
        except httpx.HTTPError:
            return self._fail("catalogue: unreachable", iso)
        except Exception as exc:
            return self._fail(f"refresh: {type(exc).__name__}", iso)

    def _refresh_with_client(
        self, client: httpx.Client, now: datetime, iso: str
    ) -> RefreshResult:
        try:
            response = client.get(self._catalogue_url())
        except httpx.HTTPError:
            return self._fail("catalogue: unreachable", iso)
        if response.status_code != 200:
            return self._fail(f"catalogue: HTTP {response.status_code}", iso)
        try:
            catalogue = response.json()
        except ValueError:
            return self._fail("catalogue: bad response", iso)
        if not isinstance(catalogue, list):
            return self._fail("catalogue: bad response", iso)

        cache_dir = self.cache_dir
        changed: list[dict] = []
        unchanged = 0
        refused: list[str] = []
        for entry in catalogue:
            if not isinstance(entry, dict):
                refused.append(str(entry))
                continue
            file = entry.get("file")
            if not isinstance(file, str) or not FILE_RE.fullmatch(file):
                refused.append(file if isinstance(file, str) else str(file))
                continue
            sha = entry.get("sha")
            if not isinstance(sha, str) or not sha:
                refused.append(file)
                continue
            cache_file = cache_dir / f"{file}.yml"
            local_sha = None
            try:
                local_sha = blob_sha(cache_file.read_bytes())
            except OSError:
                local_sha = None
            if local_sha == sha:
                unchanged += 1
                continue
            changed.append(entry)

        if changed:
            data = bytearray()
            too_large = False
            try:
                with client.stream("GET", self._package_url()) as response:
                    if response.status_code != 200:
                        return self._fail(f"package: HTTP {response.status_code}", iso)
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_PACKAGE_BYTES:
                            too_large = True
                            break
            except httpx.HTTPError:
                return self._fail("package: unreachable", iso)
            if too_large:
                return self._fail("package: too large", iso)
            try:
                archive = zipfile.ZipFile(io.BytesIO(bytes(data)))
            except zipfile.BadZipFile:
                return self._fail("package: bad response", iso)
            try:
                updated, refused_files = self._write_changed(archive, changed)
            finally:
                archive.close()
        else:
            updated = 0
            refused_files = []

        refused.extend(refused_files)

        manifest = self.manifest()
        files = dict(manifest.get("files") or {})
        for entry in changed:
            file = entry["file"]
            if file in refused:
                continue
            cache_file = cache_dir / f"{file}.yml"
            try:
                data = cache_file.read_bytes()
            except OSError:
                continue
            files[file] = {
                "sha": entry["sha"],
                "sha256": hashlib.sha256(data).hexdigest(),
                "fetched_at": iso,
            }

        _atomic_write_json(self.catalogue_path, catalogue)
        self._catalogue_cache = None  # rewritten: drop the parsed cache
        _atomic_write_json(
            self.manifest_path,
            {
                "last_attempt_at": iso,
                "last_success_at": iso,
                "files": files,
            },
        )
        return RefreshResult(
            ok=True,
            updated=updated,
            unchanged=unchanged,
            refused=refused,
        )

    def _write_changed(
        self, archive: zipfile.ZipFile, changed: list[dict]
    ) -> tuple[int, list[str]]:
        updated = 0
        refused_files: list[str] = []
        total = 0
        cache_dir = self.cache_dir
        for entry in changed:
            file = entry["file"]
            try:
                info = archive.getinfo(f"{file}.yml")
            except KeyError:
                refused_files.append(file)
                continue
            if info.file_size > MAX_ENTRY_BYTES:
                refused_files.append(file)
                continue
            data = self._read_entry(archive, info)
            if data is None or len(data) > MAX_ENTRY_BYTES:
                refused_files.append(file)
                continue
            if total + len(data) > MAX_TOTAL_BYTES:
                refused_files.append(file)
                continue
            if blob_sha(data) != entry["sha"]:
                refused_files.append(file)
                continue
            try:
                definition = load_definition_text(
                    data.decode("utf-8-sig"), source=f"{file}.yml"
                )
            except (DefinitionError, UnicodeDecodeError):
                refused_files.append(file)
                continue
            entry_id = entry.get("id")
            if not isinstance(entry_id, str) or definition.id != entry_id:
                refused_files.append(file)
                continue
            cache_dir.mkdir(parents=True, exist_ok=True)
            _atomic_write(cache_dir / f"{file}.yml", data)
            total += len(data)
            updated += 1
        return updated, refused_files

    @staticmethod
    def _read_entry(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes | None:
        """Read one entry in chunks; None when more than MAX_ENTRY_BYTES arrive."""
        try:
            with archive.open(info) as handle:
                total = 0
                while total <= MAX_ENTRY_BYTES:
                    chunk = handle.read(_ENTRY_CHUNK)
                    if not chunk:
                        break
                    total += len(chunk)
                if total > MAX_ENTRY_BYTES:
                    return None
            with archive.open(info) as handle:
                return handle.read(MAX_ENTRY_BYTES + 1)
        except (RuntimeError, NotImplementedError, zipfile.BadZipFile, OSError):
            return None

    def _fail(self, error: str, iso: str) -> RefreshResult:
        try:
            manifest = self.manifest()
            manifest["last_attempt_at"] = iso
            _atomic_write_json(self.manifest_path, manifest)
        except Exception:
            pass  # a failing manifest write must not turn a failure into a crash
        return RefreshResult(ok=False, error=error)

    # -- lookup --------------------------------------------------------------

    def _id_for(self, file: str) -> str:
        return self._catalogue_cached()[1].get(file) or file

    def _lookup_paths(self, file: str) -> list[Path]:
        definition_id = self._id_for(file)
        return [
            self.custom_dir / f"{definition_id}.yml",
            self.custom_dir / f"{file}.yml",
            self.cache_dir / f"{file}.yml",
        ]

    def load(self, file: str) -> CardigannDefinition:
        if not isinstance(file, str) or not FILE_RE.fullmatch(file):
            raise LookupError(file)
        for path in self._lookup_paths(file):
            if path.is_file():
                return load_definition(path)
        raise LookupError(file)

    def exists(self, file: str) -> bool:
        if not isinstance(file, str) or not FILE_RE.fullmatch(file):
            return False
        return any(path.is_file() for path in self._lookup_paths(file))
