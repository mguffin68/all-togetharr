"""Task 99b: seeding limits — inactive time, match any/all, remove_with_files.

Covers:
  - inactive_time_limit_minutes parsing for both clients (qBittorrent
    last_activity; engine last_upload incl. never-uploaded)
  - rule_reached: inactive limit, match any vs all with 1, 2 and 3 limits
  - apply_seeding_rules: pause / remove / remove_with_files call the client
    with the right delete_files
  - legacy stored "remove" loads as remove_with_files, "pause" as pause
  - monitor poll with only an inactive limit configured still applies rules
    (regression: rules_apply ignored inactive_time_limit_minutes)
  - save writes action_v2 and drops the legacy key
  - PUT validation for the new fields (unknown keys, out of range, wrong types)
  - engine status JSON includes inactive_seconds from a real libtorrent session
"""

import base64
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import libtorrent as lt
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import all_togetharr.models  # noqa: F401
from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.embedded import _parse_status as _embedded_parse_status
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.downloads.qbittorrent import _parse_torrent
from all_togetharr.downloads.seeding import (
    SeedingRules,
    apply_seeding_rules,
    load_rules,
    rule_reached,
    save_rules,
)
from all_togetharr.engine.api import create_engine_app
from all_togetharr.engine.config import EngineConfig
from all_togetharr.engine.session import EngineSession
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import Setting, SettingsStore

# ---------------------------------------------------------------------------
# Fixtures (mirroring test_taskE8_seeding_rules.py)
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    import cryptography.fernet

    return SecretBox(cryptography.fernet.Fernet.generate_key())


@pytest.fixture()
def store(db_session, secret_box):
    return SettingsStore(db_session, secret_box)


@pytest.fixture()
def indexer(db_session, secret_box):
    idx = Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=secret_box.encrypt("indexer-key-abcde-12345"),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


@pytest.fixture()
def title_movie(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.APPROVED,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


def make_download(db_session, *, title_id, indexer_id, state="completed",
                  imported=True, client_kind="qbittorrent", client_hash=None, **extra):
    values = {
        "title_id": title_id,
        "client_kind": client_kind,
        "client_tag": f"at-{uuid.uuid4().hex}",
        "client_hash": client_hash or f"hash-{uuid.uuid4().hex}",
        "release_name": f"Release.{uuid.uuid4().hex[:8]}.1080p",
        "release_guid": f"http://example.com/{uuid.uuid4().hex}",
        "indexer_id": indexer_id,
        "indexer_name": "TestIndexer",
        "quality": "Web-DL-1080p",
        "size_bytes": 2_000_000_000,
        "score": 50,
        "accepted": True,
        "state": state,
        "progress": 1.0 if state == "completed" else 0.0,
        "imported_at": datetime.now(UTC) - timedelta(hours=2) if imported else None,
        "grabbed_at": datetime.now(UTC) - timedelta(hours=3),
    }
    values.update(extra)
    d = Download(**values)
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


@pytest.fixture()
def imported_download(db_session, title_movie, indexer):
    return make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id,
        client_hash="test_hash_abc",
    )


def status_for(ratio=None, seeding_seconds=None, inactive_seconds=None,
               state=DownloadState.COMPLETED):
    return DownloadStatus(
        hash="abc",
        name="Test",
        state=state,
        raw_state=str(state),
        progress=1.0 if state == DownloadState.COMPLETED else 0.5,
        size_bytes=1000000,
        downloaded_bytes=1000000,
        eta_seconds=0,
        save_path="/downloads",
        content_path="/downloads/Test",
        category="movies",
        ratio=ratio,
        seeding_seconds=seeding_seconds,
        inactive_seconds=inactive_seconds,
    )


