"""Task 31b: Import service and job — tests for import_download."""

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import MediaFile, RootFolder, Title, TitleStatus, TitleType
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
)
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.importer.service import import_download
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"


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
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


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
def root_folder(db_session, tmp_path):
    folder = RootFolder(path=str(tmp_path / "movies"))
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


@pytest.fixture()
def title_session(db_session):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=1,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


@pytest.fixture()
def completed_download(db_session, title_session, client_config):
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        release_guid="http://example.com/release",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        score=50,
        accepted=True,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)
    return d


# ---------------------------------------------------------------------------
# Helpers — fake client
# ---------------------------------------------------------------------------


def make_fake_client(tag_map=None, raise_on_get=None):
    """Return a fake DownloadClient instance."""
    _tag_map = tag_map or {}
    _raise = raise_on_get

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def get_by_tag(self, tag: str):
            if _raise:
                raise _raise
            return _tag_map.get(tag)

        def add(self, request):
            pass

        def remove(self, hash, *, delete_files=False):
            pass

        def version(self):
            return "4.6.0"

        def ensure_category(self, name):
            pass

    return FakeClient()


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_happy_path(db_session, tmp_path, secret_box, title_session, root_folder,
                    client_config):
    """The file is hardlinked at the expected name, the media file row is added,
    the title is available, imported is recorded and the source is intact."""
    # Set up: title has a root folder, download is completed
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    now = datetime.now(UTC)
    client = make_fake_client(tag_map={tag: status})

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()

    # Download is marked imported
    row = db_session.get(Download, d.id)
    assert row.imported_at is not None
    assert row.error_kind is None

    # Title is available
    title = db_session.get(Title, d.title_id)
    assert title.status == TitleStatus.AVAILABLE

    # Media file was added
    media_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(media_files) == 1
    assert media_files[0].quality == "WEBRip-1080p"

    # The destination file exists
    dest_path = Path(media_files[0].path)
    assert dest_path.exists()

    # Source is intact (not moved)
    assert video_file.exists()

    # History event recorded
    events = db_session.query(HistoryEvent).filter_by(
        title_id=title.id, type=HistoryEventType.IMPORTED
    ).all()
    assert len(events) == 1
    assert events[0].payload["download_id"] == d.id
    assert events[0].payload["mode"] == "hardlink"

    # Second call is a no-op
    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=tmp_path / "recycle",
        now=now,
    )
    db_session.commit()
    row = db_session.get(Download, d.id)
    assert row.imported_at is not None
    media_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(media_files) == 1


# ---------------------------------------------------------------------------
# Upgrade: old file recycled
# ---------------------------------------------------------------------------


def test_upgrade_recycles_old_file(db_session, tmp_path, secret_box, root_folder,
                                    client_config):
    """The old file is in the recycle dir and its old row is replaced."""
    now = datetime.now(UTC)

    # Set up title with an existing media file
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=root_folder.id,
    )
    db_session.add(title)
    db_session.commit()
    db_session.refresh(title)

    # Create old file at the destination
    dest_dir = tmp_path / "movies" / "Test Movie (2024)"
    dest_dir.mkdir(parents=True)
    old_file = dest_dir / "Test Movie (2024) [WEBRip-1080p].mkv"
    old_file.write_bytes(b"old content")

    old_media = MediaFile(
        title_id=title.id,
        path=str(old_file),
        size=12,
        quality="WEBRip-1080p",
    )
    db_session.add(old_media)
    db_session.commit()

    # Set up download
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    new_video = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    new_video.write_bytes(b"new video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=now - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    # Recycle dir must be outside the root folder so recycled files don't
    # block the destination path.
    recycle_dir = tmp_path / "recycle"

    client = make_fake_client(tag_map={tag: status})

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=recycle_dir,
        now=now,
    )
    db_session.commit()

    # Old file was recycled — the file at the destination is now the new file
    # with new content, while the old file is in the recycle dir
    recycle_path = tmp_path / "recycle"
    assert recycle_path.exists(), "Recycle directory should exist after import"
    recycled_files = list(recycle_path.rglob("*"))
    assert len(recycled_files) >= 1, (
        f"Expected at least 1 file in recycle dir, got {len(recycled_files)}"
    )
    # The file at the destination should have the NEW content (from place_file)
    dest_path = dest_dir / "Test Movie (2024) [WEBRip-1080p].mkv"
    new_content = dest_path.read_bytes()
    assert new_content == b"new video content"

    # Media file row was replaced
    media_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(media_files) == 1
    assert media_files[0].path == str(dest_dir / "Test Movie (2024) [WEBRip-1080p].mkv")
    assert media_files[0].size == len(b"new video content")

    # Download is marked imported
    row = db_session.get(Download, d.id)
    assert row.imported_at is not None


