"""Task E8: Seeding rules service — backend.

Covers:
  - SeedingRules model validation
  - Settings store: defaults, save/load round-trip, None deletes, corrupt values
  - rule_reached: ratio only, time only, both, None ratio, both None
  - apply_seeding_rules with a fake client: pause, remove, retryable client errors,
    second poll no-op, skip unimported/other client_kind, missing torrent
  - Monitor integration: no active + over limit pauses, idle polls build no client,
    a seeding client error never rolls back the active-download updates
  - Routes: GET defaults, PUT round-trip, validation errors, auth
  - Migration 0040 upgrade/downgrade/upgrade
"""

import json
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import all_togetharr.models  # noqa: F401
from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.downloads.seeding import (
    SeedingRules,
    apply_seeding_rules,
    load_rules,
    rule_reached,
    save_rules,
)
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox
from all_togetharr.platform.settings_store import Setting, SettingsStore

API_KEY = "indexer-key-abcde-12345"
PASSWORD = "adminpass"
LOGIN = "/api/v1/auth/login"
SEEDING_RULES = "/api/v1/seeding-rules"

# ---------------------------------------------------------------------------
# Fixtures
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
        api_key_encrypted=secret_box.encrypt(API_KEY),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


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
    """Insert a Download row and return it."""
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
    """A completed, imported download with seeding_done_at NULL."""
    return make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id,
        client_hash="test_hash_abc",
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def status_for(ratio=None, seeding_seconds=None, state=DownloadState.COMPLETED):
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
    )


class FakeClient:
    """Fake DownloadClient that records calls and can fail per tag/hash."""

    def __init__(self, tag_map=None, *, raise_on_get_tags=(), raise_on_action_hashes=(),
                 raise_on_remove_hashes=()):
        self.tag_map = dict(tag_map or {})
        self.raise_on_get_tags = set(raise_on_get_tags)
        self.raise_on_action_hashes = set(raise_on_action_hashes)
        self.raise_on_remove_hashes = set(raise_on_remove_hashes)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def get_by_tag(self, tag):
        self.calls.append(("get_by_tag", tag))
        if tag in self.raise_on_get_tags:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        return self.tag_map.get(tag)

    def add(self, request):
        self.calls.append(("add",))

    def remove(self, hash, *, delete_files=False):
        self.calls.append(("remove", hash, delete_files))
        if hash in self.raise_on_remove_hashes:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    def action(self, hash, action):
        self.calls.append(("action", hash, action))
        if hash in self.raise_on_action_hashes:
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    def version(self):
        return "4.6.0"

    def ensure_category(self, name):
        self.calls.append(("ensure_category", name))

    def detail(self, hash):
        raise NotImplementedError

    def set_file_priority(self, hash, index, priority):
        self.calls.append(("set_file_priority", hash, index, priority))


def save_test_rules(store, db_session, *, ratio=None, time=None, action="pause"):
    save_rules(store, SeedingRules(ratio_limit=ratio, time_limit_minutes=time, action=action))
    db_session.commit()


# ---------------------------------------------------------------------------
# Model validation
# ---------------------------------------------------------------------------


def test_seeding_rules_defaults():
    rules = SeedingRules()
    assert rules.ratio_limit is None
    assert rules.time_limit_minutes is None
    assert rules.action == "pause"


def test_seeding_rules_custom():
    rules = SeedingRules(ratio_limit=2.5, time_limit_minutes=1440, action="remove")
    assert rules.ratio_limit == 2.5
    assert rules.time_limit_minutes == 1440
    assert rules.action == "remove"


def test_seeding_rules_accepts_int_ratio():
    assert SeedingRules(ratio_limit=2).ratio_limit == 2.0


@pytest.mark.parametrize("value", [True, False, "2.0", "2", 0, 101, -1, [], {}])
def test_seeding_rules_rejects_bad_ratio(value):
    """Booleans, strings and out-of-range numbers raise ValidationError."""
    with pytest.raises(PydanticValidationError):
        SeedingRules(ratio_limit=value)


@pytest.mark.parametrize("value", [True, 1.5, "60", 0, 525601])
def test_seeding_rules_rejects_bad_time(value):
    with pytest.raises(PydanticValidationError):
        SeedingRules(time_limit_minutes=value)


def test_seeding_rules_rejects_bad_action():
    with pytest.raises(PydanticValidationError):
        SeedingRules(action="delete")


