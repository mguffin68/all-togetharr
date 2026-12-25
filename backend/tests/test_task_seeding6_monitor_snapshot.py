"""Task seeding 6: the monitor maintains the seeding snapshot.

Covers the monitor's seeding-candidate loop (``monitor.py``), which polls every
completed, imported, not-yet-done download whether or not any limit is
configured:

  - a no-limits poll persists all seven snapshot fields incl. ``paused=True``,
    leaves ``state == "completed"``, ``imported_at`` set and ``seeding_done_at``
    ``None``, and adds no ``import_download`` job and no ``HistoryEvent``
  - a ``None`` status stamps ``seeding_done_at`` and creates no ``HistoryEvent``
  - a ``DownloadClientError`` from ``get_by_tag`` for a candidate leaves the
    previously persisted snapshot columns untouched, not failing/blocklisting/
    resetting the row, and an active row in the same tick still gets updated
  - an ERROR status sets ``error_kind == "client_error"`` while ``state`` stays
    ``completed``, and a following good status clears it to ``None``

Fixtures and helpers are reused from ``test_taskE8_seeding_rules.py``.
"""

from datetime import UTC, datetime

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.downloads.client import DownloadState, DownloadStatus
from all_togetharr.downloads.models import BlocklistEntry, Download
from all_togetharr.downloads.monitor import monitor_downloads
from all_togetharr.platform.jobs.models import Job
from tests.test_taskE8_seeding_rules import (  # noqa: F401
    FakeClient,
    client_config,
    db_session,
    indexer,
    make_download,
    secret_box,
    title_movie,
)


def snapshot_status(
    *,
    ratio,
    seeding_seconds,
    inactive_seconds,
    upload_bps,
    uploaded_bytes,
    num_peers,
    paused,
    state=DownloadState.COMPLETED,
):
    """A DownloadStatus carrying all seven snapshot fields with the given values."""
    return DownloadStatus(
        hash="abc",
        name="Test",
        state=state,
        raw_state=str(state),
        progress=1.0 if state == DownloadState.COMPLETED else 0.5,
        size_bytes=1_000_000,
        downloaded_bytes=1_000_000,
        eta_seconds=0,
        save_path="/downloads",
        content_path="/downloads/Test",
        category="movies",
        ratio=ratio,
        seeding_seconds=seeding_seconds,
        inactive_seconds=inactive_seconds,
        upload_bps=upload_bps,
        uploaded_bytes=uploaded_bytes,
        num_peers=num_peers,
        paused=paused,
    )


def test_no_limits_poll_persists_all_snapshot_fields(
    db_session, title_movie, indexer, client_config, secret_box,  # noqa: F811
):
    """A no-limits poll persists all seven snapshot fields and enqueues nothing."""
    d = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    client = FakeClient(
        {
            d.client_tag: snapshot_status(
                ratio=2.5,
                seeding_seconds=7200,
                inactive_seconds=300,
                upload_bps=250_000,
                uploaded_bytes=1_500_000_000,
                num_peers=7,
                paused=True,
            )
        }
    )

    monitor_downloads(
        db_session,
        secret_box=secret_box,
        client_factory=lambda *a: client,
        now=datetime.now(UTC),
    )
    db_session.commit()

    row = db_session.get(Download, d.id)
    # All seven snapshot fields were persisted from the status.
    assert row.ratio == 2.5
    assert row.seeding_seconds == 7200
    assert row.inactive_seconds == 300
    assert row.upload_bps == 250_000
    assert row.uploaded_bytes == 1_500_000_000
    assert row.num_peers == 7
    assert row.paused is True
    # The row is untouched as a download: state stays completed, it stays imported,
    # and it remains a seeding candidate.
    assert row.state == "completed"
    assert row.imported_at is not None
    assert row.seeding_done_at is None
    # No import job and no history event were added by the candidate poll.
    assert db_session.query(Job).filter_by(name="import_download").count() == 0
    assert db_session.query(HistoryEvent).count() == 0