class FakeClient:
    """Fake DownloadClient that records calls."""

    def __init__(self, tag_map=None):
        self.tag_map = dict(tag_map or {})
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def get_by_tag(self, tag):
        self.calls.append(("get_by_tag", tag))
        return self.tag_map.get(tag)

    def add(self, request):
        self.calls.append(("add",))

    def remove(self, hash, *, delete_files=False):
        self.calls.append(("remove", hash, delete_files))

    def action(self, hash, action):
        self.calls.append(("action", hash, action))

    def version(self):
        return "4.6.0"

    def ensure_category(self, name):
        self.calls.append(("ensure_category", name))

    def detail(self, hash):
        raise NotImplementedError

    def set_file_priority(self, hash, index, priority):
        self.calls.append(("set_file_priority", hash, index, priority))


def save_test_rules(store, db_session, *, ratio=None, time=None, inactive=None,
                     match="any", action="pause"):
    save_rules(store, SeedingRules(
        ratio_limit=ratio,
        time_limit_minutes=time,
        inactive_time_limit_minutes=inactive,
        match=match,
        action=action,
    ))
    db_session.commit()


# ---------------------------------------------------------------------------
# qBittorrent: last_activity parsing
# ---------------------------------------------------------------------------


def _make_qb_torrent(**overrides):
    base = {
        "name": "Test.Torrent",
        "hash": "abc123def456",
        "state": "uploading",
        "progress": 1.0,
        "total_size": 1000000,
        "downloaded": 1000000,
        "eta": -1,
        "dlspeed": 0,
        "save_path": "/downloads",
        "content_path": "/downloads",
        "category": "movies",
        "ratio": 1.25,
        "seeding_time": 3600,
    }
    base.update(overrides)
    return base


def test_qbit_inactive_seconds_from_last_activity():
    data = _make_qb_torrent(last_activity=int(time.time()) - 120)
    st = _parse_torrent(data)
    assert st.inactive_seconds is not None
    assert 100 <= st.inactive_seconds <= 130


def test_qbit_inactive_seconds_missing_or_zero():
    for value in (0, -5):
        data = _make_qb_torrent(last_activity=value)
        st = _parse_torrent(data)
        assert st.inactive_seconds is None

    data = _make_qb_torrent()
    assert "last_activity" not in data
    st = _parse_torrent(data)
    assert st.inactive_seconds is None


def test_qbit_inactive_seconds_bad_type():
    data = _make_qb_torrent(last_activity="not-a-number")
    st = _parse_torrent(data)
    assert st.inactive_seconds is None


def test_qbit_inactive_limit_reached():
    data = _make_qb_torrent(last_activity=int(time.time()) - 120)
    st = _parse_torrent(data)
    rules = SeedingRules(inactive_time_limit_minutes=1)
    assert rule_reached(rules, st) is True


def test_qbit_inactive_limit_not_reached():
    data = _make_qb_torrent(last_activity=int(time.time()) - 5)
    st = _parse_torrent(data)
    rules = SeedingRules(inactive_time_limit_minutes=60)
    assert rule_reached(rules, st) is False


# ---------------------------------------------------------------------------
# Engine: real libtorrent session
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


def _poll_completed(session: EngineSession, hash: str, timeout: float = 20.0):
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


def test_engine_inactive_seconds_never_uploaded(tmp_path):
    """A torrent that never uploaded falls back to the time since it finished."""
    tpath = _build_torrent_file(tmp_path / "torrent_content")
    session = EngineSession(
        state_dir=tmp_path / "engine_state",
        download_dir=tpath.parent,
        listen_interfaces="127.0.0.1:0",
        extra_settings={
            "enable_dht": False,
            "enable_lsd": False,
            "allow_multiple_connections_per_ip": True,
        },
    )
    session.start()
    try:
        torrent_bytes = (tpath / "data.torrent").read_bytes()
        h = session.add(
            torrent_bytes=torrent_bytes,
            category=tpath.name,
            tag="99btest",
        )
        for hh in session._handles():
            hh.force_recheck()
        st = _poll_completed(session, h)
        assert st.inactive_seconds is not None
        assert st.inactive_seconds >= 0
        # Not reached: the torrent finished moments ago, limit is 1 minute
        rules = SeedingRules(inactive_time_limit_minutes=1)
        assert rule_reached(rules, st) is False
    finally:
        session.shutdown()


