"""Task 123e: the grabbed notification carries quality, indexer and release group.

Covers:
- body detail lines "Quality: ...", "Indexer: ..." and "Release: ..." in that
  order after Title/Episode/User
- payload ``fields`` list of [k, v] pairs: Quality (when quality is set),
  Indexer, and Source only when ``parse_release`` yields a group
- quality None/"" omits the Quality line/field instead of printing "None"
- a channel not subscribed to "grabbed" gets no job
- the "grabbed" history payload is unchanged (quality/indexer_name/...)
- episode label and user name still ride on the message
"""

from unittest.mock import patch

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import (
    Episode,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import Release
from all_togetharr.indexers.models import Indexer
from all_togetharr.notifications.models import NotificationChannel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

# ---------------------------------------------------------------------------
# Fixtures / helpers (modelled on test_task79b1_notification_events.py)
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
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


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


def _add_user(session, name="testuser"):
    return create_user(session, name=name, password="password123", role=Role.REQUESTER)


def _add_title(session, **kwargs):
    defaults = dict(
        type=TitleType.MOVIE,
        tmdb_id=1234,
        name="Test Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
        monitored=True,
    )
    defaults.update(kwargs)
    t = Title(**defaults)
    session.add(t)
    session.commit()
    session.refresh(t)
    return t


def _add_indexer(session, name="TestIndexer"):
    idx = Indexer(
        name=name,
        base_url="https://indexer.example.com",
        api_key_encrypted=Fernet.generate_key().decode(),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)
    return idx


def _add_release(session, title, indexer, **kwargs):
    defaults = dict(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name=indexer.name,
        guid="http://example.com/r",
        name="Movie.Name.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=5,
        quality="Web-DL-1080p",
        accepted=True,
        rejections=[],
        download_url_encrypted=None,
        magnet_url="magnet:?fake",
        flags=[],
    )
    defaults.update(kwargs)
    r = Release(**defaults)
    session.add(r)
    session.commit()
    session.refresh(r)
    return r


def _get_pending_jobs(session):
    return session.scalars(
        select(Job).where(Job.name == "send_notification", Job.status == JobStatus.PENDING)
    ).all()


class FakeClient:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def ensure_category(self, name):
        pass

    def add(self, request):
        pass


def _grab(db_session, secret_box, release):
    """Run grab_release with the client/fetcher/config patched out."""
    from all_togetharr.downloads.grab import grab_release

    with patch("all_togetharr.downloads.grab.fetch_release") as mock_fetch, \
         patch("all_togetharr.downloads.grab.build_client") as mock_client, \
         patch("all_togetharr.downloads.grab.get_client_config") as mock_config:
        mock_fetch.return_value = type("FetchedRelease", (), {"magnet": "magnet:?x"})
        mock_client.return_value = FakeClient()
        mock_config.return_value = type(
            "Config", (),
            {"id": 1, "kind": "qbittorrent", "category": "movies"},
        )()

        return grab_release(
            db_session, release, user=None,
            override=False, secret_box=secret_box,
        )


# ---------------------------------------------------------------------------
# Body detail lines
# ---------------------------------------------------------------------------


def test_grabbed_body_has_quality_indexer_release(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer)

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    body = jobs[0].payload["body"]
    assert "Title: Test Movie (2024)" in body
    assert "Quality: Web-DL-1080p" in body
    assert "Indexer: TestIndexer" in body
    assert "Release: Movie.Name.2024.1080p.WEB-DL.x264" in body
    # Order: Quality before Indexer before Release
    assert body.index("Quality:") < body.index("Indexer:") < body.index("Release:")


def test_grabbed_fields_list_quality_indexer(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer)

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert jobs[0].payload["event"] == "grabbed"
    # No group in the default name -> no Source field
    assert jobs[0].payload["fields"] == [
        ["Quality", "Web-DL-1080p"],
        ["Indexer", "TestIndexer"],
    ]


# ---------------------------------------------------------------------------
# Source field only when a group is parsed
# ---------------------------------------------------------------------------


def test_grabbed_source_field_when_bracket_group(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer, name="Movie.Name.2024.1080p.WEB-DL.x264 [GROUP]")

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert ["Source", "GROUP"] in jobs[0].payload["fields"]


def test_grabbed_source_field_when_trailing_group(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer, name="Movie.Name.2024.1080p.WEB-DL-GROUP")

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert ["Source", "GROUP"] in jobs[0].payload["fields"]


def test_grabbed_no_source_field_without_group(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer)

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    names = [pair[0] for pair in jobs[0].payload["fields"]]
    assert "Source" not in names


# ---------------------------------------------------------------------------
# Missing quality never prints "None"
# ---------------------------------------------------------------------------


def test_grabbed_omits_quality_line_when_quality_none(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer, quality=None)

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    body = jobs[0].payload["body"]
    assert "Quality:" not in body
    assert "None" not in body
    assert "Indexer: TestIndexer" in body
    assert "Release: Movie.Name.2024.1080p.WEB-DL.x264" in body
    names = [pair[0] for pair in jobs[0].payload["fields"]]
    assert "Quality" not in names


def test_grabbed_omits_quality_field_when_quality_empty(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer, quality="")

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    body = jobs[0].payload["body"]
    assert "Quality:" not in body
    assert "None" not in body
    names = [pair[0] for pair in jobs[0].payload["fields"]]
    assert "Quality" not in names


# ---------------------------------------------------------------------------
# Toggles and history
# ---------------------------------------------------------------------------


def test_channel_not_subscribed_to_grabbed_gets_no_job(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["imported"])  # subscribed to another event only

    rel = _add_release(db_session, title, indexer)
    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 0


def test_disabled_channel_gets_no_job(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"], enabled=False)

    rel = _add_release(db_session, title, indexer)
    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 0


def test_history_payload_unchanged(db_session, secret_box):
    title = _add_title(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer)

    _grab(db_session, secret_box, rel)

    event = db_session.query(HistoryEvent).filter_by(
        title_id=title.id, type="grabbed"
    ).one()
    assert event.payload["release_name"] == "Movie.Name.2024.1080p.WEB-DL.x264"
    assert event.payload["indexer_name"] == "TestIndexer"
    assert event.payload["quality"] == "Web-DL-1080p"
    assert event.payload["size_bytes"] == 2_000_000_000
    assert event.payload["accepted"] is True


# ---------------------------------------------------------------------------
# Label / user passthrough still works
# ---------------------------------------------------------------------------


def test_grabbed_series_keeps_episode_label(db_session, secret_box):
    series = Title(
        type=TitleType.SERIES,
        tmdb_id=5678,
        name="Test Series",
        year=2023,
        status=TitleStatus.APPROVED,
        monitored=True,
    )
    db_session.add(series)
    db_session.commit()
    db_session.refresh(series)

    season = Season(title_id=series.id, season_number=1)
    db_session.add(season)
    db_session.flush()

    ep = Episode(title_id=series.id, season_number=1, episode_number=2, name="Episode Two")
    db_session.add(ep)
    db_session.commit()
    db_session.refresh(ep)

    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(
        db_session, series, _add_indexer(db_session),
        name="Test.Series.S01E02.720p",
        quality="720p",
        episode_ids=[ep.id],
    )

    _grab(db_session, secret_box, rel)

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    body = jobs[0].payload["body"]
    assert "Episode: S01E02" in body
    assert "Quality: 720p" in body
    assert "Indexer: TestIndexer" in body
    assert "Release: Test.Series.S01E02.720p" in body


def test_grabbed_user_name_passthrough(db_session, secret_box):
    title = _add_title(db_session)
    user = _add_user(db_session)
    indexer = _add_indexer(db_session)
    _add_channel(db_session, events=["grabbed"])
    rel = _add_release(db_session, title, indexer)

    from all_togetharr.downloads.grab import grab_release

    with patch("all_togetharr.downloads.grab.fetch_release") as mock_fetch, \
         patch("all_togetharr.downloads.grab.build_client") as mock_client, \
         patch("all_togetharr.downloads.grab.get_client_config") as mock_config:
        mock_fetch.return_value = type("FetchedRelease", (), {"magnet": "magnet:?x"})
        mock_client.return_value = FakeClient()
        mock_config.return_value = type(
            "Config", (),
            {"id": 1, "kind": "qbittorrent", "category": "movies"},
        )()

        grab_release(
            db_session, rel, user=user,
            override=False, secret_box=secret_box,
        )

    jobs = _get_pending_jobs(db_session)
    assert len(jobs) == 1
    assert "User: testuser" in jobs[0].payload["body"]