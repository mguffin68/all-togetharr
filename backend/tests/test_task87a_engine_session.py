"""Tests for EngineSession — real libtorrent on 127.0.0.1."""

import os
import time
from pathlib import Path

import libtorrent as lt
import pytest

from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.engine.session import (
    DuplicateTorrentError,
    EngineSession,
    _map_state,
)

# ---------------------------------------------------------------------------
# Helpers: build a torrent, create a seeder, create a leecher
# ---------------------------------------------------------------------------


def _build_torrent_file(path: Path) -> Path:
    """Create a single-file torrent (16 KiB) in *path* and return the path.

    Also writes ``path/data.torrent`` with the .torrent bytes so the seeder
    can read them back.
    """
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


def _poll_downloading(
    session: EngineSession,
    hash: str,
    timeout: float = 10.0,
) -> DownloadStatus:
    """Poll until the torrent is actively downloading (or stalled)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = session.status(hash)
        if st is not None and st.state in (
            DownloadState.DOWNLOADING,
            DownloadState.STALLED,
        ):
            return st
        time.sleep(0.1)
    st = session.status(hash)
    if st is None:
        raise AssertionError("Torrent disappeared during poll")
    raise AssertionError(f"Torrent not downloading: state={st.state}")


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


def _poll_seeding(session: EngineSession, timeout: float = 20.0) -> DownloadStatus:
    """Poll until at least one torrent in *session* is seeding/completed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for st in session.list():
            if st.state == DownloadState.COMPLETED:
                return st
        time.sleep(0.1)
    raise AssertionError("Seeder did not become seeding")


def _poll_path_exists(path: Path, timeout: float = 10.0) -> None:
    """Poll until *path* exists."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.1)
    raise AssertionError(f"Path did not appear: {path}")


def _poll_path_gone(path: Path, timeout: float = 10.0) -> None:
    """Poll until *path* no longer exists."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not path.exists():
            return
        time.sleep(0.1)
    raise AssertionError(f"Path did not disappear: {path}")