def test_none_status_stamps_seeding_done_and_creates_no_history(
    db_session, title_movie, indexer, client_config, secret_box,  # noqa: F811
):
    """A None status stamps seeding_done_at without creating history or a blocklist entry."""
    d = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    # An empty tag_map means every get_by_tag returns None.
    client = FakeClient({})

    monitor_downloads(
        db_session, secret_box=secret_box,
        client_factory=lambda *a: client, now=datetime.now(UTC),
    )
    db_session.commit()

    db_session.refresh(d)
    # A None status stamps seeding_done_at ...
    assert d.seeding_done_at is not None
    # ... without creating a history event or a blocklist entry.
    assert db_session.query(HistoryEvent).count() == 0
    assert db_session.query(BlocklistEntry).count() == 0
    # The row is not failed or removed; it stays completed.
    assert d.state == "completed"
    # No import job is added.
    assert db_session.query(Job).filter_by(name="import_download").count() == 0


def test_candidate_client_error_preserves_snapshot_and_updates_active_row(
    db_session, title_movie, indexer, client_config, secret_box,  # noqa: F811
):
    """A per-candidate client error leaves the snapshot untouched; the active row still updates."""
    # A candidate row that already has a persisted snapshot.
    candidate = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id,
        ratio=3.0, seeding_seconds=3600, inactive_seconds=600,
        upload_bps=128_000, uploaded_bytes=900_000_000, num_peers=3, paused=False,
    )
    # An active row in the same tick, with a stale snapshot.
    active = make_download(
        db_session, title_id=title_movie.id, indexer_id=indexer.id,
        state="downloading", imported=False,
    )
    # The fake client raises on the candidate's tag and returns a downloading
    # status for the active row's tag.
    active_status = DownloadStatus(
        hash="hash-active-new", name="Active", state=DownloadState.DOWNLOADING,
        raw_state="downloading", progress=0.42, size_bytes=2_000_000_000,
        downloaded_bytes=840_000_000, eta_seconds=300, save_path="/downloads",
        content_path="/downloads/Active", category="movies",
    )
    client = FakeClient(
        {active.client_tag: active_status},
        raise_on_get_tags={candidate.client_tag},
    )

    monitor_downloads(
        db_session, secret_box=secret_box,
        client_factory=lambda *a: client, now=datetime.now(UTC),
    )
    db_session.commit()

    # The candidate's snapshot is preserved; the row is neither failed nor reset.
    db_session.refresh(candidate)
    assert candidate.ratio == 3.0
    assert candidate.seeding_seconds == 3600
    assert candidate.inactive_seconds == 600
    assert candidate.upload_bps == 128_000
    assert candidate.uploaded_bytes == 900_000_000
    assert candidate.num_peers == 3
    assert candidate.paused is False
    assert candidate.state == "completed"
    assert candidate.seeding_done_at is None
    # The active row in the same tick is still updated.
    db_session.refresh(active)
    assert active.state == "downloading"
    assert active.client_hash == "hash-active-new"
    assert active.progress == 0.42
    # Neither a blocklist entry nor a download_failed history event is created.
    assert db_session.query(BlocklistEntry).count() == 0
    assert db_session.query(HistoryEvent).count() == 0


def test_error_status_sets_error_kind_and_good_status_clears_it(
    db_session, title_movie, indexer, client_config, secret_box,  # noqa: F811
):
    """An ERROR status records error_kind; a following good status clears it."""
    d = make_download(db_session, title_id=title_movie.id, indexer_id=indexer.id)

    # A client-reported error state records error_kind on the row.
    error_client = FakeClient(
        {d.client_tag: snapshot_status(
            ratio=1.0, seeding_seconds=60, inactive_seconds=30,
            upload_bps=0, uploaded_bytes=0, num_peers=0, paused=False,
            state=DownloadState.ERROR,
        )}
    )
    monitor_downloads(
        db_session, secret_box=secret_box,
        client_factory=lambda *a: error_client, now=datetime.now(UTC),
    )
    db_session.commit()

    db_session.refresh(d)
    assert d.error_kind == "client_error"
    assert d.state == "completed"

    # A subsequent normal status clears error_kind.
    good_client = FakeClient(
        {d.client_tag: snapshot_status(
            ratio=2.0, seeding_seconds=120, inactive_seconds=45,
            upload_bps=100_000, uploaded_bytes=500_000_000, num_peers=5, paused=False,
        )}
    )
    monitor_downloads(
        db_session, secret_box=secret_box,
        client_factory=lambda *a: good_client, now=datetime.now(UTC),
    )
    db_session.commit()

    db_session.refresh(d)
    assert d.error_kind is None
    assert d.state == "completed"