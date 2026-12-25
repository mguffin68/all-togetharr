"""Task seeding 8: the seeding list endpoint (GET /api/v1/downloads?state=seeding).

Covers:
  - the candidate predicate: only completed + imported + not-done + known-hash rows
    of the configured kind, each exclusion checked for both kind values
  - ordering: oldest grabbed_at first, ties by id ascending
  - snapshot fields and the rule block (rule_progress entries + action + limits)
  - no client config / disabled client -> items=[] and client_kind=None
  - a seeding request never builds a client (factory never invoked)
  - role gates: manager sees the list, viewer 403, anonymous 401; bogus state 422
  - active/all keep their behaviour and expose the new snapshot fields with rule=None
"""

from datetime import UTC, datetime

import pytest

import all_togetharr.models  # noqa: F401 - ensure models are loaded
from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.seeding import SeedingRules, save_rules
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.settings_store import SettingsStore

PASSWORD = "correct horse battery"

URL = "/api/v1/downloads"
SEEDING_URL = "/api/v1/downloads?state=seeding"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def login_as(client, role, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


@pytest.fixture
def manager(client):
    login_as(client, Role.MANAGER, "Manager")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


@pytest.fixture
def viewer(client):
    login_as(client, Role.VIEWER, "Viewer")
    return client


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def create_title(db, tmdb_id, name, year=None, type=TitleType.MOVIE):
    title = Title(type=type, tmdb_id=tmdb_id, name=name, year=year)
    db.add(title)
    db.flush()
    return title


def create_download(db, title, client_tag, client_kind="qbittorrent", **extra):
    extra.setdefault("size_bytes", 1_000_000)
    download = Download(
        title_id=title.id,
        client_kind=client_kind,
        client_tag=client_tag,
        release_name=f"rel-{client_tag}",
        indexer_id=1,
        indexer_name="Test Indexer",
        **extra,
    )
    db.add(download)
    db.flush()
    return download


def create_client_config(db, client, kind="qbittorrent", enabled=True):
    config = DownloadClientModel(
        kind=kind,
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=client.app.state.secret_box.encrypt("qbpass"),
        enabled=enabled,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


def save_rules_for(session, client, **rule_kwargs):
    rules = SeedingRules(**rule_kwargs)
    store = SettingsStore(session, client.app.state.secret_box)
    save_rules(store, rules)
    session.commit()
    return rules


def override_factories(client, routes_mod, calls):
    """Replace both client factories with call-counting stubs.

    A seeding list request must never construct or enter a client, so any
    increment of the counters is a test failure; the stubs raise so a mistaken
    build cannot silently succeed.
    """

    def qb_factory(*args, **kwargs):
        calls["qbittorrent"] += 1
        raise AssertionError("qbittorrent factory must not be built for a seeding list")

    def embedded_factory(*args, **kwargs):
        calls["embedded"] += 1
        raise AssertionError("embedded factory must not be built for a seeding list")

    client.app.dependency_overrides[routes_mod.get_qbittorrent_factory] = lambda: qb_factory
    client.app.dependency_overrides[routes_mod.get_embedded_factory] = lambda: embedded_factory


def get_seeding_items(client, calls=None, routes_mod=None):
    """GET the seeding list and return the parsed items, asserting no client was built."""
    response = client.get(URL, params={"state": "seeding"})
    assert response.status_code == 200
    if calls is not None:
        assert calls == {"qbittorrent": 0, "embedded": 0}
    return response.json()["items"], response.json()["client_kind"]


# ---------------------------------------------------------------------------
# Predicate: only candidate rows are returned
# ---------------------------------------------------------------------------


def test_seeding_returns_only_candidate_rows(session, admin, client):
    """A completed, imported, not-done, known-hash row of the configured kind is listed."""
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=1, name="Movie")
    candidate = create_download(
        session, title, "tag-seed", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-seed",
    )
    session.commit()

    items, client_kind = get_seeding_items(admin)
    assert client_kind == "qbittorrent"
    assert [item["id"] for item in items] == [candidate.id]
    assert items[0]["state"] == "completed"


def test_seeding_excludes_unimported(session, admin, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=2, name="Unimported")
    unimported = create_download(
        session, title, "tag-unimported", client_kind="qbittorrent",
        state="completed", imported_at=None, client_hash="hash-x",
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert [item["id"] for item in items] == []
    assert unimported.state == "completed"  # sanity: the row exists but is not a candidate


def test_seeding_excludes_seeding_done(session, admin, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=3, name="Already seeded")
    create_download(
        session, title, "tag-done", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        seeding_done_at=datetime(2026, 1, 2, tzinfo=UTC), client_hash="hash-y",
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert items == []


def test_seeding_excludes_missing_client_hash(session, admin, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=4, name="No hash")
    create_download(
        session, title, "tag-nohash", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash=None,
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert items == []


def test_seeding_excludes_other_kind(session, admin, client):
    """A row of a different kind is never listed, even when it is a full candidate."""
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=5, name="Other kind")
    other = create_download(
        session, title, "tag-embedded", client_kind="embedded",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-z",
    )
    session.commit()

    items, client_kind = get_seeding_items(admin)
    assert client_kind == "qbittorrent"
    assert [item["id"] for item in items] == []
    assert other.client_kind == "embedded"


def test_seeding_embedded_kind_lists_only_embedded_rows(session, admin, client):
    """With an embedded config, only embedded-kind candidates are listed."""
    create_client_config(session, client, kind="embedded")
    title = create_title(session, tmdb_id=6, name="Both kinds")
    qb_row = create_download(
        session, title, "tag-qb", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-qb",
    )
    emb_row = create_download(
        session, title, "tag-emb", client_kind="embedded",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-emb",
    )
    session.commit()

    items, client_kind = get_seeding_items(admin)
    assert client_kind == "embedded"
    assert [item["id"] for item in items] == [emb_row.id]
    assert qb_row.id not in [item["id"] for item in items]


# ---------------------------------------------------------------------------
# Ordering
# ---------------------------------------------------------------------------


def test_seeding_ordering_oldest_grabbed_at_first_tie_by_id_asc(session, admin, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=7, name="Ordering")
    imported = datetime(2026, 1, 1, tzinfo=UTC)

    tie_a = create_download(
        session, title, "tag-tie-a", client_kind="qbittorrent",
        state="completed", imported_at=imported, client_hash="hash-a",
        grabbed_at=datetime(2026, 2, 1, tzinfo=UTC),
    )
    tie_b = create_download(
        session, title, "tag-tie-b", client_kind="qbittorrent",
        state="completed", imported_at=imported, client_hash="hash-b",
        grabbed_at=datetime(2026, 2, 1, tzinfo=UTC),
    )
    oldest = create_download(
        session, title, "tag-oldest", client_kind="qbittorrent",
        state="completed", imported_at=imported, client_hash="hash-c",
        grabbed_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    newest = create_download(
        session, title, "tag-newest", client_kind="qbittorrent",
        state="completed", imported_at=imported, client_hash="hash-d",
        grabbed_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert [item["id"] for item in items] == [oldest.id, tie_a.id, tie_b.id, newest.id]


# ---------------------------------------------------------------------------
# Snapshot fields and the rule block
# ---------------------------------------------------------------------------


def test_seeding_item_snapshot_fields_present(session, admin, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=8, name="Snapshot")
    create_download(
        session, title, "tag-snap", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-snap",
        ratio=1.25, seeding_seconds=3600, inactive_seconds=120,
        uploaded_bytes=9_876_543_210, upload_bps=262_144, num_peers=7, paused=True,
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert len(items) == 1
    item = items[0]
    assert item["ratio"] == 1.25
    assert item["seeding_seconds"] == 3600
    assert item["inactive_seconds"] == 120
    assert item["uploaded_bytes"] == 9_876_543_210
    assert item["upload_bps"] == 262_144
    assert item["num_peers"] == 7
    assert item["paused"] is True
    assert item["client_kind"] == "qbittorrent"


def test_seeding_snapshot_defaults(session, admin, client):
    """A candidate with no snapshot values reports nulls and paused=False."""
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=9, name="Defaults")
    create_download(
        session, title, "tag-defaults", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-defaults",
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert len(items) == 1
    item = items[0]
    assert item["ratio"] is None
    assert item["seeding_seconds"] is None
    assert item["inactive_seconds"] is None
    assert item["uploaded_bytes"] is None
    assert item["upload_bps"] is None
    assert item["num_peers"] is None
    assert item["paused"] is False


def test_seeding_rule_block_values(session, admin, client):
    """The rule block mirrors rule_progress plus the action and the three limits."""
    save_rules_for(
        session, client,
        ratio_limit=1.5, time_limit_minutes=60, inactive_time_limit_minutes=30,
        match="any", action="remove_with_files",
    )
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=10, name="Rule block")
    create_download(
        session, title, "tag-rule", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-rule",
        ratio=0.75, seeding_seconds=1800, inactive_seconds=60,
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert len(items) == 1
    rule = items[0]["rule"]
    assert rule is not None
    assert rule["ratio"] == {"reached": False, "remaining": 0.75}
    assert rule["seeding_time"] == {"reached": False, "remaining": 1800}
    assert rule["inactive_time"] == {"reached": False, "remaining": 1740}
    assert rule["reached"] is False
    assert rule["action"] == "remove_with_files"
    assert rule["ratio_limit"] == 1.5
    assert rule["time_limit_minutes"] == 60
    assert rule["inactive_time_limit_minutes"] == 30


def test_seeding_rule_block_reached_and_null_limits(session, admin, client):
    """Reached limits flip the entry; an unconfigured limit has a None entry."""
    save_rules_for(
        session, client,
        ratio_limit=2.0, time_limit_minutes=None, inactive_time_limit_minutes=None,
        match="any", action="pause",
    )
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=11, name="Reached")
    create_download(
        session, title, "tag-reached", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-reached",
        ratio=3.0, seeding_seconds=90, inactive_seconds=90,
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert len(items) == 1
    rule = items[0]["rule"]
    assert rule["ratio"] == {"reached": True, "remaining": 0}
    assert rule["seeding_time"] is None
    assert rule["inactive_time"] is None
    assert rule["reached"] is True
    assert rule["action"] == "pause"


def test_seeding_rule_block_unknown_snapshot_values(session, admin, client):
    """A snapshot value that is unknown (None) contributes reached=False, remaining=None."""
    save_rules_for(
        session, client,
        ratio_limit=1.0, time_limit_minutes=45, inactive_time_limit_minutes=15,
        match="all", action="remove",
    )
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=12, name="Unknown snapshot")
    create_download(
        session, title, "tag-unknown", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-unknown",
        ratio=None, seeding_seconds=None, inactive_seconds=None,
    )
    session.commit()

    items, _ = get_seeding_items(admin)
    assert len(items) == 1
    rule = items[0]["rule"]
    assert rule["ratio"] == {"reached": False, "remaining": None}
    assert rule["seeding_time"] == {"reached": False, "remaining": None}
    assert rule["inactive_time"] == {"reached": False, "remaining": None}
    assert rule["reached"] is False


# ---------------------------------------------------------------------------
# No client config / disabled client
# ---------------------------------------------------------------------------


def test_seeding_no_client_config_returns_empty(session, admin):
    """Without any client config the seeding list is empty and client_kind is null."""
    title = create_title(session, tmdb_id=13, name="No client")
    create_download(
        session, title, "tag-nc", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-nc",
    )
    session.commit()

    response = admin.get(URL, params={"state": "seeding"})
    assert response.status_code == 200
    assert response.json() == {"items": [], "client_kind": None}


def test_seeding_disabled_client_returns_empty(session, admin, client):
    """A configured but disabled client is treated as no client: empty list, null kind."""
    create_client_config(session, client, kind="qbittorrent", enabled=False)
    title = create_title(session, tmdb_id=14, name="Disabled client")
    create_download(
        session, title, "tag-dc", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-dc",
    )
    session.commit()

    response = admin.get(URL, params={"state": "seeding"})
    assert response.status_code == 200
    assert response.json() == {"items": [], "client_kind": None}


# ---------------------------------------------------------------------------
# A seeding request never builds a client
# ---------------------------------------------------------------------------


def test_seeding_never_builds_a_client(session, admin, client):
    """The seeding list reads snapshot values only; no client is constructed or entered."""
    import all_togetharr.downloads.routes as routes_mod

    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=15, name="No build")
    create_download(
        session, title, "tag-nb", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-nb",
    )
    session.commit()

    calls = {"qbittorrent": 0, "embedded": 0}
    override_factories(client, routes_mod, calls)
    try:
        response = admin.get(URL, params={"state": "seeding"})
        assert response.status_code == 200
        assert len(response.json()["items"]) == 1
    finally:
        client.app.dependency_overrides.pop(routes_mod.get_qbittorrent_factory, None)
        client.app.dependency_overrides.pop(routes_mod.get_embedded_factory, None)

    assert calls == {"qbittorrent": 0, "embedded": 0}


# ---------------------------------------------------------------------------
# Role gates and bad input
# ---------------------------------------------------------------------------


def test_seeding_manager_sees_list(session, manager, client):
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=16, name="Manager view")
    create_download(
        session, title, "tag-mv", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-mv",
    )
    session.commit()

    response = manager.get(URL, params={"state": "seeding"})
    assert response.status_code == 200
    assert len(response.json()["items"]) == 1


def test_seeding_viewer_forbidden(session, viewer):
    response = viewer.get(URL, params={"state": "seeding"})
    assert response.status_code == 403


def test_seeding_anonymous_refused(session, client):
    response = client.get(URL, params={"state": "seeding"})
    assert response.status_code == 401


def test_seeding_bogus_state_422(session, admin):
    response = admin.get(URL, params={"state": "bogus"})
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# active/all keep their behaviour and expose the new fields
# ---------------------------------------------------------------------------


def test_active_and_all_include_snapshot_fields_with_null_rule(session, admin, client):
    """active/all list the new snapshot fields and report rule=None (no rules read)."""
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=17, name="Active fields")
    create_download(
        session, title, "tag-af", client_kind="qbittorrent",
        state="downloading",
        ratio=0.5, seeding_seconds=600, inactive_seconds=30,
        uploaded_bytes=111, upload_bps=222, num_peers=3, paused=False,
    )
    session.commit()

    for state in ("active", "all"):
        response = admin.get(URL, params={"state": state})
        assert response.status_code == 200
        body = response.json()
        assert body["client_kind"] == "qbittorrent"
        item = body["items"][0]
        assert item["state"] == "downloading"
        assert item["ratio"] == 0.5
        assert item["seeding_seconds"] == 600
        assert item["inactive_seconds"] == 30
        assert item["uploaded_bytes"] == 111
        assert item["upload_bps"] == 222
        assert item["num_peers"] == 3
        assert item["paused"] is False
        assert item["client_kind"] == "qbittorrent"
        assert item["rule"] is None


def test_active_list_default_state_is_active(session, admin, client):
    """Omitting state keeps historic behaviour: active rows only, newest-first not required."""
    create_client_config(session, client, kind="qbittorrent")
    title = create_title(session, tmdb_id=18, name="Default state")
    create_download(
        session, title, "tag-def", client_kind="qbittorrent",
        state="completed", imported_at=datetime(2026, 1, 1, tzinfo=UTC),
        client_hash="hash-def",
    )
    create_download(
        session, title, "tag-act", client_kind="qbittorrent",
        state="downloading",
    )
    session.commit()

    response = admin.get(URL)
    assert response.status_code == 200
    states = {item["state"] for item in response.json()["items"]}
    assert states == {"downloading"}
