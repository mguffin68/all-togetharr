"""Seeding sub-task 1: the DownloadStatus contract carries the seeding fields.

These tests pin the contract every client and the monitor share: the four new
seeding fields (``upload_bps``, ``uploaded_bytes``, ``num_peers``, ``paused``)
exist, default sensibly, and are appended after the existing fields so every
positional and keyword construction that predates them keeps working.
"""

import dataclasses

import pytest

from all_togetharr.downloads.client import DownloadState, DownloadStatus

# The 11 fields that have always been required, in order.
_REQUIRED = (
    "hash",
    "name",
    "state",
    "raw_state",
    "progress",
    "size_bytes",
    "downloaded_bytes",
    "eta_seconds",
    "save_path",
    "content_path",
    "category",
)

# The four optional fields that existed before this task.
_LEGACY_OPTIONAL = (
    "speed_bps",
    "ratio",
    "seeding_seconds",
    "inactive_seconds",
)

# The four fields this task adds.
_NEW_FIELDS = ("upload_bps", "uploaded_bytes", "num_peers", "paused")


def _make(**overrides):
    base = {
        "hash": "abc123",
        "name": "Test.Torrent",
        "state": DownloadState.COMPLETED,
        "raw_state": "uploading",
        "progress": 1.0,
        "size_bytes": 1000,
        "downloaded_bytes": 1000,
        "eta_seconds": None,
        "save_path": "/downloads",
        "content_path": "/downloads/Test.Torrent",
        "category": "movies",
    }
    base.update(overrides)
    return DownloadStatus(**base)


# ---------------------------------------------------------------------------
# The four new fields exist, in order, after the legacy optional fields
# ---------------------------------------------------------------------------


def test_new_fields_exist_in_declaration_order():
    names = [f.name for f in dataclasses.fields(DownloadStatus)]
    assert names == list(_REQUIRED) + list(_LEGACY_OPTIONAL) + list(_NEW_FIELDS)


def test_new_fields_have_defaults():
    fields = {f.name: f for f in dataclasses.fields(DownloadStatus)}
    for name in _NEW_FIELDS:
        assert name in fields, f"missing field {name!r}"
        # Every new field must have a default so existing constructions keep
        # working; a field without a default would break positional callers.
        assert fields[name].default is not dataclasses.MISSING, (
            f"field {name!r} has no default"
        )


def test_paused_default_is_false_not_true():
    # A mutant that defaulted ``paused`` to True would flip every row that has
    # never been paused into "Paused".
    status = _make()
    assert status.paused is False


def test_numeric_seeding_fields_default_to_none():
    status = _make()
    assert status.upload_bps is None
    assert status.uploaded_bytes is None
    assert status.num_peers is None


# ---------------------------------------------------------------------------
# Old-style positional construction still works (regression guard)
# ---------------------------------------------------------------------------


def test_old_eleven_positional_construction_still_works():
    """The 11 required fields by position, new fields default."""
    status = DownloadStatus(
        "abc123",  # hash
        "Test.Torrent",  # name
        DownloadState.COMPLETED,  # state
        "uploading",  # raw_state
        1.0,  # progress
        1000,  # size_bytes
        1000,  # downloaded_bytes
        None,  # eta_seconds
        "/downloads",  # save_path
        "/downloads/Test.Torrent",  # content_path
        "movies",  # category
    )
    assert status.hash == "abc123"
    assert status.state == DownloadState.COMPLETED
    # New fields fall back to their defaults.
    assert status.upload_bps is None
    assert status.uploaded_bytes is None
    assert status.num_peers is None
    assert status.paused is False


def test_old_fifteen_positional_construction_still_works():
    """The 11 required + 4 legacy optional fields by position; new fields default."""
    status = DownloadStatus(
        "abc123",  # hash
        "Test.Torrent",  # name
        DownloadState.COMPLETED,  # state
        "uploading",  # raw_state
        1.0,  # progress
        1000,  # size_bytes
        1000,  # downloaded_bytes
        None,  # eta_seconds
        "/downloads",  # save_path
        "/downloads/Test.Torrent",  # content_path
        "movies",  # category
        111,  # speed_bps
        2.5,  # ratio
        3600,  # seeding_seconds
        120,  # inactive_seconds
    )
    assert status.speed_bps == 111
    assert status.ratio == 2.5
    assert status.seeding_seconds == 3600
    assert status.inactive_seconds == 120
    # New fields still default even when all legacy positions are filled.
    assert status.upload_bps is None
    assert status.uploaded_bytes is None
    assert status.num_peers is None
    assert status.paused is False


# ---------------------------------------------------------------------------
# Keyword construction with the new fields set explicitly
# ---------------------------------------------------------------------------


def test_keyword_construction_with_new_fields():
    status = _make(upload_bps=222, uploaded_bytes=500000, num_peers=7, paused=True)
    assert status.upload_bps == 222
    assert status.uploaded_bytes == 500000
    assert status.num_peers == 7
    assert status.paused is True


def test_new_fields_do_not_leak_into_legacy_defaults():
    """Setting one new field must not change another (no shared mutable default)."""
    a = _make(upload_bps=1)
    b = _make()
    assert a.upload_bps == 1
    assert b.upload_bps is None
    assert a.uploaded_bytes is None
    assert b.uploaded_bytes is None


# ---------------------------------------------------------------------------
# Frozen behaviour is unchanged
# ---------------------------------------------------------------------------


def test_status_is_still_frozen():
    from dataclasses import FrozenInstanceError

    status = _make()
    with pytest.raises(FrozenInstanceError):
        status.paused = True  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        status.upload_bps = 1  # type: ignore[misc]


def test_keyword_only_rejects_unknown_field():
    with pytest.raises(TypeError):
        _make(not_a_real_field=1)