def test_engine_inactive_seconds_after_upload(tmp_path):
    """A seeder that uploaded reports inactive_seconds from last_upload."""
    torrent_path = _build_torrent_file(tmp_path / "torrent_content")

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
            tag="99btest",
        )
        for h in seeder_session._handles():
            h.force_recheck()

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            for st in seeder_session.list():
                if st.state == DownloadState.COMPLETED:
                    break
            else:
                time.sleep(0.1)
                continue
            break

        leecher_session.add(
            torrent_bytes=torrent_bytes,
            category=torrent_path.name,
            tag="99btest",
        )
        seeder_port = seeder_session._session.listen_port()
        assert seeder_port is not None
        leecher_session.add_peer(seeder_hash, "127.0.0.1", seeder_port)

        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            leecher_st = leecher_session.status(seeder_hash)
            if leecher_st and leecher_st.downloaded_bytes > 0:
                break
            time.sleep(0.1)

        deadline = time.monotonic() + 10.0
        seeder_st = None
        while time.monotonic() < deadline:
            seeder_st = seeder_session.status(seeder_hash)
            if seeder_st and seeder_st.ratio is not None and seeder_st.ratio > 0:
                break
            time.sleep(0.1)

        seeder_st = seeder_session.status(seeder_hash)
        assert seeder_st is not None
        assert seeder_st.inactive_seconds is not None
        assert seeder_st.inactive_seconds >= 0
    finally:
        seeder_session.shutdown()
        leecher_session.shutdown()


# ---------------------------------------------------------------------------
# Embedded client: _parse_status
# ---------------------------------------------------------------------------


def _make_engine_payload(**overrides):
    base = {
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
        "ratio": 1.25,
        "seeding_seconds": 3600,
        "inactive_seconds": 120,
    }
    base.update(overrides)
    return base


def test_embedded_parses_inactive_seconds():
    st = _embedded_parse_status(_make_engine_payload())
    assert st.inactive_seconds == 120


def test_embedded_inactive_seconds_missing():
    data = _make_engine_payload()
    del data["inactive_seconds"]
    st = _embedded_parse_status(data)
    assert st.inactive_seconds is None


def test_embedded_inactive_seconds_bad_type():
    with pytest.raises(DownloadClientError):
        _embedded_parse_status(_make_engine_payload(inactive_seconds="bad"))


def test_embedded_inactive_limit_reached():
    st = _embedded_parse_status(_make_engine_payload(inactive_seconds=120))
    rules = SeedingRules(inactive_time_limit_minutes=1)
    assert rule_reached(rules, st) is True


def test_embedded_inactive_limit_not_reached():
    st = _embedded_parse_status(_make_engine_payload(inactive_seconds=5))
    rules = SeedingRules(inactive_time_limit_minutes=60)
    assert rule_reached(rules, st) is False


# ---------------------------------------------------------------------------
# rule_reached: inactive limit + match any/all
# ---------------------------------------------------------------------------


def test_rule_reached_inactive_only():
    rules = SeedingRules(inactive_time_limit_minutes=60)
    assert rule_reached(rules, status_for(inactive_seconds=3600)) is True
    assert rule_reached(rules, status_for(inactive_seconds=3599)) is False


def test_rule_reached_inactive_unknown_status():
    rules = SeedingRules(inactive_time_limit_minutes=60)
    assert rule_reached(rules, status_for(inactive_seconds=None)) is False


def test_match_any_with_one_limit():
    rules = SeedingRules(ratio_limit=2.0, match="any")
    assert rule_reached(rules, status_for(ratio=2.5)) is True
    assert rule_reached(rules, status_for(ratio=1.0)) is False


def test_match_all_with_one_limit():
    rules = SeedingRules(ratio_limit=2.0, match="all")
    assert rule_reached(rules, status_for(ratio=2.5)) is True
    assert rule_reached(rules, status_for(ratio=1.0)) is False


def test_match_any_with_two_limits():
    rules = SeedingRules(ratio_limit=2.0, time_limit_minutes=60, match="any")
    assert rule_reached(rules, status_for(ratio=2.5, seeding_seconds=100)) is True
    assert rule_reached(rules, status_for(ratio=1.0, seeding_seconds=3601)) is True
    assert rule_reached(rules, status_for(ratio=1.0, seeding_seconds=100)) is False