def test_seeding_rules_rejects_extra_field():
    with pytest.raises(PydanticValidationError):
        SeedingRules(ratio_limit=2.0, time_limit_minutes=100, action="pause", extra="bad")


# ---------------------------------------------------------------------------
# load_rules / save_rules
# ---------------------------------------------------------------------------


def test_load_rules_defaults(store):
    rules = load_rules(store)
    assert rules.ratio_limit is None
    assert rules.time_limit_minutes is None
    assert rules.action == "pause"


def test_save_load_roundtrip(store, db_session):
    save_test_rules(store, db_session, ratio=2.5, time=1440, action="remove")

    loaded = load_rules(store)
    assert loaded.ratio_limit == 2.5
    assert loaded.time_limit_minutes == 1440
    assert loaded.action == "remove"


def test_none_deletes_setting(store, db_session):
    save_test_rules(store, db_session, ratio=2.0, time=100, action="pause")
    save_test_rules(store, db_session, ratio=None, time=100, action="pause")

    assert store.get("seeding.ratio_limit") is None
    loaded = load_rules(store)
    assert loaded.ratio_limit is None
    assert loaded.time_limit_minutes == 100


def test_corrupt_json_loads_as_defaults_with_warning(store, db_session, caplog):
    """Unparseable stored values fall back to None and log a warning."""
    db_session.add(Setting(key="seeding.ratio_limit", value="{not json"))
    db_session.add(Setting(key="seeding.time_limit_minutes", value="{not json"))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.ratio_limit is None
    assert rules.time_limit_minutes is None
    warned = [r.getMessage() for r in caplog.records]
    assert any("seeding.ratio_limit" in m for m in warned)
    assert any("seeding.time_limit_minutes" in m for m in warned)


