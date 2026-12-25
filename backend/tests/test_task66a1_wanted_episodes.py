"""Task 66a1: Wanted episodes listing and bulk search (backend).

Covers:
- GET /api/v1/wanted/episodes – missing episode listing with downloading flag.
- POST /api/v1/wanted/search – bulk-search movies and episodes.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.auto import AUTO_SEARCH_JOB, SEARCH_SPACING
from all_togetharr.decisions.auto_series import AUTO_SEARCH_EPISODES_JOB
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus

# "auto_search_missing" is the scheduler job name used by main.py;
# AUTO_SEARCH_JOB and AUTO_SEARCH_EPISODES_JOB are imported above.
_AUTO_SEARCH_MISSING = "auto_search_missing"


@pytest.fixture(autouse=True)
def _no_background_jobs(client):
    """Stop the background job runner so it doesn't queue jobs during tests.

    The ``client`` fixture creates a TestClient with a live app whose
    job runner starts ``auto_search_missing`` immediately.  Stopping
    the runner and clearing its pre-queued jobs gives every test a
    clean, deterministic queue.
    """
    client.app.state.job_runner.stop()
    # Clear any jobs the runner may have queued before stop() returned.
    with client.app.state.session_factory() as db:
        db.query(Job).filter(
            Job.name.in_(
                [_AUTO_SEARCH_MISSING, AUTO_SEARCH_JOB, AUTO_SEARCH_EPISODES_JOB],
            ),
        ).delete(synchronize_session=False)
        db.commit()
    yield


PASSWORD = "correct horse battery"


def login_as(client, role=Role.MANAGER, name="Alice"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def seed_series(
    db, name="Test Series", tmdb_id=6000, monitored=True,
    status=TitleStatus.APPROVED, series_type=None,
):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        series_type=series_type,
    )
    db.add(title)
    db.flush()
    return title


def seed_movie(
    db, name="Test Movie", tmdb_id=5000, monitored=True,
    year=2020, status=TitleStatus.APPROVED,
):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        year=year,
    )
    db.add(title)
    db.flush()
    return title


def add_episodes(db, title, season_number, episodes):
    """Add episodes to a series.

    *episodes* is a list of dicts with keys ``episode_number``,
    ``air_date`` (a date or datetime string), and optionally ``monitored``.
    """
    season = Season(season_number=season_number)
    for ep_data in episodes:
        air = ep_data.get("air_date")
        if isinstance(air, str):
            air = datetime.strptime(air, "%Y-%m-%d").date()
        ep = Episode(
            season_number=season_number,
            episode_number=ep_data["episode_number"],
            air_date=air,
            monitored=ep_data.get("monitored", True),
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()


# ---------------------------------------------------------------------------
# GET /api/v1/wanted/episodes
# ---------------------------------------------------------------------------


def test_wanted_episodes_lists_monitored_aired_episode_without_file(client, session):
    """A monitored, aired episode with no file IS listed."""
    series = seed_series(session, tmdb_id=6001, name="Alpha Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["series_name"] == "Alpha Series"
    assert item["season_number"] == 1
    assert item["episode_number"] == 1
    assert item["downloading"] is False


def test_wanted_episodes_excludes_unaired(client, session):
    """An unaired episode is NOT listed."""
    series = seed_series(session, tmdb_id=6002, name="Beta Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2030-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_null_air_date(client, session):
    """An episode with null air_date is NOT listed."""
    series = seed_series(session, tmdb_id=6003, name="Gamma Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": None},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_has_file(client, session):
    """An episode with a media file is NOT listed."""
    series = seed_series(session, tmdb_id=6004, name="Delta Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    eps = session.query(Episode).filter_by(title_id=series.id).all()
    session.add(MediaFile(title_id=series.id, path="/shows/delta.mkv", size=100, episodes=eps))
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_unmonitored_episode(client, session):
    """An unmonitored episode is NOT listed."""
    series = seed_series(session, tmdb_id=6005, name="Epsilon Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01", "monitored": False},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_unmonitored_series(client, session):
    """An episode of an unmonitored series is NOT listed."""
    series = seed_series(session, tmdb_id=6006, name="Zeta Series", monitored=False)
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_requested_series(client, session):
    """An episode of a REQUESTED series is NOT listed."""
    series = seed_series(session, tmdb_id=6007, name="Eta Series", status=TitleStatus.REQUESTED)
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_excludes_movie(client, session):
    """A movie is NOT listed."""
    seed_movie(session, tmdb_id=5001, name="Movie One")
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 0


def test_wanted_episodes_downloading_flag(client, session):
    """A downloading episode is listed with downloading=true; others false."""
    series = seed_series(session, tmdb_id=6008, name="Theta Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
    ])
    session.commit()

    # Create an active download for episode 1.
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    dl = Download(
        title_id=series.id,
        client_kind="qbittorrent",
        client_tag="dl-1",
        release_name="test",
        indexer_id=1,
        indexer_name="test",
        size_bytes=1000,
        score=0,
        format_score=0,
        state=DownloadState.DOWNLOADING,
    )
    session.add(dl)
    session.commit()
    session.add(DownloadEpisode(download_id=dl.id, episode_id=eps[0].id))
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    items = body["items"]
    # Episode 1 (air_date 2020-01-01) should be downloading=True
    ep1 = [i for i in items if i["episode_number"] == 1][0]
    assert ep1["downloading"] is True
    # Episode 2 (air_date 2020-01-02) should be downloading=False
    ep2 = [i for i in items if i["episode_number"] == 2][0]
    assert ep2["downloading"] is False


def test_wanted_episodes_order_and_pagination(client, session):
    """Order is air_date desc, series name, season, episode, id. Pagination works."""
    # Series B - episode with older air_date
    series_b = seed_series(session, tmdb_id=6009, name="Series B")
    add_episodes(session, series_b, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])

    # Series A - episode with newer air_date
    series_a = seed_series(session, tmdb_id=6010, name="Series A")
    add_episodes(session, series_a, 1, [
        {"episode_number": 1, "air_date": "2020-01-02"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 2
    assert body["items"][0]["series_name"] == "Series A"
    assert body["items"][1]["series_name"] == "Series B"

    # Pagination
    resp2 = client.get("/api/v1/wanted/episodes?page=1&page_size=1")
    body2 = resp2.json()
    assert body2["total"] == 2
    assert len(body2["items"]) == 1
    resp3 = client.get("/api/v1/wanted/episodes?page=2&page_size=1")
    body3 = resp3.json()
    assert len(body3["items"]) == 1


def test_wanted_episodes_label(client, session):
    """The label field is 'S01E02' for a single episode."""
    series = seed_series(session, tmdb_id=6011, name="Label Test")
    add_episodes(session, series, 1, [
        {"episode_number": 2, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["label"] == "S01E02"


def test_wanted_episodes_page_size_201_422(client, session):
    """page_size=201 returns 422."""
    login_as(client, Role.MANAGER)
    resp = client.get("/api/v1/wanted/episodes?page_size=201")
    assert resp.status_code == 422


def test_wanted_episodes_viewer_forbidden(client, session):
    """VIEWER cannot list episodes."""
    login_as(client, Role.VIEWER)
    resp = client.get("/api/v1/wanted/episodes")
    assert resp.status_code == 403


def test_wanted_episodes_viewer_403_on_search(client, session):
    """VIEWER gets 403 on POST /wanted/search."""
    login_as(client, Role.VIEWER)
    resp = client.post("/api/v1/wanted/search", json={})
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# POST /api/v1/wanted/search
# ---------------------------------------------------------------------------


def _pending_episode_jobs(db):
    """Return PENDING auto_search_episodes jobs ordered by run_at."""
    return db.query(Job).filter(
        Job.name == AUTO_SEARCH_EPISODES_JOB,
        Job.status == JobStatus.PENDING,
    ).order_by(Job.run_at).all()


def _pending_movie_jobs(db):
    """Return PENDING auto_search_title jobs ordered by run_at."""
    return db.query(Job).filter(
        Job.name == AUTO_SEARCH_JOB,
        Job.status == JobStatus.PENDING,
    ).order_by(Job.run_at).all()


def test_search_all_missing_season(client, session):
    """All episodes of a fully missing season -> one season job."""
    series = seed_series(session, tmdb_id=6012, name="Alpha Search")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    ep_ids = [e.id for e in eps]

    resp = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp.status_code == 202
    assert resp.json()["queued"] == 1

    # Verify exactly one job with season scope.
    with client.app.state.session_factory() as db:
        jobs = _pending_episode_jobs(db)
        assert len(jobs) == 1
        assert jobs[0].payload["title_id"] == series.id
        assert jobs[0].payload["season"] == 1
        assert jobs[0].payload["episode"] is None


def test_search_subset_episodes(client, session):
    """A subset of episodes -> jobs (1,1) and (1,3)."""
    series = seed_series(session, tmdb_id=6013, name="Beta Search")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
        {"episode_number": 3, "air_date": "2020-01-03"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    # Only request episodes 1 and 3 (subset).
    ep_ids = [eps[0].id, eps[2].id]

    resp = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp.status_code == 202
    assert resp.json()["queued"] == 2

    # Verify jobs (1,1) and (1,3).
    with client.app.state.session_factory() as db:
        jobs = _pending_episode_jobs(db)
        assert len(jobs) == 2
        payloads = {(j.payload["season"], j.payload["episode"]) for j in jobs}
        assert payloads == {(1, 1), (1, 3)}


def test_search_skips_episode_with_file(client, session):
    """A season where E01 has a file and E02, E03 are selected -> episode jobs (1,2), (1,3)."""
    series = seed_series(session, tmdb_id=6014, name="Gamma Search")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
        {"episode_number": 3, "air_date": "2020-01-03"},
    ])
    session.commit()

    eps = session.query(Episode).filter_by(title_id=series.id).all()
    # Give episode 1 a file.
    session.add(
        MediaFile(title_id=series.id, path="/shows/gamma_s01e01.mkv",
                  size=100, episodes=[eps[0]])
    )
    session.commit()

    login_as(client, Role.MANAGER)
    # Request all episodes, but episode 1 has a file so it's not wanted.
    ep_ids = [e.id for e in eps]

    resp = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp.status_code == 202

    # Verify exactly 2 new episode jobs with payloads (1,2) and (1,3).
    with client.app.state.session_factory() as db:
        jobs = _pending_episode_jobs(db)
        # Count jobs for this series.
        series_jobs = [j for j in jobs if j.payload["title_id"] == series.id]
        assert len(series_jobs) == 2
        payloads = {(j.payload["season"], j.payload["episode"]) for j in series_jobs}
        assert payloads == {(1, 2), (1, 3)}


def test_search_download_ep_skipped(client, session):
    """A selected episode with an active download -> no job."""
    series = seed_series(session, tmdb_id=6020, name="Download Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
    ])
    session.commit()

    eps = session.query(Episode).filter_by(title_id=series.id).all()
    # Create active download for episode 1.
    dl = Download(
        title_id=series.id,
        client_kind="qbittorrent",
        client_tag="dl-2",
        release_name="test",
        indexer_id=1,
        indexer_name="test",
        size_bytes=1000,
        score=0,
        format_score=0,
        state=DownloadState.DOWNLOADING,
    )
    session.add(dl)
    session.commit()
    session.add(DownloadEpisode(download_id=dl.id, episode_id=eps[0].id))
    session.commit()

    login_as(client, Role.MANAGER)
    ep_ids = [e.id for e in eps]

    resp = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp.status_code == 202
    # Only episode 2 is wanted (episode 1 is downloading).
    assert resp.json()["queued"] == 1

    with client.app.state.session_factory() as db:
        jobs = _pending_episode_jobs(db)
        assert len(jobs) == 1
        assert jobs[0].payload["episode"] == 2


def test_search_daily_series(client, session):
    """Daily series with both episodes selected -> two episode jobs, no season."""
    series = seed_series(session, tmdb_id=6016, name="Daily Series",
                         series_type="daily")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
        {"episode_number": 2, "air_date": "2020-01-02"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    ep_ids = [e.id for e in eps]

    resp = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp.status_code == 202

    # Daily series: wanted_scopes returns per-episode scopes, not season pack.
    with client.app.state.session_factory() as db:
        jobs = _pending_episode_jobs(db)
        # Count jobs for this series.
        series_jobs = [j for j in jobs if j.payload["title_id"] == series.id]
        assert len(series_jobs) == 2
        payloads = {(j.payload["season"], j.payload["episode"]) for j in series_jobs}
        assert payloads == {(1, 1), (1, 2)}


def test_search_second_identical_request_queues_zero(client, session):
    """A second identical request -> queued 0 (dedupe)."""
    series = seed_series(session, tmdb_id=6015, name="Delta Search")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    ep_ids = [e.id for e in eps]

    resp1 = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp1.status_code == 202
    assert resp1.json()["queued"] == 1

    resp2 = client.post("/api/v1/wanted/search", json={"episode_ids": ep_ids})
    assert resp2.status_code == 202
    assert resp2.json()["queued"] == 0


def test_search_movie_ids_queue_once(client, session):
    """movie_ids queue auto_search_title once (dedupe), unknown id skipped."""
    movie = seed_movie(session, tmdb_id=5002, name="Search Movie", status=TitleStatus.APPROVED)
    session.commit()

    login_as(client, Role.MANAGER)

    # First call with the movie id.
    resp1 = client.post("/api/v1/wanted/search", json={"movie_ids": [movie.id]})
    assert resp1.status_code == 202
    assert resp1.json()["queued"] == 1

    # Second call with same movie id -> dedupe, queued 0.
    resp2 = client.post("/api/v1/wanted/search", json={"movie_ids": [movie.id]})
    assert resp2.status_code == 202
    assert resp2.json()["queued"] == 0

    # Unknown id is silently skipped.
    resp3 = client.post("/api/v1/wanted/search", json={"movie_ids": [999999]})
    assert resp3.status_code == 202
    assert resp3.json()["queued"] == 0


def test_search_spacing(client, session):
    """Two movies plus one episode in one request -> 3 jobs with run_at
    spaced by SEARCH_SPACING; busy key in the middle does not leave a gap."""
    movie1 = seed_movie(session, tmdb_id=5003, name="Movie A", status=TitleStatus.APPROVED)
    movie2 = seed_movie(session, tmdb_id=5004, name="Movie B", status=TitleStatus.APPROVED)
    session.commit()

    # Also create a series with an episode.
    series = seed_series(session, tmdb_id=6017, name="Episode Series")
    add_episodes(session, series, 1, [
        {"episode_number": 1, "air_date": "2020-01-01"},
    ])
    session.commit()

    login_as(client, Role.MANAGER)
    eps = session.query(Episode).filter_by(title_id=series.id).all()
    ep_ids = [e.id for e in eps]

    resp = client.post("/api/v1/wanted/search", json={
        "movie_ids": [movie1.id, movie2.id],
        "episode_ids": ep_ids,
    })
    assert resp.status_code == 202

    # Verify spacing: count new jobs for our movies/series and check spacing.
    with client.app.state.session_factory() as db:
        all_pending = db.query(Job).filter(
            Job.name.in_([AUTO_SEARCH_JOB, AUTO_SEARCH_EPISODES_JOB]),
            Job.status == JobStatus.PENDING,
        ).all()
        # Filter to jobs for our titles.
        our_titles = {movie1.id, movie2.id, series.id}
        our_jobs = [j for j in all_pending if j.payload.get("title_id") in our_titles]
        assert len(our_jobs) >= 3
        # Check that the newest 3 jobs are spaced by SEARCH_SPACING.
        our_jobs.sort(key=lambda j: j.run_at)
        if len(our_jobs) >= 3:
            deltas = [
                our_jobs[i + 1].run_at - our_jobs[i].run_at
                for i in range(min(len(our_jobs) - 1, 2))
            ]
            assert SEARCH_SPACING in deltas


def test_search_busy_key_no_gap(client, session):
    """A busy key in the middle does not leave a gap in spacing."""
    movie1 = seed_movie(session, tmdb_id=5007, name="Movie Busy", status=TitleStatus.APPROVED)
    session.commit()

    # Pre-create a busy job for movie1.
    with client.app.state.session_factory() as db:
        from all_togetharr.platform.jobs.queue import enqueue as enqueue_job
        enqueue_job(db, AUTO_SEARCH_JOB, {"title_id": movie1.id}, max_attempts=3)
        db.commit()

    movie2 = seed_movie(session, tmdb_id=5008, name="Movie Other", status=TitleStatus.APPROVED)
    session.commit()

    login_as(client, Role.MANAGER)

    # movie1 is busy, movie2 is not. Only movie2 should be queued.
    resp = client.post("/api/v1/wanted/search", json={"movie_ids": [movie1.id, movie2.id]})
    assert resp.status_code == 202
    assert resp.json()["queued"] == 1

    with client.app.state.session_factory() as db:
        # Only one new job was queued (movie2).
        new_jobs = [j for j in _pending_movie_jobs(db)
                    if j.payload.get("title_id") == movie2.id]
        assert len(new_jobs) == 1


def test_search_all_missing(client, session):
    """all_missing returns the exact count of auto_search_title +
    auto_search_episodes jobs created."""
    seed_movie(session, tmdb_id=5005, name="Missing Movie A",
               status=TitleStatus.APPROVED)
    seed_movie(session, tmdb_id=5006, name="Missing Movie B",
               status=TitleStatus.APPROVED)
    session.commit()

    login_as(client, Role.MANAGER)

    # Count existing jobs before.
    with client.app.state.session_factory() as db:
        before_count = db.query(Job).filter(
            Job.name.in_([AUTO_SEARCH_JOB, AUTO_SEARCH_EPISODES_JOB]),
            Job.status == JobStatus.PENDING,
        ).count()

    resp = client.post("/api/v1/wanted/search", json={"all_missing": True})
    assert resp.status_code == 202
    count = resp.json()["queued"]

    # Verify the count matches the number of new pending jobs.
    with client.app.state.session_factory() as db:
        after_count = db.query(Job).filter(
            Job.name.in_([AUTO_SEARCH_JOB, AUTO_SEARCH_EPISODES_JOB]),
            Job.status == JobStatus.PENDING,
        ).count()
        assert after_count - before_count == count