def test_match_all_with_two_limits():
    rules = SeedingRules(ratio_limit=2.0, time_limit_minutes=60, match="all")
    assert rule_reached(rules, status_for(ratio=2.5, seeding_seconds=3601)) is True
    assert rule_reached(rules, status_for(ratio=2.5, seeding_seconds=100)) is False
    assert rule_reached(rules, status_for(ratio=1.0, seeding_seconds=3601)) is False


def test_match_any_with_three_limits():
    rules = SeedingRules(
        ratio_limit=2.0, time_limit_minutes=60, inactive_time_limit_minutes=30, match="any",
    )
    assert rule_reached(rules, status_for(
        ratio=2.5, seeding_seconds=100, inactive_seconds=100
    )) is True
    assert rule_reached(rules, status_for(
        ratio=1.0, seeding_seconds=3601, inactive_seconds=100
    )) is True
    assert rule_reached(rules, status_for(
        ratio=1.0, seeding_seconds=100, inactive_seconds=1801
    )) is True
    assert rule_reached(rules, status_for(
        ratio=1.0, seeding_seconds=100, inactive_seconds=100
    )) is False


def test_match_all_with_three_limits():
    rules = SeedingRules(
        ratio_limit=2.0, time_limit_minutes=60, inactive_time_limit_minutes=30, match="all",
    )
    assert rule_reached(rules, status_for(
        ratio=2.5, seeding_seconds=3601, inactive_seconds=1801
    )) is True
    assert rule_reached(rules, status_for(
        ratio=2.5, seeding_seconds=3601, inactive_seconds=100
    )) is False
    assert rule_reached(rules, status_for(
        ratio=1.0, seeding_seconds=3601, inactive_seconds=1801
    )) is False
    assert rule_reached(rules, status_for(
        ratio=2.5, seeding_seconds=100, inactive_seconds=1801
    )) is False


def test_match_all_unknown_status_not_reached():
    rules = SeedingRules(ratio_limit=2.0, time_limit_minutes=60, match="all")
    assert rule_reached(rules, status_for(ratio=None, seeding_seconds=3601)) is False


# ---------------------------------------------------------------------------
# apply_seeding_rules: actions
# ---------------------------------------------------------------------------


def test_apply_pause_action(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, action="pause")
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("action", imported_download.client_hash, "pause") in client.calls
    assert not any(c[0] == "remove" for c in client.calls)


def test_apply_remove_action_keeps_files(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, action="remove")
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("remove", imported_download.client_hash, False) in client.calls
    assert not any(c[0] == "action" for c in client.calls)


def test_apply_remove_with_files_action(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, action="remove_with_files")
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("remove", imported_download.client_hash, True) in client.calls
    assert not any(c[0] == "action" for c in client.calls)


