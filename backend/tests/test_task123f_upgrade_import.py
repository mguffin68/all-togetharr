"""Task 123f: import notifies "imported" on a first import and "upgrade" on a
replacement, with the quality strings in the body and structured fields.

Covers:
- first movie / episode import queues only "imported" with a "Quality: <new>"
  body line and a Quality field; the episode label rides on the series path
- replacing a file queues only "upgrade" with the old→new quality string in
  body and field, and never an "imported" job
- a channel subscribed to "imported" only gets no upgrade job; a channel
  subscribed to "upgrade" only gets no first-import job
- history stays an "imported" event carrying the "replaced" list
- the body never contains the literal "None": a missing quality omits the
  Quality line/field on a first import, and an upgrade with a missing new
  quality reads "<old> → Unknown"
"""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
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
from all_togetharr.importer.service import import_episode_file, import_file
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def db_engine(tmp_path):
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture
def db_session(db_engine):
    SessionLocal = sessionmaker(bind=db_engine)
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def root_folder(db_session, tmp_path):
    folder = RootFolder(path=str(tmp_path / "library"))
    db_session.add(folder)
    db_session.commit()
    db_session.refresh(folder)
    return folder


def _no_probe(path):
    return None


def _write_video(path: Path, content: bytes = b"fake video"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _add_channel(session, events=None, enabled=True, **kwargs):
    ch = NotificationChannel(
        name="TestChannel",
        type="webhook",
        enabled=enabled,
        events=events or [],
        settings={"url": "https://example.com/hook"},
        **kwargs,
    )
    session.add(ch)
    session.commit()
    session.refresh(ch)
    return ch


def _add_movie(session, root_folder, **kwargs):
    defaults = dict(
        type=TitleType.MOVIE,
        tmdb_id=1234,
        name="Test Movie",
        year=2024,
        status=TitleStatus.IMPORTING,
        monitored=True,
        root_folder_id=root_folder.id,
    )
    defaults.update(kwargs)
    t = Title(**defaults)
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _add_series(session, root_folder, **kwargs):
    defaults = dict(
        type=TitleType.SERIES,
        tmdb_id=5678,
        name="Test Series",
        year=2023,
        status=TitleStatus.APPROVED,
        monitored=True,
        root_folder_id=root_folder.id,
    )
    defaults.update(kwargs)
    t = Title(**defaults)
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _add_season_episode(session, series, season_number=1, episode_number=1,
                        name="Pilot"):
    season = Season(title_id=series.id, season_number=season_number)
    session.add(season)
    session.flush()
    ep = Episode(title_id=series.id, season_number=season_number,
                 episode_number=episode_number, name=name, season=season)
    session.add(ep)
    session.commit()
    session.refresh(ep)
    return ep


def _get_pending_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


def _drain_jobs(session):
    """Delete all queued notification jobs (simulates delivery between imports)."""
    session.query(Job).delete()
    session.commit()


# ---------------------------------------------------------------------------
# First import: "imported" only
# ---------------------------------------------------------------------------


def test_first_movie_import_queues_imported(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported"])
    title = _add_movie(db_session, root_folder)

    video = _write_video(tmp_path / "dl" / "movie.mkv", b"content")
    import_file(
        db_session, title, video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "imported"
    assert "Quality: WEBDL-1080p" in jobs[0].payload["body"]
    assert jobs[0].payload["fields"] == [["Quality", "WEBDL-1080p"]]
    assert "None" not in jobs[0].payload["body"]


def test_first_episode_import_queues_imported_with_label(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported"])
    series = _add_series(db_session, root_folder)
    ep = _add_season_episode(db_session, series, season_number=1,
                             episode_number=2, name="Episode Two")

    video = _write_video(tmp_path / "dl" / "episode.mkv", b"content")
    import_episode_file(
        db_session, series, video, [ep],
        quality="WEBDL-1080p", format_score=80,
        release_name="Series.S01E02.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "imported"
    body = jobs[0].payload["body"]
    assert "Quality: WEBDL-1080p" in body
    assert "Episode: S01E02" in body
    assert jobs[0].payload["fields"] == [["Quality", "WEBDL-1080p"]]


# ---------------------------------------------------------------------------
# Replacement: "upgrade" only
# ---------------------------------------------------------------------------


def test_movie_replacement_queues_upgrade_only(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported", "upgrade"])
    title = _add_movie(db_session, root_folder)

    # First import establishes the old file.
    old_video = _write_video(tmp_path / "dl1" / "old.mkv", b"old")
    import_file(
        db_session, title, old_video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )
    # Drain so only the replacement's job is observable.
    _drain_jobs(db_session)

    new_video = _write_video(tmp_path / "dl2" / "new.mkv", b"new")
    import_file(
        db_session, title, new_video,
        quality="WEBRip-1080p", format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "upgrade"
    body = jobs[0].payload["body"]
    assert "Quality: WEBDL-1080p → WEBRip-1080p" in body
    assert jobs[0].payload["fields"] == [["Quality", "WEBDL-1080p → WEBRip-1080p"]]
    assert "None" not in body


def test_episode_replacement_queues_upgrade_only(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported", "upgrade"])
    series = _add_series(db_session, root_folder)
    ep = _add_season_episode(db_session, series, season_number=1,
                             episode_number=1, name="Pilot")

    # First import establishes the old file.
    old_video = _write_video(tmp_path / "dl1" / "old.mkv", b"old")
    import_episode_file(
        db_session, series, old_video, [ep],
        quality="WEBDL-1080p", format_score=80,
        release_name="Series.S01E01.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )
    _drain_jobs(db_session)

    new_video = _write_video(tmp_path / "dl2" / "new.mkv", b"new")
    import_episode_file(
        db_session, series, new_video, [ep],
        quality="WEBRip-1080p", format_score=70,
        release_name="Series.S01E01.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "upgrade"
    body = jobs[0].payload["body"]
    assert "Quality: WEBDL-1080p → WEBRip-1080p" in body
    assert "Episode: S01E01" in body


# ---------------------------------------------------------------------------
# Old-quality fallback when the replaced file has no recorded quality
# ---------------------------------------------------------------------------


def test_movie_replacement_with_null_old_quality_uses_unknown(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["upgrade"])
    title = _add_movie(db_session, root_folder)

    # Seed an old MediaFile row whose quality was never recorded.
    old_path = tmp_path / "library" / "old.mkv"
    old_path.parent.mkdir(parents=True, exist_ok=True)
    old_path.write_bytes(b"old")
    old_file = MediaFile(title_id=title.id, path=str(old_path), size=3,
                         quality=None, custom_format_score=0)
    db_session.add(old_file)
    db_session.commit()

    new_video = _write_video(tmp_path / "dl" / "new.mkv", b"new")
    import_file(
        db_session, title, new_video,
        quality="WEBRip-1080p", format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "upgrade"
    body = jobs[0].payload["body"]
    assert "Quality: Unknown → WEBRip-1080p" in body
    assert "None" not in body


def test_movie_replacement_joins_multiple_old_qualities(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["upgrade"])
    title = _add_movie(db_session, root_folder)

    # Two old files with different qualities, both replaced by one new import.
    # (A title normally has one file, but the join must be order-stable.)
    lib = tmp_path / "library"
    lib.mkdir(parents=True, exist_ok=True)
    for name, quality in (("a.mkv", "WEBDL-720p"), ("b.mkv", "HDTV-720p")):
        p = lib / name
        p.write_bytes(b"x")
        db_session.add(MediaFile(title_id=title.id, path=str(p), size=1,
                                  quality=quality, custom_format_score=0))
    db_session.commit()

    new_video = _write_video(tmp_path / "dl" / "new.mkv", b"new")
    import_file(
        db_session, title, new_video,
        quality="WEBRip-1080p", format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    body = jobs[0].payload["body"]
    assert "Quality: WEBDL-720p, HDTV-720p → WEBRip-1080p" in body


# ---------------------------------------------------------------------------
# Channel toggles
# ---------------------------------------------------------------------------


def test_imported_only_channel_gets_no_upgrade_job(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported"])  # not subscribed to upgrade
    title = _add_movie(db_session, root_folder)

    old_video = _write_video(tmp_path / "dl1" / "old.mkv", b"old")
    import_file(
        db_session, title, old_video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )
    _drain_jobs(db_session)

    new_video = _write_video(tmp_path / "dl2" / "new.mkv", b"new")
    import_file(
        db_session, title, new_video,
        quality="WEBRip-1080p", format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    # The channel is not subscribed to "upgrade", so the replacement queues nothing.
    assert _get_pending_jobs(db_session) == []


def test_upgrade_only_channel_gets_no_first_import_job(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["upgrade"])  # not subscribed to imported
    title = _add_movie(db_session, root_folder)

    video = _write_video(tmp_path / "dl" / "movie.mkv", b"content")
    import_file(
        db_session, title, video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    # The channel is not subscribed to "imported", so the first import queues nothing.
    assert _get_pending_jobs(db_session) == []


# ---------------------------------------------------------------------------
# History is unchanged
# ---------------------------------------------------------------------------


def test_history_stays_imported_with_replaced_list(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported", "upgrade"])
    title = _add_movie(db_session, root_folder)

    old_video = _write_video(tmp_path / "dl1" / "old.mkv", b"old")
    first = import_file(
        db_session, title, old_video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )
    _drain_jobs(db_session)

    new_video = _write_video(tmp_path / "dl2" / "new.mkv", b"new")
    second = import_file(
        db_session, title, new_video,
        quality="WEBRip-1080p", format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    events = db_session.query(HistoryEvent).filter_by(
        title_id=title.id, type=HistoryEventType.IMPORTED
    ).all()
    assert len(events) == 2
    # The replacement history event is still type "imported" and still records
    # the old library path in "replaced" (history semantics unchanged).
    assert first.path in events[1].payload["replaced"]
    assert events[1].payload["quality"] == "WEBRip-1080p"
    assert events[1].payload["path"] == second.path
    # ImportResult.replaced still lists the old library path.
    assert first.path in second.replaced


# ---------------------------------------------------------------------------
# Missing quality: the Quality line/field is omitted, never "None"
# ---------------------------------------------------------------------------


def test_first_movie_import_without_quality_omits_quality_line(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported"])
    title = _add_movie(db_session, root_folder)

    video = _write_video(tmp_path / "dl" / "movie.mkv", b"content")
    import_file(
        db_session, title, video,
        quality=None, format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "imported"
    body = jobs[0].payload["body"]
    # A missing quality never prints "None": the Quality line is omitted
    # entirely and no empty field is queued.
    assert "None" not in body
    assert "Quality:" not in body
    assert body == "Title: Test Movie (2024)"
    assert "fields" not in jobs[0].payload


def test_first_episode_import_without_quality_omits_quality_line(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["imported"])
    series = _add_series(db_session, root_folder)
    ep = _add_season_episode(db_session, series, season_number=1,
                             episode_number=2, name="Episode Two")

    video = _write_video(tmp_path / "dl" / "episode.mkv", b"content")
    import_episode_file(
        db_session, series, video, [ep],
        quality=None, format_score=80,
        release_name="Series.S01E02.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "imported"
    body = jobs[0].payload["body"]
    # A missing quality never prints "None": the Quality line is omitted,
    # the episode label still rides on the body.
    assert "None" not in body
    assert "Quality:" not in body
    assert "Episode: S01E02" in body
    assert "Title: Test Series (2023)" in body
    assert "fields" not in jobs[0].payload


def test_replacement_without_new_quality_shows_unknown(db_session, root_folder, tmp_path):
    _add_channel(db_session, events=["upgrade"])
    title = _add_movie(db_session, root_folder)

    # First import establishes the old file with a recorded quality.
    old_video = _write_video(tmp_path / "dl1" / "old.mkv", b"old")
    import_file(
        db_session, title, old_video,
        quality="WEBDL-1080p", format_score=80,
        release_name="Movie.2024.WEBDL",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )
    # Drain so only the replacement's job is observable.
    _drain_jobs(db_session)

    new_video = _write_video(tmp_path / "dl2" / "new.mkv", b"new")
    import_file(
        db_session, title, new_video,
        quality=None, format_score=70,
        release_name="Movie.2024.WEBRip",
        recycle_dir=tmp_path / "recycle",
        now=datetime.now(UTC),
        prober=_no_probe,
    )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "upgrade"
    body = jobs[0].payload["body"]
    # A missing new quality never prints "None": it reads "Unknown".
    assert "None" not in body
    assert "Quality: WEBDL-1080p → Unknown" in body
    assert jobs[0].payload["fields"] == [["Quality", "WEBDL-1080p → Unknown"]]