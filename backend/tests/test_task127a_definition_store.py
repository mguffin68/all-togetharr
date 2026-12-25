"""Tests for backend/src/all_togetharr/indexers/definitions.py (task 127a)."""

import io
import threading
import tracemalloc
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from all_togetharr.indexers.definitions import (
    MAX_ENTRY_BYTES,
    MAX_TOTAL_BYTES,
    DefinitionStore,
    blob_sha,
)

BASE = "https://indexers.prowlarr.com"
CATALOGUE_PATH = "/master/11"
PACKAGE_PATH = "/master/11/package.zip"


def minimal_yaml(id: str, name: str) -> str:
    return f"""\
id: {id}
name: {name}
links: ["https://tracker.test/"]
caps:
  categorymappings:
    - {{id: 1, cat: Movies}}
  modes:
    search: [q]
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
"""


def build_zip(files: dict[str, bytes], compression=zipfile.ZIP_STORED) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def entry(id: str, file: str, yml_bytes: bytes, sha: str | None = None) -> dict:
    return {
        "id": id,
        "file": file,
        "name": id,
        "type": "public",
        "language": "en-US",
        "protocol": "torrent",
        "links": ["https://tracker.test/"],
        "settings": [],
        "sha": sha if sha is not None else blob_sha(yml_bytes),
    }


class FakeSite:
    def __init__(self, catalogue, package_bytes, *, catalogue_status=200, package_status=200):
        self.catalogue = catalogue
        self.package_bytes = package_bytes
        self.catalogue_status = catalogue_status
        self.package_status = package_status
        self.requests: list[str] = []

    def handler(self, request):
        path = request.url.path
        self.requests.append(path)
        if path == CATALOGUE_PATH:
            if self.catalogue_status != 200:
                return httpx.Response(self.catalogue_status, text="nope")
            return httpx.Response(200, json=self.catalogue)
        if path == PACKAGE_PATH:
            if self.package_status != 200:
                return httpx.Response(self.package_status, text="nope")
            return httpx.Response(200, content=self.package_bytes)
        return httpx.Response(404, text="nope")

    def count(self, path: str) -> int:
        return self.requests.count(path)


class MutableClock:
    def __init__(self, now: datetime):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now = self.now + timedelta(**kwargs)


def make_store(tmp_path, site, clock, base_url=BASE):
    return DefinitionStore(
        tmp_path,
        base_url=base_url,
        branch="master",
        version="11",
        transport=httpx.MockTransport(site.handler),
        clock=clock,
    )


def two_entry_site():
    yml_a = minimal_yaml("alpha", "Alpha").encode()
    yml_b = minimal_yaml("beta", "Beta").encode()
    catalogue = [entry("alpha", "alpha", yml_a), entry("beta", "beta", yml_b)]
    package = build_zip({"alpha.yml": yml_a, "beta.yml": yml_b})
    return FakeSite(catalogue, package), yml_a, yml_b


def test_first_refresh(tmp_path):
    site, _, _ = two_entry_site()
    clock = MutableClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    result = store.refresh()

    assert result.ok
    assert result.updated == 2
    assert result.refused == []
    cache = tmp_path / "definitions" / "11"
    assert (cache / "alpha.yml").is_file()
    assert (cache / "beta.yml").is_file()
    assert len(store.catalogue()) == 2
    assert store.last_success_at() == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    definition = store.load("alpha")
    assert definition.id == "alpha"
    assert definition.name == "Alpha"


def test_second_refresh_unchanged(tmp_path):
    site, _, _ = two_entry_site()
    clock = MutableClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    first = store.refresh()
    assert first.ok
    result = store.refresh()

    assert result.ok
    assert result.updated == 0
    assert result.unchanged == 2
    assert site.count(PACKAGE_PATH) == 1
    assert site.count(CATALOGUE_PATH) == 2


def test_catalogue_503_keeps_files_and_last_success(tmp_path):
    site, _, _ = two_entry_site()
    clock = MutableClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    first = store.refresh()
    assert first.ok

    site.catalogue_status = 503
    clock.advance(hours=1)
    result = store.refresh()

    assert not result.ok
    assert result.error == "catalogue: HTTP 503"
    cache = tmp_path / "definitions" / "11"
    assert (cache / "alpha.yml").is_file()
    assert (cache / "beta.yml").is_file()
    assert store.last_success_at() == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    manifest = store.manifest()
    assert manifest["last_attempt_at"] == datetime(2026, 1, 1, 13, 0, 0, tzinfo=UTC).isoformat()
    assert not store.is_due(24)
    clock.advance(hours=25)
    assert store.is_due(24)