@pytest.mark.parametrize("stored", ["abc", [1], {"a": 1}])
def test_corrupt_non_number_ratio_loads_as_none_with_warning(store, db_session, caplog, stored):
    db_session.add(Setting(key="seeding.ratio_limit", value=json.dumps(stored)))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.ratio_limit is None
    assert any("seeding.ratio_limit" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("stored", ["0", "500", "-1"])
def test_corrupt_out_of_range_ratio_loads_as_none_with_warning(store, db_session, caplog, stored):
    db_session.add(Setting(key="seeding.ratio_limit", value=json.dumps(stored)))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.ratio_limit is None
    assert any("out of range" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("stored", [0, 525601, 1.5, "60"])
def test_corrupt_time_loads_as_none_with_warning(store, db_session, caplog, stored):
    db_session.add(Setting(key="seeding.time_limit_minutes", value=json.dumps(stored)))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.time_limit_minutes is None
    assert any("seeding.time_limit_minutes" in r.getMessage() for r in caplog.records)


def test_corrupt_action_loads_as_pause_with_warning(store, db_session, caplog):
    db_session.add(Setting(key="seeding.action", value=json.dumps("delete")))
    db_session.commit()

    with caplog.at_level("WARNING", logger="all_togetharr.downloads.seeding"):
        rules = load_rules(store)

    assert rules.action == "pause"
    assert any("seeding.action" in r.getMessage() for r in caplog.records)


# ---------------------------------------------------------------------------
# rule_reached
# ---------------------------------------------------------------------------


def test_rule_reached_ratio_only():
    rules = SeedingRules(ratio_limit=2.0)
    assert rule_reached(rules, status_for(ratio=2.5)) is True
    assert rule_reached(rules, status_for(ratio=2.0)) is True
    assert rule_reached(rules, status_for(ratio=1.5)) is False


def test_rule_reached_time_only():
    rules = SeedingRules(time_limit_minutes=60)
    assert rule_reached(rules, status_for(seeding_seconds=3600)) is True
    assert rule_reached(rules, status_for(seeding_seconds=3599)) is False


def test_rule_reached_both_either_triggers():
    rules = SeedingRules(ratio_limit=2.0, time_limit_minutes=60)
    assert rule_reached(rules, status_for(ratio=2.5, seeding_seconds=100)) is True
    assert rule_reached(rules, status_for(ratio=1.0, seeding_seconds=3601)) is True
    assert rule_reached(rules, status_for(ratio=1.0, seeding_seconds=100)) is False


def test_rule_reached_status_ratio_none():
    rules = SeedingRules(ratio_limit=2.0)
    assert rule_reached(rules, status_for(ratio=None, seeding_seconds=99999)) is False


def test_rule_reached_both_limits_none():
    rules = SeedingRules()
    assert rule_reached(rules, status_for(ratio=2.5, seeding_seconds=3601)) is False


# ---------------------------------------------------------------------------
# apply_seeding_rules
# ---------------------------------------------------------------------------


def test_apply_pauses(db_session, imported_download, store, title_movie):
    save_test_rules(store, db_session, ratio=2.0)
    client = FakeClient({
        imported_download.client_tag: status_for(ratio=2.5, seeding_seconds=7200),
    })

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("action", imported_download.client_hash, "pause") in client.calls
    row = db_session.get(Download, imported_download.id)
    assert row.seeding_done_at is not None

    event = db_session.query(HistoryEvent).filter_by(
        title_id=title_movie.id, type=HistoryEventType.SEEDING_DONE,
    ).one()
    assert event.payload == {
        "download_id": imported_download.id,
        "action": "pause",
        "match": "any",
        "ratio": 2.5,
        "seeding_minutes": 120.0,
        "inactive_minutes": None,
    }


def test_apply_removes(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0, action="remove_with_files")
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("remove", imported_download.client_hash, True) in client.calls
    assert ("action", imported_download.client_hash, "pause") not in client.calls
    assert db_session.get(Download, imported_download.id).seeding_done_at is not None


def test_apply_removes_without_files(db_session, imported_download, store):
    """action="remove" removes the torrent but keeps its files."""
    save_test_rules(store, db_session, ratio=2.0, action="remove")
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert ("remove", imported_download.client_hash, False) in client.calls
    assert ("action", imported_download.client_hash, "pause") not in client.calls
    assert db_session.get(Download, imported_download.id).seeding_done_at is not None


def test_apply_second_call_is_noop(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0)
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    now = datetime.now(UTC)
    apply_seeding_rules(db_session, client, config_kind="qbittorrent", now=now)
    db_session.commit()

    client.calls.clear()
    apply_seeding_rules(db_session, client, config_kind="qbittorrent", now=now)
    db_session.commit()

    assert client.calls == []


def test_apply_skips_unimported(db_session, title_movie, indexer, store):
    save_test_rules(store, db_session, ratio=2.0)
    d = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id, imported=False,
    )
    client = FakeClient({d.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert client.calls == []
    assert db_session.get(Download, d.id).seeding_done_at is None


def test_apply_skips_other_client_kind(db_session, title_movie, indexer, store):
    save_test_rules(store, db_session, ratio=2.0)
    d = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id, client_kind="embedded",
    )
    client = FakeClient({d.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert client.calls == []
    assert db_session.get(Download, d.id).seeding_done_at is None


def test_apply_missing_torrent_marks_done_without_history(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0)
    client = FakeClient({})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert db_session.get(Download, imported_download.id).seeding_done_at is not None
    assert db_session.query(HistoryEvent).filter_by(
        title_id=imported_download.title_id, type=HistoryEventType.SEEDING_DONE,
    ).count() == 0


def test_apply_not_reached_leaves_row_pending(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=2.0)
    client = FakeClient({imported_download.client_tag: status_for(ratio=1.0)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert ("action", imported_download.client_hash, "pause") not in client.calls
    assert db_session.get(Download, imported_download.id).seeding_done_at is None


def test_apply_both_limits_none_never_calls_client(db_session, imported_download, store):
    save_test_rules(store, db_session, ratio=None, time=None)
    client = FakeClient({imported_download.client_tag: status_for(ratio=2.5)})

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )

    assert client.calls == []


def test_apply_client_error_on_get_leaves_row_retryable(db_session, title_movie, indexer, store):
    save_test_rules(store, db_session, ratio=2.0)
    first = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)
    second = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    client = FakeClient(
        {second.client_tag: status_for(ratio=2.5)},
        raise_on_get_tags={first.client_tag},
    )

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert db_session.get(Download, first.id).seeding_done_at is None
    assert db_session.get(Download, second.id).seeding_done_at is not None


def test_apply_pause_error_leaves_row_retryable(db_session, title_movie, indexer, store):
    """A failing pause on one row does not stop the next row."""
    save_test_rules(store, db_session, ratio=2.0)
    first = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)
    second = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    client = FakeClient(
        {
            first.client_tag: status_for(ratio=2.5),
            second.client_tag: status_for(ratio=2.5),
        },
        raise_on_action_hashes={first.client_hash},
    )

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert db_session.get(Download, first.id).seeding_done_at is None
    assert db_session.get(Download, second.id).seeding_done_at is not None
    assert ("action", second.client_hash, "pause") in client.calls
    assert db_session.query(HistoryEvent).filter_by(
        type=HistoryEventType.SEEDING_DONE,
    ).count() == 1


def test_apply_remove_error_leaves_row_retryable(db_session, title_movie, indexer, store):
    save_test_rules(store, db_session, ratio=2.0, action="remove_with_files")
    first = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)
    second = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    client = FakeClient(
        {
            first.client_tag: status_for(ratio=2.5),
            second.client_tag: status_for(ratio=2.5),
        },
        raise_on_remove_hashes={first.client_hash},
    )

    apply_seeding_rules(
        db_session, client, config_kind="qbittorrent", now=datetime.now(UTC),
    )
    db_session.commit()

    assert db_session.get(Download, first.id).seeding_done_at is None
    assert db_session.get(Download, second.id).seeding_done_at is not None
    assert ("remove", second.client_hash, True) in client.calls


# ---------------------------------------------------------------------------
# Monitor integration
# ---------------------------------------------------------------------------


def test_monitor_no_active_over_ratio_pauses(db_session, title_movie, indexer, client_config,
                                             secret_box, store):
    """No active downloads + one imported download over the limit → paused."""
    save_test_rules(store, db_session, ratio=2.0)
    d = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    seen = []

    def factory(base_url, username, password):
        client = FakeClient({d.client_tag: status_for(ratio=2.5)})
        seen.append(client)
        return client

    monitor_downloads(
        db_session, secret_box=secret_box, client_factory=factory, now=datetime.now(UTC),
    )
    db_session.commit()

    assert len(seen) == 1
    assert ("action", d.client_hash, "pause") in seen[0].calls
    assert db_session.get(Download, d.id).seeding_done_at is not None


def test_monitor_rules_set_but_no_candidates_builds_no_client(db_session, title_movie, indexer,
                                                              client_config, secret_box, store):
    """Rules set, no active downloads, no candidates → the client is never built."""
    save_test_rules(store, db_session, ratio=2.0)
    built = []

    def factory(base_url, username, password):
        built.append(True)
        return FakeClient()

    monitor_downloads(
        db_session, secret_box=secret_box, client_factory=factory, now=datetime.now(UTC),
    )

    assert built == []


def test_monitor_no_rules_still_snapshots_candidate(db_session, title_movie, indexer,
                                                     client_config, secret_box):
    """No rules configured → the candidate is still polled and its snapshot
    persisted, the client is built, but no rule action is taken."""
    d = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    client = FakeClient({d.client_tag: status_for(ratio=2.5, seeding_seconds=3600)})

    monitor_downloads(
        db_session, secret_box=secret_box, client_factory=lambda *a: client,
        now=datetime.now(UTC),
    )
    db_session.commit()
    db_session.refresh(d)

    # The client was built and the candidate was polled.
    assert ("get_by_tag", d.client_tag) in client.calls
    # The snapshot was persisted.
    assert d.ratio == 2.5
    assert d.seeding_seconds == 3600
    # No rule action is taken (no limits configured).
    assert not any(call[0] == "action" for call in client.calls)
    # seeding_done_at stays NULL and the row remains a seeding candidate.
    assert d.seeding_done_at is None


def test_monitor_seeding_client_error_does_not_roll_back_active_updates(
    db_session, title_movie, indexer, client_config, secret_box, store
):
    """A seeding client error must not discard the active-download updates."""
    save_test_rules(store, db_session, ratio=2.0)
    active = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id,
        state="queued", imported=False, client_hash="active_hash",
    )
    candidate = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id, client_hash="cand_hash",
    )

    client = FakeClient(
        {
            active.client_tag: status_for(state=DownloadState.DOWNLOADING),
            candidate.client_tag: status_for(ratio=2.5),
        },
        raise_on_action_hashes={"cand_hash"},
    )

    monitor_downloads(
        db_session, secret_box=secret_box, client_factory=lambda *a: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    active_row = db_session.get(Download, active.id)
    assert active_row.progress == 0.5
    assert active_row.state == "downloading"
    assert db_session.get(Download, candidate.id).seeding_done_at is None


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


def login_as(client, name="admin", role=Role.ADMIN, password=PASSWORD):
    with client.app.state.session_factory() as session:
        create_user(session, name, role, password=password)
        session.commit()
    response = client.post(LOGIN, json={"name": name, "password": password})
    assert response.status_code == 200, response.text
    return response


def test_routes_get_defaults(client):
    login_as(client)
    r = client.get(SEEDING_RULES)
    assert r.status_code == 200
    assert r.json() == {
        "ratio_limit": None,
        "time_limit_minutes": None,
        "inactive_time_limit_minutes": None,
        "match": "any",
        "action": "pause",
    }


def test_routes_put_roundtrip(client):
    login_as(client)
    r = client.put(
        SEEDING_RULES,
        json={
            "ratio_limit": 2.5,
            "time_limit_minutes": 1440,
            "inactive_time_limit_minutes": 60,
            "match": "all",
            "action": "remove_with_files",
        },
    )
    assert r.status_code == 200
    assert r.json() == {
        "ratio_limit": 2.5,
        "time_limit_minutes": 1440,
        "inactive_time_limit_minutes": 60,
        "match": "all",
        "action": "remove_with_files",
    }

    r2 = client.get(SEEDING_RULES)
    assert r2.status_code == 200
    assert r2.json()["ratio_limit"] == 2.5
    assert r2.json()["time_limit_minutes"] == 1440
    assert r2.json()["inactive_time_limit_minutes"] == 60
    assert r2.json()["match"] == "all"
    assert r2.json()["action"] == "remove_with_files"


def _body(**overrides):
    """A valid PUT body with the given fields overridden."""
    base = {
        "ratio_limit": 2.0,
        "time_limit_minutes": 100,
        "inactive_time_limit_minutes": None,
        "match": "any",
        "action": "pause",
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize(
    "body",
    [
        _body(ratio_limit=0),
        _body(ratio_limit=101),
        _body(ratio_limit=True),
        _body(ratio_limit="2"),
        _body(ratio_limit=None, time_limit_minutes=0),
        _body(ratio_limit=None, time_limit_minutes=525601),
        _body(ratio_limit=None, time_limit_minutes=1.5),
        _body(ratio_limit=None, inactive_time_limit_minutes=0),
        _body(ratio_limit=None, inactive_time_limit_minutes=525601),
        _body(ratio_limit=None, inactive_time_limit_minutes=1.5),
        _body(ratio_limit=None, action="delete"),
        _body(ratio_limit=None, match="all", extra=1),
        _body(ratio_limit=None, match="maybe"),
    ],
)
def test_routes_put_invalid_body_is_422(client, body):
    login_as(client)
    r = client.put(SEEDING_RULES, json=body)
    assert r.status_code == 422
    assert r.json()["detail"][0]["loc"][0] == "body"


@pytest.mark.parametrize(
    "body",
    [
        {k: v for k, v in _body().items() if k != "action"},
        {k: v for k, v in _body().items() if k != "ratio_limit"},
        {k: v for k, v in _body().items() if k != "inactive_time_limit_minutes"},
        {k: v for k, v in _body().items() if k != "match"},
        {},
    ],
)
def test_routes_put_missing_key_is_422(client, body):
    login_as(client)
    r = client.put(SEEDING_RULES, json=body)
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert any(item["loc"][:1] == ["body"] for item in detail)


def test_routes_manager_forbidden(client):
    login_as(client, name="manager", role=Role.MANAGER, password="managerpass")
    assert client.get(SEEDING_RULES).status_code == 403
    assert client.put(
        SEEDING_RULES, json={"ratio_limit": 2.0, "time_limit_minutes": 100, "action": "pause"},
    ).status_code == 403


def test_routes_no_auth_is_401(client):
    assert client.get(SEEDING_RULES).status_code == 401


# ---------------------------------------------------------------------------
# Migration 0040
# ---------------------------------------------------------------------------


def test_migration_0040_upgrade_downgrade_upgrade(client, settings, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    columns = {item["name"] for item in inspect(engine).get_columns("downloads")}
    assert "seeding_done_at" in columns

    command.downgrade(config, "0039_download_client_embedded")
    columns = {item["name"] for item in inspect(engine).get_columns("downloads")}
    assert "seeding_done_at" not in columns

    command.upgrade(config, "head")
    columns = {item["name"] for item in inspect(engine).get_columns("downloads")}
    assert "seeding_done_at" in columns