# ---------------------------------------------------------------------------
# Upgrade: re-import (same file) is not recycled
# ---------------------------------------------------------------------------


def test_upgrade_reimport_same_file_not_recycled(db_session, tmp_path, secret_box,
                                                   root_folder, client_config):
    """When the video is already at the destination (same file), it is not
    recycled and not added to replaced."""
    now = datetime.now(UTC)

    # Set up title with an existing media file whose path IS the video
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        root_folder_id=root_folder.id,
    )
    db_session.add(title)
    db_session.commit()
    db_session.refresh(title)

    # Create the destination directory and the video file there
    dest_dir = tmp_path / "movies" / "Test Movie (2024)"
    dest_dir.mkdir(parents=True)
    dest_file = dest_dir / "Test Movie (2024) [WEBRip-1080p].mkv"
    dest_file.write_bytes(b"already here content")

    old_media = MediaFile(
        title_id=title.id,
        path=str(dest_file),
        size=len(b"already here content"),
        quality="WEBRip-1080p",
    )
    db_session.add(old_media)
    db_session.commit()

    # Set up download — the source video IS the same file as the destination
    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    # Create a hardlink so both paths point to the same inode
    video_file = content_dir / "Test.Movie.2024.1080p.WEBRip.x264.mkv"
    os.link(dest_file, video_file)

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=now - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    recycle_dir = tmp_path / "recycle"
    client = make_fake_client(tag_map={tag: status})

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: client,
        recycle_dir=recycle_dir,
        now=now,
    )
    db_session.commit()

    # The old media row was deleted and a new one created (same path)
    media_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(media_files) == 1
    assert media_files[0].path == str(dest_file)

    # The file still exists at the destination
    assert dest_file.exists()

    # Recycle dir is empty — same-file re-import never recycles
    assert not recycle_dir.exists() or not any(recycle_dir.rglob("*"))

    # History event: replaced is empty, mode is "existing"
    imported_events = db_session.query(HistoryEvent).filter_by(
        title_id=title.id, type=HistoryEventType.IMPORTED
    ).all()
    assert len(imported_events) == 1
    assert imported_events[0].payload["replaced"] == []
    assert imported_events[0].payload["mode"] == "existing"

    # dest_file is the same inode as the source video
    assert os.path.samefile(dest_file, video_file)

    # Download is marked imported
    row = db_session.get(Download, d.id)
    assert row.imported_at is not None


# ---------------------------------------------------------------------------
# Failure: no_root_folder
# ---------------------------------------------------------------------------


def test_failure_no_root_folder(db_session, tmp_path, secret_box, title_session):
    """No root folder -> failure is handled: error_kind set, title resets,
    import_failed recorded, imported_at is None."""
    title_session.root_folder_id = None
    db_session.commit()

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    _verify_import_failure(db_session, title_session.id, d.id,
                           "Test.Movie.2024.1080p", "import_no_root_folder",
                           "no_root_folder")

    row = db_session.get(Download, d.id)
    assert row.imported_at is None


def test_failure_no_root_folder_missing_root(db_session, tmp_path, secret_box, title_session):
    """Root folder id set but row missing -> failure handled correctly."""
    title_session.root_folder_id = 9999
    db_session.commit()

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    _verify_import_failure(db_session, title_session.id, d.id,
                           "Test.Movie.2024.1080p", "import_no_root_folder",
                           "no_root_folder")

    row = db_session.get(Download, d.id)
    assert row.imported_at is None


# ---------------------------------------------------------------------------
# Failure: missing_from_client
# ---------------------------------------------------------------------------


def test_failure_missing_from_client(db_session, tmp_path, secret_box, title_session,
                                       root_folder, client_config):
    """Client returns None for the tag -> failure handled correctly."""
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(tag_map={tag: None}),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    _verify_import_failure(db_session, title_session.id, d.id,
                           "Test.Movie.2024.1080p", "import_missing_from_client",
                           "missing_from_client")

    row = db_session.get(Download, d.id)
    assert row.imported_at is None


# ---------------------------------------------------------------------------
# Failure: no_video
# ---------------------------------------------------------------------------


def test_failure_no_video(db_session, tmp_path, secret_box, title_session, root_folder,
                           client_config):
    """No video file in content -> failure handled correctly."""
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Test.Movie.2024.1080p"
    content_dir.mkdir()

    # Only a text file, no video
    (content_dir / "readme.txt").write_bytes(b"not a video")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Test.Movie.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(tag_map={tag: status}),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    _verify_import_failure(db_session, title_session.id, d.id,
                           "Test.Movie.2024.1080p", "import_no_video",
                           "no_video")

    row = db_session.get(Download, d.id)
    assert row.imported_at is None


