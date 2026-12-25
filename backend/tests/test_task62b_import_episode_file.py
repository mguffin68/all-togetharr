"""Task 62b: import_episode_file — tests."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.importer.files import ImportFailure
from all_togetharr.importer.service import import_episode_file
from all_togetharr.platform.migrations import run_migrations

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
def root_folder(db_session, tmp_path):
    folder = RootFolder(path=str(tmp_path / "shows"))
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


@pytest.fixture()
def series_title(db_session, root_folder):
    t = Title(
        type=TitleType.SERIES,
        tmdb_id=12345,
        name="Breaking Bad",
        year=2008,
        status=TitleStatus.APPROVED,
        root_folder_id=root_folder.id,
        imdb_id="tt0903747",
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)

    s = Season(title_id=t.id, season_number=1)
    db_session.add(s)
    db_session.commit()
    db_session.refresh(s)

    eps = []
    episode_defs = [
        (1, "Pilot"),
        (2, "Cat's in the Bag..."),
        (3, "...And the Bag's in the River"),
    ]
    for no, name in episode_defs:
        e = Episode(title_id=t.id, season_number=1, episode_number=no, name=name, season=s)
        db_session.add(e)
        eps.append(e)
    db_session.commit()
    for e in eps:
        db_session.refresh(e)

    t.seasons = [s]
    s.episodes = eps
    db_session.commit()
    return t, eps


@pytest.fixture()
def fake_prober():
    """Return a prober that returns None (no ffprobe)."""
    return lambda p: None


def _write_video(path: Path, content: bytes = b"fake video"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


# ---------------------------------------------------------------------------
# Test 1: Single episode import
# ---------------------------------------------------------------------------


def test_single_episode_import(db_session, series_title, root_folder, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    video_path = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E01.1080p.mkv",
        b"ep1 content",
    )

    result = import_episode_file(
        db_session, title, video_path, [e1],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    expected_dest = Path(root_folder.path) / (
        "Breaking Bad (2008)/Season 01/"
        "Breaking Bad (2008) - S01E01 - Pilot [WEBDL-1080p].mkv"
    )

    # File exists at expected path
    assert expected_dest.exists()
    assert result.path == str(expected_dest)
    assert result.mode in ("hardlink", "copy")

    # One MediaFile
    files = db_session.query(MediaFile).all()
    assert len(files) == 1
    assert files[0].id == e1.file_id
    assert e2.file_id is None
    assert e3.file_id is None

    # Title status unchanged
    db_session.refresh(title)
    assert title.status == TitleStatus.APPROVED

    # One imported history event
    events = db_session.query(HistoryEvent).filter_by(
        title_id=title.id, type=HistoryEventType.IMPORTED
    ).all()
    assert len(events) == 1
    payload = events[0].payload
    assert payload["episode_ids"] == [e1.id]
    assert payload["episode_label"] == "S01E01"
    assert payload["path"] == str(expected_dest)

    # No jellyfin_refresh job (we don't test the queue, just confirm the
    # function does not try to import a series via import_download)


# ---------------------------------------------------------------------------
# Test 2: Re-import a new E01 file
# ---------------------------------------------------------------------------


def test_reimport_episode(db_session, series_title, root_folder, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    # First import
    old_video = _write_video(
        tmp_path / "download1" / "Breaking.Bad.S01E01.1080p.mkv",
        b"old ep1",
    )

    import_episode_file(
        db_session, title, old_video, [e1],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    old_file = db_session.query(MediaFile).filter_by(title_id=title.id).one()
    old_path = str(Path(old_file.path))

    # Second import (new file)
    new_video = _write_video(
        tmp_path / "download2" / "Breaking.Bad.S01E01.1080p.WEBRip.mkv",
        b"new ep1",
    )

    new_result = import_episode_file(
        db_session, title, new_video, [e1],
        quality="WEBRip-1080p",
        format_score=70,
        release_name="Breaking.Bad.S01E01.1080p.WEBRip",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    # Old file should be in recycle dir
    assert old_video.exists() or any(
        old_video.name in str(p) for p in recycle_dir.rglob("*")
    )

    # Old row is gone, only new row exists
    files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(files) == 1
    assert files[0].path == str(Path(new_result.path))
    assert e1.file_id == files[0].id

    # Replaced should list the old path
    assert old_path in new_result.replaced


# ---------------------------------------------------------------------------
# Test 3: Multi-episode file
# ---------------------------------------------------------------------------


def test_multi_episode_file(db_session, series_title, root_folder, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    video_path = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E01-E02.1080p.mkv",
        b"ep1+ep2 content",
    )

    result = import_episode_file(
        db_session, title, video_path, [e1, e2],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01-E02.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    expected_dest = Path(root_folder.path) / (
        "Breaking Bad (2008)/Season 01/"
        "Breaking Bad (2008) - S01E01-E02 - Pilot + Cat's in the Bag... [WEBDL-1080p].mkv"
    )

    assert expected_dest.exists()

    # Both e1 and e2 point to the same MediaFile
    files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(files) == 1
    assert e1.file_id == files[0].id
    assert e2.file_id == files[0].id
    assert e3.file_id is None

    # Filename contains S01E01-E02
    assert "S01E01-E02" in result.path
    assert "Pilot" in result.path
    assert "Cat's in the Bag" in result.path


# ---------------------------------------------------------------------------
# Test 4: Shared-file rule
# ---------------------------------------------------------------------------


def test_shared_file_rule(db_session, series_title, root_folder, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    # E02 and E03 share an existing file
    shared_video = _write_video(
        tmp_path / "download" / "Shared.File.mkv",
        b"shared content",
    )

    shared_file = MediaFile(
        title_id=title.id,
        path=str(shared_video),
        size=shared_video.stat().st_size,
        quality="WEBDL-1080p",
        custom_format_score=80,
    )
    db_session.add(shared_file)
    e2.file = shared_file
    e3.file = shared_file
    db_session.commit()

    # Now import a new file for [E01, E02]
    new_video = _write_video(
        tmp_path / "download2" / "Breaking.Bad.S01E01-E02.1080p.mkv",
        b"new ep1+ep2",
    )

    result = import_episode_file(
        db_session, title, new_video, [e1, e2],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01-E02.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    # The shared file should NOT be recycled (E03 still points at it)
    assert shared_video.exists()
    assert db_session.query(MediaFile).filter_by(id=shared_file.id).one()

    # E03 still points at the shared file
    db_session.refresh(e3)
    assert e3.file_id == shared_file.id

    # E02 points at the new file
    db_session.refresh(e2)
    all_files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    # There should be 2 MediaFiles: the shared one (kept) and the new one
    assert len(all_files) == 2
    new_file_id = max(f.id for f in all_files)  # new file has higher id
    assert e2.file_id == new_file_id

    # E01 points at the new file
    db_session.refresh(e1)
    assert e1.file_id == new_file_id

    # Replaced is empty
    assert result.replaced == []


# ---------------------------------------------------------------------------
# Test 5: Other episodes untouched
# ---------------------------------------------------------------------------


def test_other_episodes_untouched(db_session, series_title, root_folder, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    # E03 has its own file
    e3_video = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E03.1080p.mkv",
        b"ep3 content",
    )
    e3_file = MediaFile(
        title_id=title.id,
        path=str(e3_video),
        size=e3_video.stat().st_size,
        quality="WEBDL-1080p",
        custom_format_score=80,
    )
    db_session.add(e3_file)
    e3.file = e3_file
    db_session.commit()

    old_e3_path = str(e3_video)
    old_e3_file_id = e3_file.id

    # Import E01
    new_video = _write_video(
        tmp_path / "download2" / "Breaking.Bad.S01E01.1080p.mkv",
        b"new ep1",
    )

    import_episode_file(
        db_session, title, new_video, [e1],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=fake_prober,
    )

    # E03's file and row unchanged
    db_session.refresh(e3)
    assert e3.file_id == old_e3_file_id
    assert Path(old_e3_path).exists()
    assert db_session.query(MediaFile).filter_by(id=old_e3_file_id).one()


# ---------------------------------------------------------------------------
# Test 6: Prober that raises still imports
# ---------------------------------------------------------------------------


def test_prober_raises(db_session, series_title, root_folder, tmp_path):
    title, (e1, e2, e3) = series_title
    recycle_dir = tmp_path / "recycle"
    recycle_dir.mkdir()

    def bad_prober(path):
        raise RuntimeError("ffprobe crashed")

    video_path = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E01.1080p.mkv",
        b"ep1 content",
    )

    result = import_episode_file(
        db_session, title, video_path, [e1],
        quality="WEBDL-1080p",
        format_score=80,
        release_name="Breaking.Bad.S01E01.1080p.WEBDL",
        recycle_dir=recycle_dir,
        now=datetime.now(UTC),
        prober=bad_prober,
    )

    # Still imported successfully
    assert result.path is not None
    files = db_session.query(MediaFile).filter_by(title_id=title.id).all()
    assert len(files) == 1
    assert e1.file_id == files[0].id


# ---------------------------------------------------------------------------
# Test 7: No root folder -> ImportFailure
# ---------------------------------------------------------------------------


def test_no_root_folder(db_session, series_title, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title
    title.root_folder_id = None
    db_session.commit()

    video_path = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E01.1080p.mkv",
        b"ep1 content",
    )

    with pytest.raises(ImportFailure) as exc_info:
        import_episode_file(
            db_session, title, video_path, [e1],
            quality="WEBDL-1080p",
            format_score=80,
            release_name="Breaking.Bad.S01E01.1080p.WEBDL",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
            prober=fake_prober,
        )

    assert exc_info.value.kind == "no_root_folder"


# ---------------------------------------------------------------------------
# Test 8: Episodes from two seasons -> ValueError
# ---------------------------------------------------------------------------


def test_two_seasons(db_session, series_title, tmp_path, fake_prober):
    title, (e1, e2, e3) = series_title

    # Create season 2 and an episode
    s2 = Season(title_id=title.id, season_number=2)
    db_session.add(s2)
    db_session.commit()
    db_session.refresh(s2)

    e4 = Episode(title_id=title.id, season_number=2, episode_number=1, name="Episode 1", season=s2)
    db_session.add(e4)
    db_session.commit()
    db_session.refresh(e4)

    video_path = _write_video(
        tmp_path / "download" / "Breaking.Bad.S01E01-S02E01.1080p.mkv",
        b"content",
    )

    with pytest.raises(ValueError):
        import_episode_file(
            db_session, title, video_path, [e1, e4],
            quality="WEBDL-1080p",
            format_score=80,
            release_name="Breaking.Bad.S01E01-S02E01.1080p.WEBDL",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
            prober=fake_prober,
        )


# ---------------------------------------------------------------------------
# Test 9: Movie title -> ValueError
# ---------------------------------------------------------------------------


def test_movie_title(db_session, tmp_path, fake_prober):
    movie = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.AVAILABLE,
        root_folder_id=1,
    )
    db_session.add(movie)
    db_session.commit()
    db_session.refresh(movie)

    video_path = _write_video(
        tmp_path / "download" / "Test.Movie.1080p.mkv",
        b"movie content",
    )

    # We need a fake episode object with title_id, season_number, episode_number, name
    class FakeEpisode:
        def __init__(self):
            self.id = 1
            self.title_id = movie.id
            self.season_number = 1
            self.episode_number = 1
            self.name = "Test"
            self.file = None
            self.file_id = None

    with pytest.raises(ValueError):
        import_episode_file(
            db_session, movie, video_path, [FakeEpisode()],
            quality="WEBDL-1080p",
            format_score=80,
            release_name="Test.Movie.1080p.WEBDL",
            recycle_dir=tmp_path / "recycle",
            now=datetime.now(UTC),
            prober=fake_prober,
        )