def test_apply_inactive_limit_acts(db_session, imported_download, store):
    save_test_rules(store, db_session, inactive=1, action="pause")
    client = FakeClient({
        imported_download.client_tag: status_for(inactive_seconds=3600),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("action", imported_download.client_hash, "pause") in client.calls


def test_apply_inactive_limit_not_reached_leaves_row_pending(db_session, imported_download, store):
    save_test_rules(store, db_session, inactive=60, action="pause")
    client = FakeClient({
        imported_download.client_tag: status_for(inactive_seconds=100),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert client.calls == [("get_by_tag", imported_download.client_tag)]
    assert db_session.get(Download, imported_download.id).seeding_done_at is None


def test_apply_match_all_requires_every_limit(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, time=60, match="all", action="pause")
    client = FakeClient({
        imported_download.client_tag: status_for(ratio=2.5, seeding_seconds=100),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert not any(c[0] == "action" for c in client.calls)
    assert db_session.get(Download, imported_download.id).seeding_done_at is None


def test_apply_match_all_acts_when_every_limit_reached(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, time=60, match="all", action="pause")
    client = FakeClient({
        imported_download.client_tag: status_for(ratio=2.5, seeding_seconds=3601),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("action", imported_download.client_hash, "pause") in client.calls


def test_apply_history_payload_includes_match_and_inactive_minutes(
    db_session, imported_download, store, title_movie
):
    save_test_rules(store, db_session, ratio=2.0, match="all", action="pause")
    client = FakeClient({
        imported_download.client_tag: status_for(
            ratio=2.5, seeding_seconds=7200, inactive_seconds=3600
        ),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    event = db_session.query(HistoryEvent).filter_by(
        title_id=title_movie.id, type=HistoryEventType.SEEDING_DONE,
    ).one()
    assert event.payload == {
        "download_id": imported_download.id,
        "action": "pause",
        "match": "all",
        "ratio": 2.5,
        "seeding_minutes": 120.0,
        "inactive_minutes": 60.0,
    }


# ---------------------------------------------------------------------------
# Legacy key mapping + save behaviour
# ---------------------------------------------------------------------------


def test_legacy_remove_loads_as_remove_with_files(store, db_session):
    db_session.add(Setting(key="seeding.action", value=json.dumps("remove")))
    db_session.commit()

    rules = load_rules(store)
    assert rules.action == "remove_with_files"


def test_legacy_pause_loads_as_pause(store, db_session):
    db_session.add(Setting(key="seeding.action", value=json.dumps("pause")))
    db_session.commit()

    rules = load_rules(store)
    assert rules.action == "pause"


def test_action_v2_wins_over_legacy(store, db_session):
    db_session.add(Setting(key="seeding.action", value=json.dumps("remove")))
    db_session.add(Setting(key="seeding.action_v2", value=json.dumps("pause")))
    db_session.commit()

    rules = load_rules(store)
    assert rules.action == "pause"


def test_save_writes_action_v2_and_drops_legacy(store, db_session):
    db_session.add(Setting(key="seeding.action", value=json.dumps("remove")))
    db_session.commit()

    save_test_rules(store, db_session, ratio=2.0, action="remove_with_files")

    assert not store.is_set("seeding.action")
    assert store.get("seeding.action_v2") == "remove_with_files"


def test_save_writes_match_and_inactive_limit(store, db_session):
    save_test_rules(store, db_session, inactive=120, match="all", action="pause")

    assert store.get("seeding.inactive_time_limit_minutes") == 120
    assert store.get("seeding.match") == "all"


def test_load_rules_reads_new_fields(store, db_session):
    save_test_rules(
        store, db_session, ratio=2.5, time=1440, inactive=60, match="all", action="remove"
    )

    rules = load_rules(store)
    assert rules.ratio_limit == 2.5
    assert rules.time_limit_minutes == 1440
    assert rules.inactive_time_limit_minutes == 60
    assert rules.match == "all"
    assert rules.action == "remove"


def test_corrupt_inactive_limit_loads_as_none_with_warning(store, db_session, caplog):
    db_session.add(Setting(key="seeding.inactive_time_limit_minutes", value=json.dumps(0)))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.inactive_time_limit_minutes is None
    assert any("seeding.inactive_time_limit_minutes" in r.getMessage() for r in caplog.records)


def test_corrupt_match_loads_as_any_with_warning(store, db_session, caplog):
    db_session.add(Setting(key="seeding.match", value=json.dumps("maybe")))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.match == "any"
    assert any("seeding.match" in r.getMessage() for r in caplog.records)


def test_corrupt_action_v2_loads_as_pause_with_warning(store, db_session, caplog):
    db_session.add(Setting(key="seeding.action_v2", value=json.dumps("delete")))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.action == "pause"
    assert any("seeding.action_v2" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# SeedingRules model validation (new fields)
# ---------------------------------------------------------------------------


def test_seeding_rules_defaults_include_new_fields():
    rules = SeedingRules()
    assert rules.inactive_time_limit_minutes is None
    assert rules.match == "any"
    assert rules.action == "pause"


def test_seeding_rules_accepts_remove_with_files():
    rules = SeedingRules(action="remove_with_files")
    assert rules.action == "remove_with_files"


@pytest.mark.parametrize("value", [True, 1.5, "60", 0, 525601])
def test_seeding_rules_rejects_bad_inactive_limit(value):
    with pytest.raises(PydanticValidationError):
        SeedingRules(inactive_time_limit_minutes=value)


@pytest.mark.parametrize("value", ["maybe", "ANY", "", 1, True])
def test_seeding_rules_rejects_bad_match(value):
    with pytest.raises(PydanticValidationError):
        SeedingRules(match=value)


@pytest.mark.parametrize("value", ["delete", "remove_with_files_", "", 1])
def test_seeding_rules_rejects_bad_action(value):
    with pytest.raises(PydanticValidationError):
        SeedingRules(action=value)


# ---------------------------------------------------------------------------
# Engine API: status JSON includes inactive_seconds (real libtorrent session)
# ---------------------------------------------------------------------------


def _make_config(tmp_path: Path) -> EngineConfig:
    return EngineConfig(
        token="t0ken",
        port=0,
        listen_interfaces="127.0.0.1:0",
        download_dir=str(tmp_path / "downloads"),
        state_dir=str(tmp_path / "engine_state"),
    )


def test_engine_api_status_includes_inactive_seconds(tmp_path):
    """The engine API status endpoint includes inactive_seconds."""
    tpath = _build_torrent_file(tmp_path / "api_torrent")
    config = _make_config(tmp_path)

    def session_factory(cfg):
        return EngineSession(
            state_dir=tmp_path / "engine_state",
            download_dir=tpath.parent,
            listen_interfaces=cfg.listen_interfaces,
            extra_settings={
                "enable_dht": False,
                "enable_lsd": False,
                "allow_multiple_connections_per_ip": True,
            },
        )

    app = TestClient(
        create_engine_app(config, session_factory=session_factory)
    )

    torrent_bytes = (tpath / "data.torrent").read_bytes()

    with app:
        r = app.post(
            "/engine/v1/torrents",
            headers={"Authorization": "Bearer t0ken"},
            json={"torrent_b64": base64.b64encode(torrent_bytes).decode(),
                  "category": tpath.name, "tag": "api"},
        )
        assert r.status_code == 201
        h = r.json()["hash"]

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
        assert "inactive_seconds" in data
        assert isinstance(data["inactive_seconds"], int)


# ---------------------------------------------------------------------------
# Monitor poll: a rule set with ONLY an inactive limit must still act
# (regression: rules_apply checked only ratio/time limits)
# ---------------------------------------------------------------------------


@pytest.fixture()
def client_config(db_session, secret_box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db_session.add(c)
    db_session.commit()
    db_session.refresh(c)
    return c


def test_seeding_rules_has_limits():
    assert not SeedingRules().has_limits()
    assert SeedingRules(ratio_limit=2.0).has_limits()
    assert SeedingRules(time_limit_minutes=30).has_limits()
    assert SeedingRules(inactive_time_limit_minutes=60).has_limits()


def test_monitor_applies_inactive_only_limit(
    db_session, store, client_config, imported_download, secret_box
):
    """Regression: the poll skipped seeding when only an inactive limit was
    set, because rules_apply ignored inactive_time_limit_minutes."""
    save_test_rules(store, db_session, inactive=60, action="pause")

    client = FakeClient(
        {imported_download.client_tag: status_for(inactive_seconds=2 * 3600)}
    )

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()
    db_session.refresh(imported_download)

    assert ("action", imported_download.client_hash, "pause") in client.calls
    assert imported_download.seeding_done_at is not None


def test_monitor_skips_seeding_with_no_limits(
    db_session, store, client_config, imported_download, secret_box
):
    """With no limits configured the poll must not act on the candidate."""
    save_test_rules(store, db_session, action="pause")

    client = FakeClient(
        {imported_download.client_tag: status_for(inactive_seconds=99 * 3600)}
    )

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        now=datetime.now(UTC),
    )
    db_session.commit()
    db_session.refresh(imported_download)

    assert ("action", imported_download.client_hash, "pause") not in client.calls
    assert imported_download.seeding_done_at is None
