"""Tests for migration 0047_downloads_seeding_snapshot: the seven seeding
snapshot columns on downloads.

Covers: upgrade adds the columns with the right types/nullability, an existing
row survives the upgrade with NULL snapshot values and paused=false, the
downgrade drops all seven columns and keeps the row, re-upgrade works, and the
model matches the migration.
"""

import importlib

import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from all_togetharr.platform.migrations import alembic_config


def _url(tmp_path):
    return f"sqlite:///{tmp_path / 't.db'}"


def _config(tmp_path, monkeypatch):
    url = _url(tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _engine(tmp_path):
    return create_engine(_url(tmp_path))


_INSERT_TITLE = """
INSERT INTO titles (type, tmdb_id, name, status, monitored, tags, watched_by,
                   minimum_availability, added_at)
VALUES ('movie', 1396, 'Seeding Snapshot', 'available', 1, '[]', '[]',
        'released', '2026-01-01 00:00:00')
"""

_INSERT_ROW = """
INSERT INTO downloads (title_id, client_kind, client_tag, release_name,
                      indexer_id, indexer_name, size_bytes, state, progress,
                      grabbed_at, updated_at)
VALUES (1, 'embedded', 'at-mig5', 'Test.Release', 1, 'test-indexer', 1000000,
        'completed', 1.0, '2026-01-01 00:00:00', '2026-01-01 00:00:00')
"""


def _seed_rows(conn):
    """Insert the parent title and the download row the rebuild tests need.

    The migration connection runs with ``PRAGMA foreign_keys=ON``, so the
    batch-mode table rebuild enforces the ``downloads.title_id -> titles.id``
    foreign key; the parent title must exist before the copy runs.
    """
    conn.execute(text(_INSERT_TITLE))
    conn.execute(text(_INSERT_ROW))


_NEW_COLUMNS = (
    "ratio",
    "seeding_seconds",
    "inactive_seconds",
    "uploaded_bytes",
    "upload_bps",
    "num_peers",
    "paused",
)


def test_upgrade_adds_the_seven_columns(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "0047_downloads_seeding_snapshot")
    columns = {c["name"]: c for c in inspect(_engine(tmp_path)).get_columns("downloads")}
    for name in _NEW_COLUMNS:
        assert name in columns, f"missing column {name}"
    assert columns["ratio"]["nullable"] is True
    assert isinstance(columns["ratio"]["type"], sa.Float)
    assert columns["seeding_seconds"]["nullable"] is True
    assert isinstance(columns["seeding_seconds"]["type"], sa.Integer)
    assert columns["inactive_seconds"]["nullable"] is True
    assert isinstance(columns["inactive_seconds"]["type"], sa.Integer)
    assert columns["uploaded_bytes"]["nullable"] is True
    assert isinstance(columns["uploaded_bytes"]["type"], sa.BigInteger)
    assert columns["upload_bps"]["nullable"] is True
    assert isinstance(columns["upload_bps"]["type"], sa.BigInteger)
    assert columns["num_peers"]["nullable"] is True
    assert isinstance(columns["num_peers"]["type"], sa.Integer)
    assert columns["paused"]["nullable"] is False
    assert isinstance(columns["paused"]["type"], sa.Boolean)


def test_existing_row_survives_upgrade_with_defaults(tmp_path, monkeypatch):
    """A row that exists at 0046 keeps its data and reads paused=false."""
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0046_user_jellyfin_token")
    with engine.begin() as conn:
        _seed_rows(conn)
    command.upgrade(cfg, "0047_downloads_seeding_snapshot")
    with engine.begin() as conn:
        row = conn.execute(
            text(
                "SELECT ratio, seeding_seconds, inactive_seconds, uploaded_bytes, "
                "upload_bps, num_peers, paused, release_name "
                "FROM downloads WHERE client_tag='at-mig5'"
            )
        ).one()
    assert row == (None, None, None, None, None, None, 0, "Test.Release")


def test_downgrade_drops_the_seven_columns_and_keeps_rows(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0047_downloads_seeding_snapshot")
    with engine.begin() as conn:
        _seed_rows(conn)
    command.downgrade(cfg, "0046_user_jellyfin_token")
    names = [c["name"] for c in inspect(engine).get_columns("downloads")]
    for col in _NEW_COLUMNS:
        assert col not in names
    with engine.begin() as conn:
        tag = conn.execute(
            text("SELECT client_tag FROM downloads WHERE title_id=1")
        ).scalar()
    assert tag == "at-mig5"


def test_reupgrade_after_downgrade_works(tmp_path, monkeypatch):
    cfg = _config(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0047_downloads_seeding_snapshot")
    with engine.begin() as conn:
        _seed_rows(conn)
    command.downgrade(cfg, "0046_user_jellyfin_token")
    command.upgrade(cfg, "0047_downloads_seeding_snapshot")
    columns = {c["name"] for c in inspect(engine).get_columns("downloads")}
    assert set(_NEW_COLUMNS) <= columns
    with engine.begin() as conn:
        paused = conn.execute(
            text("SELECT paused FROM downloads WHERE client_tag='at-mig5'")
        ).scalar()
    assert paused == 0


def test_revision_chain():
    module = importlib.import_module(
        "all_togetharr.migrations.versions.0047_downloads_seeding_snapshot"
    )
    assert module.revision == "0047_downloads_seeding_snapshot"
    assert module.down_revision == "0046_user_jellyfin_token"


def test_model_matches_migration(tmp_path, monkeypatch):
    import all_togetharr.models  # noqa: F401  (registers every model)
    from all_togetharr.downloads.models import Download

    cfg = _config(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    with _engine(tmp_path).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Download.__table__.metadata)
    changed = [d for d in diff if any(c in repr(d) for c in _NEW_COLUMNS)]
    assert changed == []

    table = Download.__table__
    expected = {
        "ratio": (sa.Float, True),
        "seeding_seconds": (sa.Integer, True),
        "inactive_seconds": (sa.Integer, True),
        "uploaded_bytes": (sa.BigInteger, True),
        "upload_bps": (sa.BigInteger, True),
        "num_peers": (sa.Integer, True),
        "paused": (sa.Boolean, False),
    }
    for name, (type_, nullable) in expected.items():
        col = table.c[name]
        assert isinstance(col.type, type_), f"{name} has the wrong type"
        assert col.nullable is nullable, f"{name} nullability is wrong"