# ---------------------------------------------------------------------------
# Failure: title_mismatch
# ---------------------------------------------------------------------------


def test_failure_title_mismatch(db_session, tmp_path, secret_box, title_session, root_folder,
                                 client_config):
    """Release name doesn't match title -> failure handled correctly."""
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    downloads_dir = tmp_path / "downloads"
    downloads_dir.mkdir()
    content_dir = downloads_dir / "Completely.Different.2024.1080p"
    content_dir.mkdir()

    video_file = content_dir / "Completely.Different.2024.1080p.WEBRip.x264.mkv"
    video_file.write_bytes(b"fake video content")

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Completely.Different.2024.1080p.WEBRip.x264",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    status = DownloadStatus(
        hash="abc123",
        name="Completely.Different.2024.1080p",
        state="completed",
        raw_state="completed",
        progress=1.0,
        size_bytes=2_000_000_000,
        downloaded_bytes=2_000_000_000,
        eta_seconds=0,
        save_path=str(downloads_dir),
        content_path=str(content_dir),
        category="movies",
    )

    import_download(
        db_session,
        d.id,
        secret_box=secret_box,
        client_factory=lambda u, k, p: make_fake_client(tag_map={tag: status}),
        recycle_dir=tmp_path / "recycle",
    )
    db_session.commit()

    _verify_import_failure(db_session, title_session.id, d.id,
                           "Completely.Different.2024.1080p.WEBRip.x264",
                           "import_title_mismatch", "title_mismatch")

    row = db_session.get(Download, d.id)
    assert row.imported_at is None


# ---------------------------------------------------------------------------
# Failure: each failure sets error_kind, resets title to DOWNLOADING, records
# import_failed, imported_at is None
# ---------------------------------------------------------------------------


def _verify_import_failure(db_session, title_id, download_id, release_name,
                            error_kind, kind):
    """Common assertions for import failure scenarios."""
    download = db_session.get(Download, download_id)
    assert download.error_kind == error_kind

    title = db_session.get(Title, title_id)
    assert title.status == TitleStatus.DOWNLOADING

    event = db_session.query(HistoryEvent).filter_by(
        title_id=title_id, type=HistoryEventType.IMPORT_FAILED
    ).first()
    assert event is not None
    assert event.payload["download_id"] == download_id
    assert event.payload["release_name"] == release_name
    assert event.payload["reason"] == kind


# ---------------------------------------------------------------------------
# Client error propagates
# ---------------------------------------------------------------------------


def test_client_error_propagates(db_session, tmp_path, secret_box, title_session, root_folder,
                                  client_config):
    """A DownloadClientError propagates so the job retries."""
    title_session.root_folder_id = root_folder.id
    db_session.commit()

    tag = f"at-{uuid.uuid4().hex}"
    d = Download(
        title_id=title_session.id,
        client_kind="qbittorrent",
        client_tag=tag,
        release_name="Test.Movie.2024.1080p",
        indexer_id=1,
        indexer_name="TestIndexer",
        quality="WEBRip-1080p",
        size_bytes=2_000_000_000,
        state="completed",
        progress=1.0,
        grabbed_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    db_session.add(d)
    db_session.commit()
    db_session.refresh(d)

    error = DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    with pytest.raises(DownloadClientError):
        import_download(
            db_session,
            d.id,
            secret_box=secret_box,
            client_factory=lambda u, k, p: make_fake_client(raise_on_get=error),
            recycle_dir=tmp_path / "recycle",
        )


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_upgrades_and_downgrades(tmp_path, settings):
    """The migration adds and removes the imported_at column cleanly."""

    from alembic import command
    from sqlalchemy import inspect as sa_inspect

    from all_togetharr.platform.migrations import alembic_config

    engine = create_engine(f"sqlite:///{tmp_path / 'mig.db'}")
    run_migrations(engine)

    # Upgrade already ran via run_migrations
    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "imported_at" in download_cols

    # Downgrade
    os.environ["DATABASE_URL"] = settings.database_url
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0017_blocklist")

    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "imported_at" not in download_cols

    # Upgrade again
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "imported_at" in download_cols

    engine.dispose()


# ---------------------------------------------------------------------------
# create_app registers import_download
# ---------------------------------------------------------------------------


def test_create_app_registers_import_download(settings):
    """create_app registers import_download handler."""
    from all_togetharr.main import create_app

    app = create_app(settings)
    runner = app.state.job_runner

    assert "import_download" in runner._handlers