def _poll_resume_mtime_changed(
    path: Path,
    old_mtime_ns: int,
    timeout: float = 5.0,
) -> int:
    """Poll until *path*'s mtime differs from *old_mtime_ns*."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        new = path.stat().st_mtime_ns
        if new != old_mtime_ns:
            return new
        time.sleep(0.1)
    raise AssertionError(f"Resume mtime did not change: {old_mtime_ns}")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def torrent_path(tmp_path: Path) -> Path:
    """Build a single-file torrent and return the content directory."""
    return _build_torrent_file(tmp_path / "torrent_content")


@pytest.fixture()
def seeder_session(torrent_path: Path, tmp_path: Path) -> EngineSession:
    """An EngineSession that seeds the torrent.

    The torrent stores the file as ``data.bin`` (rooted at the content dir),
    so the seeder save_path must equal the content directory.
    We use ``download_dir = torrent_path.parent`` and ``category = torrent_path.name``
    so ``save_path = parent / name = path``.
    """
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


@pytest.fixture()
def engine_session(tmp_path: Path) -> EngineSession:
    """A standalone EngineSession for testing."""
    ses = _make_session(tmp_path)
    ses.start()
    yield ses
    ses.shutdown()


# ---------------------------------------------------------------------------
# 1. Download: add, peer, complete, disk check
# ---------------------------------------------------------------------------


class TestDownload:
    def test_add_returns_v1_hash(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        assert len(h) == 40
        assert all(c in "0123456789abcdef" for c in h)

    def test_find_by_tag(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        st = engine_session.find_by_tag("at-1")
        assert st is not None
        assert st.category == "movies"
        assert "movies" in st.save_path

    def test_download_completes(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        st = _poll_completed(engine_session, h)
        assert st.state == DownloadState.COMPLETED
        assert st.progress == 1.0

    def test_file_on_disk(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        st = _poll_completed(engine_session, h)
        content_path = st.content_path
        assert os.path.isfile(content_path)
        assert os.path.getsize(content_path) == 16 * 1024

    def test_list(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        _poll_completed(engine_session, h)
        items = engine_session.list()
        assert len(items) == 1
        assert items[0].hash == h


# ---------------------------------------------------------------------------
# 2. Validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_bad_tag(self, engine_session: EngineSession):
        with pytest.raises(ValueError, match="Invalid tag"):
            engine_session.add(torrent_bytes=b"fake", category="movies", tag="../x")

    def test_bad_category(self, engine_session: EngineSession):
        with pytest.raises(ValueError, match="Invalid category"):
            engine_session.add(torrent_bytes=b"fake", category="../x", tag="t1")

    def test_garbage_bytes(self, engine_session: EngineSession):
        with pytest.raises(ValueError, match="Invalid torrent"):
            engine_session.add(
                torrent_bytes=b"not-a-torrent", category="movies", tag="t1"
            )

    def test_both_sources(self, engine_session: EngineSession):
        with pytest.raises(ValueError):
            engine_session.add(
                torrent_bytes=b"fake",
                magnet="magnet:?",
                category="movies",
                tag="t1",
            )

    def test_no_sources(self, engine_session: EngineSession):
        with pytest.raises(ValueError):
            engine_session.add(category="movies", tag="t1")

    def test_duplicate_torrent(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        with pytest.raises(DuplicateTorrentError):
            engine_session.add(
                torrent_bytes=torrent_bytes, category="movies", tag="at-2"
            )


# ---------------------------------------------------------------------------
# 3. Restart (resume data persistence)
# ---------------------------------------------------------------------------


class TestRestart:
    def test_torrent_survives_restart(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
        tmp_path: Path,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        _poll_completed(engine_session, h)

        engine_session.shutdown()

        new_session = _make_session(tmp_path)
        new_session.start()
        try:
            st = _poll_completed(new_session, h)
            assert st.category == "movies"
            assert st.state == DownloadState.COMPLETED
        finally:
            new_session.shutdown()


# ---------------------------------------------------------------------------
# 4. Remove
# ---------------------------------------------------------------------------


class TestRemove:
    def test_remove_with_delete(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        st = _poll_completed(engine_session, h)
        content_path = st.content_path

        result = engine_session.remove(h, delete_files=True)
        assert result is True
        assert engine_session.status(h) is None

        _poll_path_gone(Path(content_path))
        meta_file = engine_session._state_dir / "meta" / f"{h}.json"
        resume_file = engine_session._state_dir / "resume" / f"{h}.resume"
        assert not meta_file.exists()
        assert not resume_file.exists()

    def test_remove_unknown(self, engine_session: EngineSession):
        result = engine_session.remove("0" * 40)
        assert result is False

    def test_remove_race_skips_in_flight_resume(self, tmp_path: Path):
        """A save-resume alert that arrives after remove() must not recreate the file."""
        ses = _make_session(tmp_path)
        ses.start()
        torrent_path = _build_torrent_file(tmp_path / "race_content")
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = ses.add(torrent_bytes=torrent_bytes, category="movies", tag="race")

        resume_file = ses._state_dir / "resume" / f"{h}.resume"
        _poll_path_exists(resume_file)
        assert ses.remove(h, delete_files=False) is True
        assert not resume_file.exists()

        class _FakeSaveAlert:
            def __init__(self, ih: str):
                self.params = lt.add_torrent_params()
                self.params.info_hashes = lt.info_hash_t(
                    lt.sha1_hash(bytes.fromhex(ih))
                )

        ses._handle_save_resume_data(_FakeSaveAlert(h))
        assert not resume_file.exists()

        ses.shutdown()

        ses2 = _make_session(tmp_path)
        ses2.start()
        try:
            assert ses2.status(h) is None
        finally:
            ses2.shutdown()


# ---------------------------------------------------------------------------
# 5. Pause
# ---------------------------------------------------------------------------


class TestPause:
    def test_pause_all(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        st = _poll_downloading(engine_session, h)
        assert st.state in (DownloadState.DOWNLOADING, DownloadState.STALLED)

        engine_session.pause_all()
        st = _poll_state(engine_session, h, DownloadState.PAUSED)
        assert st.state == DownloadState.PAUSED

        engine_session.resume_all()
        st = _poll_not_state(engine_session, h, DownloadState.PAUSED)
        assert st.state != DownloadState.PAUSED


# ---------------------------------------------------------------------------
# 6. Categories
# ---------------------------------------------------------------------------


class TestCategories:
    def test_ensure_category_creates(self, engine_session: EngineSession):
        p = engine_session.ensure_category("new-cat")
        assert p.exists()
        assert p == engine_session._download_dir / "new-cat"

    def test_ensure_category_rejects_path_traversal(self, engine_session: EngineSession):
        with pytest.raises(ValueError):
            engine_session.ensure_category("a/b")


# ---------------------------------------------------------------------------
# 7. Corrupt state
# ---------------------------------------------------------------------------


class TestCorruptState:
    def test_corrupt_resume_skipped(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ):
        """A corrupt resume file is skipped; a valid one still loads."""
        ses = _make_session(tmp_path)
        ses.start()
        torrent_path = _build_torrent_file(tmp_path / "valid_content")
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = ses.add(torrent_bytes=torrent_bytes, category="movies", tag="valid")
        ses.shutdown()

        resume_dir = tmp_path / "engine_state" / "resume"
        (resume_dir / "corrupt.resume").write_bytes(b"not-valid-data")

        with caplog.at_level("WARNING", logger="all_togetharr.engine"):
            ses2 = _make_session(tmp_path)
            ses2.start()
            try:
                st = ses2.find_by_tag("valid")
                assert st is not None
                assert st.category == "movies"
                assert st.hash == h
            finally:
                ses2.shutdown()

        assert any(
            "skipping corrupt resume" in record.message.lower()
            for record in caplog.records
        )


# ---------------------------------------------------------------------------
# 8. Shutdown idempotent
# ---------------------------------------------------------------------------


class TestShutdown:
    def test_shutdown_twice(self, engine_session: EngineSession):
        engine_session.shutdown()
        engine_session.shutdown()  # should not raise


# ---------------------------------------------------------------------------
# 9. Pure state mapping
# ---------------------------------------------------------------------------


class TestMapState:
    def test_error(self):
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=1,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.ERROR

    def test_paused_not_finished(self):
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=lt.torrent_flags.paused,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.PAUSED

    def test_paused_auto_managed_queued(self):
        """Paused + auto_managed (but not finished) → QUEUED.

        libtorrent sets auto_managed on newly-added torrents it is queueing.
        """
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=lt.torrent_flags.paused | lt.torrent_flags.auto_managed,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.QUEUED

    def test_paused_auto_managed_completed(self):
        """Paused + auto_managed + finished → COMPLETED (finished wins)."""
        state = _map_state(
            state=lt.torrent_status.seeding,
            flags=lt.torrent_flags.paused | lt.torrent_flags.auto_managed,
            is_seeding=True,
            is_finished=True,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.COMPLETED

    def test_paused_not_auto_managed(self):
        """Paused without auto_managed → PAUSED (unchanged)."""
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=lt.torrent_flags.paused,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.PAUSED

    def test_seeding(self):
        state = _map_state(
            state=lt.torrent_status.seeding,
            flags=0,
            is_seeding=True,
            is_finished=False,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.COMPLETED

    def test_finished(self):
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=0,
            is_seeding=False,
            is_finished=True,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.COMPLETED

    def test_checking_files(self):
        state = _map_state(
            state=lt.torrent_status.checking_files,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.QUEUED

    def test_checking_resume_data(self):
        state = _map_state(
            state=lt.torrent_status.checking_resume_data,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.QUEUED

    def test_downloading_metadata(self):
        state = _map_state(
            state=lt.torrent_status.downloading_metadata,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.QUEUED

    def test_stalled(self):
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.STALLED

    def test_downloading(self):
        state = _map_state(
            state=lt.torrent_status.downloading,
            flags=0,
            is_seeding=False,
            is_finished=False,
            errc_value=None,
            download_rate=1000,
            num_peers=2,
        )
        assert state == DownloadState.DOWNLOADING

    def test_paused_finished_not_paused(self):
        """paused flag + finished → COMPLETED (finished wins over paused)."""
        state = _map_state(
            state=lt.torrent_status.seeding,
            flags=lt.torrent_flags.paused,
            is_seeding=True,
            is_finished=True,
            errc_value=None,
            download_rate=0,
            num_peers=0,
        )
        assert state == DownloadState.COMPLETED


# ---------------------------------------------------------------------------
# 10. Magnet add
# ---------------------------------------------------------------------------


class TestMagnet:
    def test_add_magnet_returns_hash(
        self,
        engine_session: EngineSession,
    ):
        torrent_path = _build_torrent_file(
            engine_session._download_dir / "magnet_test"
        )
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        ti = lt.torrent_info(lt.bdecode(torrent_bytes))
        magnet = lt.make_magnet_uri(ti)
        h = engine_session.add(
            magnet=magnet, category="magnet-cat", tag="mag-1"
        )
        assert len(h) == 40

    def test_bad_magnet(self, engine_session: EngineSession):
        with pytest.raises(ValueError, match="Invalid torrent"):
            engine_session.add(
                magnet="magnet:totally-bogus-uri", category="movies", tag="t1"
            )


# ---------------------------------------------------------------------------
# 11. Status fields
# ---------------------------------------------------------------------------


class TestStatusFields:
    def test_status_has_all_fields(
        self,
        engine_session: EngineSession,
        torrent_path: Path,
        seeder_session: EngineSession,
    ):
        torrent_bytes = (torrent_path / "data.torrent").read_bytes()
        h = engine_session.add(
            torrent_bytes=torrent_bytes, category="movies", tag="at-1"
        )
        _poll_seeding(seeder_session)
        seeder_port = seeder_session._session.listen_port()
        engine_session.add_peer(h, "127.0.0.1", seeder_port)
        st = _poll_completed(engine_session, h)

        assert st.hash == h
        assert st.name
        assert st.state == DownloadState.COMPLETED
        assert st.raw_state
        assert st.progress == 1.0
        assert st.size_bytes == 16 * 1024
        assert st.downloaded_bytes == 16 * 1024
        assert st.save_path
        assert st.content_path
        assert "movies" in st.save_path
        assert st.category == "movies"


# ---------------------------------------------------------------------------
# 12. Periodic resume save
# ---------------------------------------------------------------------------


class TestPeriodicSave:
    def test_periodic_resume_save(self, tmp_path: Path):
        """resume_interval=1 causes the resume file to be rewritten."""
        ses = EngineSession(
            state_dir=tmp_path / "engine_state",
            download_dir=tmp_path / "downloads",
            listen_interfaces="127.0.0.1:0",
            resume_interval=1.0,
            extra_settings={
                "enable_dht": False,
                "enable_lsd": False,
                "allow_multiple_connections_per_ip": True,
            },
        )
        ses.start()
        try:
            torrent_path = _build_torrent_file(tmp_path / "periodic_content")
            torrent_bytes = (torrent_path / "data.torrent").read_bytes()
            h = ses.add(
                torrent_bytes=torrent_bytes, category="movies", tag="p-1"
            )
            resume_file = ses._state_dir / "resume" / f"{h}.resume"
            _poll_path_exists(resume_file)
            old_mtime = resume_file.stat().st_mtime_ns
            _poll_resume_mtime_changed(resume_file, old_mtime)
        finally:
            ses.shutdown()