def test_refused_entries_write_nothing(tmp_path):
    yml_sha = minimal_yaml("bad-sha", "BadSha").encode()
    yml_id = minimal_yaml("other", "Other").encode()
    catalogue = [
        entry("bad-sha", "bad-sha", yml_sha, sha="0" * 40),
        entry("mismatch", "mismatch", yml_id),
        {"id": "evil", "file": "../evil", "name": "evil", "sha": "0" * 40},
    ]
    package = build_zip({"bad-sha.yml": yml_sha, "mismatch.yml": yml_id})
    site = FakeSite(catalogue, package)
    clock = MutableClock(datetime(2026, 1, 1, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    result = store.refresh()

    assert result.ok
    assert result.updated == 0
    assert set(result.refused) == {"bad-sha", "mismatch", "../evil"}
    assert list(tmp_path.rglob("*.yml")) == []


def test_lock_held_and_base_url_off(tmp_path):
    site, _, _ = two_entry_site()
    clock = MutableClock(datetime(2026, 1, 1, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    # a held lock makes refresh() skip; the daemon thread + join(timeout) keeps
    # this test from hanging even if the lock were acquired blocking
    store._lock.acquire()
    results = {}

    def run():
        results["result"] = store.refresh()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=5)
    try:
        assert not thread.is_alive(), "refresh() hung waiting for the lock"
        assert results["result"].skipped
        assert not results["result"].ok
        assert site.requests == []
    finally:
        store._lock.release()

    off_site = FakeSite([], b"")
    off_store = make_store(tmp_path, off_site, clock, base_url="")
    result = off_store.refresh()

    assert not result.ok
    assert result.error == "definition updates are off"
    assert off_site.requests == []


def test_custom_definition_shadows_cache(tmp_path):
    yml_x = minimal_yaml("x-api", "XApi").encode()
    catalogue = [entry("x-api", "x", yml_x)]
    package = build_zip({"x.yml": yml_x})
    site = FakeSite(catalogue, package)
    clock = MutableClock(datetime(2026, 1, 1, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    custom_dir = tmp_path / "definitions" / "custom"
    custom_dir.mkdir(parents=True)
    (custom_dir / "x-api.yml").write_text(minimal_yaml("x-api", "CustomX"))

    result = store.refresh()

    assert result.ok
    assert result.updated == 1
    definition = store.load("x")
    assert definition.name == "CustomX"
    with pytest.raises(LookupError):
        store.load("../x")


# -- kill tests from the 127a review (zip bomb, lying zip, missing id) ------


def test_oversized_zip_entry_not_decompressed(tmp_path):
    """A zip entry larger than MAX_ENTRY_BYTES is refused before it is read.

    The bomb is DEFLATE-compressed so the package itself is tiny: any peak
    above MAX_ENTRY_BYTES can only come from decompressing the entry.
    """
    big = b"A" * (MAX_ENTRY_BYTES + 1000)
    package = build_zip({"bomb.yml": big}, compression=zipfile.ZIP_DEFLATED)
    site = FakeSite([entry("bomb", "bomb", big)], package)
    store = make_store(tmp_path, site, MutableClock(datetime(2026, 1, 1, tzinfo=UTC)))

    tracemalloc.start()
    result = store.refresh()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert result.ok
    assert result.refused == ["bomb"]
    assert not (tmp_path / "definitions" / "11" / "bomb.yml").exists()
    assert peak < MAX_ENTRY_BYTES, f"{peak} bytes decompressed for a refused entry"


def test_lying_zip_entry_refused(tmp_path):
    """A zip that declares a small file_size but holds more is refused too."""
    big = b"A" * (MAX_ENTRY_BYTES + 1000)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        info = zipfile.ZipInfo("lie.yml")
        info.file_size = 500  # the central directory lies
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, big)
    site = FakeSite([entry("lie", "lie", big)], buffer.getvalue())
    store = make_store(tmp_path, site, MutableClock(datetime(2026, 1, 1, tzinfo=UTC)))

    tracemalloc.start()
    result = store.refresh()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert result.ok
    assert result.refused == ["lie"]
    assert peak < MAX_ENTRY_BYTES, f"{peak} bytes decompressed for a refused entry"


def test_entry_without_id_is_refused_not_crash(tmp_path):
    """A catalogue entry without a usable id is refused, never a KeyError."""
    yml = minimal_yaml("noid", "NoId").encode()
    catalogue = [entry("noid", "noid", yml)]
    del catalogue[0]["id"]
    site = FakeSite(catalogue, build_zip({"noid.yml": yml}))
    store = make_store(tmp_path, site, MutableClock(datetime(2026, 1, 1, tzinfo=UTC)))

    result = store.refresh()  # must not raise

    assert result.ok
    assert result.refused == ["noid"]
    assert not (tmp_path / "definitions" / "11" / "noid.yml").exists()


def test_bad_proxy_is_reported_not_raised(tmp_path):
    """An unusable proxy is reported; refresh() never raises and sends nothing."""
    for proxy in ("garbage://x", "not a url at all", "http://[::1"):
        store = DefinitionStore(tmp_path, proxy=proxy)
        result = store.refresh()  # must not raise
        assert not result.ok
        assert not result.skipped
        assert result.error == "proxy: unsupported or invalid"


# -- kill tests from the 127a review (package, traversal, is_due) -----------


def test_oversized_package_is_refused(tmp_path):
    """The package download is streamed and capped at MAX_PACKAGE_BYTES."""
    pad = b"\0" * (MAX_TOTAL_BYTES + 10_000_000)  # 60 MB package, cap is 50 MB
    site = FakeSite([entry("pad", "pad", pad)], build_zip({"pad.yml": pad}))
    store = make_store(tmp_path, site, MutableClock(datetime(2026, 1, 1, tzinfo=UTC)))

    result = store.refresh()

    assert not result.ok
    assert result.error == "package: too large"
    assert not (tmp_path / "definitions" / "catalogue.json").exists()
    assert list((tmp_path / "definitions" / "11").rglob("*.yml")) == []


def test_traversal_entry_is_refused_and_never_written(tmp_path):
    """A ../ entry in the catalogue (and the zip) never escapes the cache dir."""
    yml = minimal_yaml("evil", "Evil").encode()
    catalogue = [entry("evil", "../evil", yml)]
    package = build_zip({"../evil.yml": yml})
    site = FakeSite(catalogue, package)
    store = make_store(tmp_path, site, MutableClock(datetime(2026, 1, 1, tzinfo=UTC)))

    result = store.refresh()

    assert result.ok
    assert "../evil" in result.refused
    assert list(tmp_path.rglob("*.yml")) == [], "a ../ file escaped the cache dir"


def test_is_due_uses_last_attempt_not_last_success(tmp_path):
    yml = minimal_yaml("alpha", "Alpha").encode()
    site = FakeSite([entry("alpha", "alpha", yml)], build_zip({"alpha.yml": yml}))
    clock = MutableClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    assert store.refresh().ok
    clock.advance(hours=1)
    site.catalogue_status = 503
    assert not store.refresh().ok  # last_success=12:00, last_attempt=13:00
    clock.advance(hours=23, minutes=30)  # 23.5 h since the attempt, 24.5 h since the success
    assert not store.is_due(24), "is_due must follow last_attempt_at, not last_success_at"


def test_failed_package_fetch_keeps_old_catalogue(tmp_path):
    """A dead package endpoint leaves the cached files, catalogue and manifest."""
    yml_a = minimal_yaml("alpha", "Alpha").encode()
    yml_b = minimal_yaml("beta", "Beta").encode()
    site = FakeSite(
        [entry("alpha", "alpha", yml_a)], build_zip({"alpha.yml": yml_a})
    )
    clock = MutableClock(datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)
    assert store.refresh().ok
    assert len(store.catalogue()) == 1

    site.catalogue = [entry("alpha", "alpha", yml_a), entry("beta", "beta", yml_b)]
    site.package_status = 503
    result = store.refresh()

    assert not result.ok
    assert result.error == "package: HTTP 503"
    assert len(store.catalogue()) == 1
    assert "beta" not in (tmp_path / "definitions" / "manifest.json").read_text()
    assert (tmp_path / "definitions" / "11" / "alpha.yml").read_bytes() == yml_a


# -- lock: a second refresh is skipped, never queued ------------------------


def test_refresh_with_lock_held_is_skipped_without_hanging(tmp_path):
    site, _, _ = two_entry_site()
    clock = MutableClock(datetime(2026, 1, 1, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)

    assert store._lock.acquire(blocking=False)
    results = {}

    def run():
        results["result"] = store.refresh()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(timeout=5)

    assert not thread.is_alive(), "refresh() hung waiting for the lock"
    assert results["result"].skipped
    assert not results["result"].ok
    assert site.requests == []
    store._lock.release()


# -- catalogue cache: parsed once per (st_mtime_ns, st_size) -----------------


def test_catalogue_json_parsed_once_per_version(tmp_path, monkeypatch):
    yml_alpha = minimal_yaml("alpha", "Alpha").encode()
    site = FakeSite([entry("alpha", "alpha", yml_alpha)], build_zip({"alpha.yml": yml_alpha}))
    clock = MutableClock(datetime(2026, 1, 1, tzinfo=UTC))
    store = make_store(tmp_path, site, clock)
    assert store.refresh().ok

    catalogue_path = store.catalogue_path
    reads = []
    real_read_text = Path.read_text

    def counting_read_text(self, *args, **kwargs):
        if self == catalogue_path:
            reads.append(self)
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    for _ in range(5):
        assert store.exists("alpha")
    assert len(reads) <= 1, (
        f"{len(reads)} parses of catalogue.json for 5 exists() calls on an unchanged file"
    )

    # a refresh that rewrites catalogue.json invalidates the cache
    yml_gamma = minimal_yaml("gamma", "Gamma").encode()
    site.catalogue = [
        entry("alpha", "alpha", yml_alpha),
        entry("gamma", "gamma", yml_gamma),
    ]
    site.package_bytes = build_zip({"gamma.yml": yml_gamma})
    reads.clear()
    assert store.refresh().ok
    assert store.exists("gamma")
    assert store.load("gamma").id == "gamma"
    assert len(reads) >= 1, "a rewritten catalogue.json was never re-parsed"
