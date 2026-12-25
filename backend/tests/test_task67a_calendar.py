"""Comprehensive tests for the calendar API.

Covers:
- Episode listing with label, episode name, title name
- Out-of-range episodes excluded, boundaries included
- Movie with multiple release dates in range
- All statuses: downloaded, downloading, unaired, missing
- Unmonitored filtering (absent by default, present with ?unmonitored=true)
- Unmonitored episode with file absent by default
- Unmonitored movie with file absent by default
- REQUESTED title never listed
- Sort order: series by name then label, movie kinds ordered
- jellyfin_url when media server enabled, null when not
- Validation: end < start, 63-day range, missing start, 62-day OK
- Auth: 401 when logged out, VIEWER gets 200
- Every item has exactly the documented key set
"""

from __future__ import annotations

from datetime import date

from all_togetharr.catalog.calendar import calendar_items
from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.downloads.models import Download, DownloadEpisode
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
ITEM_KEYS = {
    "type", "date", "title_id", "title_name", "year",
    "episode_id", "season_number", "episode_number",
    "label", "episode_name", "kind", "status", "jellyfin_url",
}


def _login(client, role=Role.VIEWER, name="Alice"):
    """Create a user and log in, leaving a session cookie on *client*."""
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})


def _make_series(session, tmdb_id=6000, monitored=True,
                 status=TitleStatus.APPROVED, year=2020, name="Test Series"):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        year=year,
    )
    session.add(title)
    session.flush()
    return title


def _make_movie(session, tmdb_id=5000, monitored=True,
                status=TitleStatus.APPROVED, year=2020, name="Test Movie",
                in_cinemas=None, digital_release=None, physical_release=None):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
        year=year,
        in_cinemas_at=in_cinemas,
        digital_release_at=digital_release,
        physical_release_at=physical_release,
    )
    session.add(title)
    session.flush()
    return title


# ---------------------------------------------------------------------------
# Episode basic listing
# ---------------------------------------------------------------------------


def test_episode_in_range_listed(client, session):
    """An episode with air_date in range is listed with label, name, title."""
    series = _make_series(session, tmdb_id=6001)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=2,
        air_date=date(2025, 6, 10),
        monitored=True,
        name="The Episode",
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) == 1
    item = body["items"][0]
    assert item["type"] == "episode"
    assert item["date"] == "2025-06-10"
    assert item["title_name"] == "Test Series"
    assert item["label"] == "S01E02"
    assert item["episode_name"] == "The Episode"
    assert item["episode_id"] == ep.id
    assert item["status"] == "missing"


def test_episode_out_of_range_not_listed(client, session):
    """An episode with air_date outside the range is not listed."""
    series = _make_series(session, tmdb_id=6002)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 7, 1),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0


def test_episode_boundaries_included(client, session):
    """Episodes on start and end boundary days are included."""
    series = _make_series(session, tmdb_id=6003)
    season = Season(title_id=series.id, season_number=1)
    ep1 = Episode(
        episode_number=1,
        air_date=date(2025, 6, 1),
        monitored=True,
        name="Start",
        title_id=series.id,
        season_number=1,
    )
    ep2 = Episode(
        episode_number=2,
        air_date=date(2025, 6, 30),
        monitored=True,
        name="End",
        title_id=series.id,
        season_number=1,
    )
    season.episodes.extend([ep1, ep2])
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    dates = {i["date"] for i in items}
    assert "2025-06-01" in dates
    assert "2025-06-30" in dates


# ---------------------------------------------------------------------------
# Movie with multiple release dates
# ---------------------------------------------------------------------------


def test_movie_two_dates_in_range_two_items(client, session):
    """A movie with cinemas and digital dates in range gives two items."""
    _make_movie(session, tmdb_id=5001,
                in_cinemas=date(2025, 6, 10),
                digital_release=date(2025, 6, 20))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    kinds = {i["kind"] for i in items}
    assert "cinemas" in kinds
    assert "digital" in kinds
    assert all(i["kind"] != "physical" for i in items)


def test_movie_physical_date_out_of_range_excluded(client, session):
    """A physical release date outside the range is not listed."""
    _make_movie(session, tmdb_id=5002,
                in_cinemas=date(2025, 6, 10),
                physical_release=date(2025, 8, 1))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["kind"] == "cinemas"


# ---------------------------------------------------------------------------
# Status: downloaded
# ---------------------------------------------------------------------------


def test_episode_downloaded(client, session):
    """An episode with a file shows status downloaded."""
    series = _make_series(session, tmdb_id=6004)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "downloaded"


def test_movie_downloaded(client, session):
    """A movie with at least one file shows status downloaded."""
    movie = _make_movie(session, tmdb_id=5003,
                        in_cinemas=date(2025, 6, 10))
    session.add(MediaFile(title_id=movie.id, path="/movies/movie.mkv", size=2000))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "downloaded"


# ---------------------------------------------------------------------------
# Status: downloading
# ---------------------------------------------------------------------------


def test_episode_downloading(client, session):
    """An episode with an active download shows status downloading."""
    series = _make_series(session, tmdb_id=6005)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.flush()

    dl = Download(title_id=series.id, client_kind="qbittorrent",
                  client_tag="test", indexer_id=1, indexer_name="test",
                  release_name="test", release_guid="test",
                  size_bytes=1000000,
                  state="downloading")
    session.add(dl)
    session.flush()
    session.add(DownloadEpisode(download_id=dl.id, episode_id=ep.id))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "downloading"


def test_movie_downloading(client, session):
    """A movie with an active download shows status downloading."""
    movie = _make_movie(session, tmdb_id=5004,
                        in_cinemas=date(2025, 6, 10))
    session.flush()

    dl = Download(title_id=movie.id, client_kind="qbittorrent",
                  client_tag="test2", indexer_id=1, indexer_name="test",
                  release_name="test", release_guid="test",
                  size_bytes=1000000,
                  state="downloading")
    session.add(dl)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "downloading"


# ---------------------------------------------------------------------------
# Status: unaired
# ---------------------------------------------------------------------------


def test_episode_unaired(client, session):
    """An episode with air_date after today shows unaired."""
    from datetime import timedelta

    future = date.today() + timedelta(days=14)
    series = _make_series(session, tmdb_id=6006)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=future,
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get(
        "/api/v1/calendar?start="
        f"{(future - timedelta(days=7)).isoformat()}&end="
        f"{(future + timedelta(days=7)).isoformat()}"
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "unaired"


def test_movie_unaired(client, session):
    """A movie whose dates are all after today shows unaired."""
    from datetime import timedelta

    future = date.today() + timedelta(days=14)
    _make_movie(session, tmdb_id=5005,
                in_cinemas=future)
    session.commit()

    _login(client)
    resp = client.get(
        "/api/v1/calendar?start="
        f"{(future - timedelta(days=7)).isoformat()}&end="
        f"{(future + timedelta(days=7)).isoformat()}"
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "unaired"


def test_movie_mixed_dates_cinemas_missing_digital_unaired(client, session):
    """A movie with cinemas past and digital future: cinemas=missing, digital=unaired.

    Dates are built relative to today so the test cannot go stale as the
    clock advances past a hard-coded month (the route caps the window at
    62 days, hence -30/+30).
    """
    from datetime import timedelta

    today = date.today()
    cinemas = today - timedelta(days=30)
    digital = today + timedelta(days=30)
    _make_movie(session, tmdb_id=5020,
                in_cinemas=cinemas,
                digital_release=digital)
    session.commit()

    _login(client)
    resp = client.get(
        f"/api/v1/calendar?start={cinemas.isoformat()}&end={digital.isoformat()}"
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["cinemas"]["status"] == "missing"
    assert by_kind["digital"]["status"] == "unaired"


# ---------------------------------------------------------------------------
# Status: missing
# ---------------------------------------------------------------------------


def test_episode_missing(client, session):
    """An aired episode with no file shows missing."""
    series = _make_series(session, tmdb_id=6007)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "missing"


# ---------------------------------------------------------------------------
# Unmonitored filtering
# ---------------------------------------------------------------------------


def test_unmonitored_episode_absent_by_default(client, session):
    """An unmonitored episode is absent when unmonitored=false (default)."""
    series = _make_series(session, tmdb_id=6008)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=False,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0


def test_unmonitored_episode_present_when_flag(client, session):
    """An unmonitored episode appears with status unmonitored when ?unmonitored=true."""
    series = _make_series(session, tmdb_id=6009)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=False,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30&unmonitored=true")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "unmonitored"


def test_unmonitored_movie_absent_by_default(client, session):
    """An unmonitored movie is absent when unmonitored=false (default)."""
    _make_movie(session, tmdb_id=5006, monitored=False,
                in_cinemas=date(2025, 6, 10))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0


def test_unmonitored_movie_present_when_flag(client, session):
    """An unmonitored movie appears with status unmonitored when ?unmonitored=true."""
    _make_movie(session, tmdb_id=5007, monitored=False,
                in_cinemas=date(2025, 6, 10))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30&unmonitored=true")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "unmonitored"


def test_unmonitored_episode_with_file_absent_by_default(client, session):
    """An unmonitored episode with a file is absent when unmonitored=false."""
    series = _make_series(session, tmdb_id=6010)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=False,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0


def test_unmonitored_movie_with_file_absent_by_default(client, session):
    """An unmonitored movie with a file is absent when unmonitored=false."""
    movie = _make_movie(session, tmdb_id=5010, monitored=False,
                        in_cinemas=date(2025, 6, 10))
    session.add(MediaFile(title_id=movie.id, path="/movies/movie.mkv", size=2000))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0


def test_unmonitored_episode_with_file_shows_downloaded(client, session):
    """An unmonitored episode with a file shows downloaded when included."""
    series = _make_series(session, tmdb_id=6011)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=False,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30&unmonitored=true")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["status"] == "downloaded"


# ---------------------------------------------------------------------------
# REQUESTED title never listed
# ---------------------------------------------------------------------------


def test_requested_title_never_listed(client, session):
    """A title with REQUESTED status is never listed."""
    series = _make_series(session, tmdb_id=6012, status=TitleStatus.REQUESTED)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 0

    resp2 = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30&unmonitored=true")
    assert resp2.status_code == 200
    assert len(resp2.json()["items"]) == 0


# ---------------------------------------------------------------------------
# Sort order
# ---------------------------------------------------------------------------


def test_sort_two_series_same_day(client, session):
    """Two series on the same day sorted by name case-insensitively, then label."""
    series_zulu = _make_series(session, tmdb_id=6013, name="Zulu Series")
    season_z = Season(title_id=series_zulu.id, season_number=1)
    ep_z = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series_zulu.id,
        season_number=1,
    )
    season_z.episodes.append(ep_z)
    series_zulu.seasons.append(season_z)

    series_alpha = _make_series(session, tmdb_id=6014, name="Alpha Series")
    season_a = Season(title_id=series_alpha.id, season_number=1)
    ep_a = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series_alpha.id,
        season_number=1,
    )
    season_a.episodes.append(ep_a)
    series_alpha.seasons.append(season_a)

    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 2
    assert items[0]["title_name"] == "Alpha Series"
    assert items[1]["title_name"] == "Zulu Series"


def test_sort_same_series_different_labels(client, session):
    """Episodes from the same series sorted by season then episode number."""
    series = _make_series(session, tmdb_id=6015, name="Test Series")
    season = Season(title_id=series.id, season_number=1)
    ep3 = Episode(
        episode_number=3,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep1 = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep2 = Episode(
        episode_number=2,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.extend([ep3, ep1, ep2])
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 3
    assert items[0]["episode_number"] == 1
    assert items[1]["episode_number"] == 2
    assert items[2]["episode_number"] == 3


def test_sort_movie_kinds_ordered(client, session):
    """Movie kinds ordered: cinemas < digital < physical."""
    _make_movie(session, tmdb_id=5008,
                in_cinemas=date(2025, 6, 10),
                digital_release=date(2025, 6, 10),
                physical_release=date(2025, 6, 10))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 3
    assert items[0]["kind"] == "cinemas"
    assert items[1]["kind"] == "digital"
    assert items[2]["kind"] == "physical"


# ---------------------------------------------------------------------------
# jellyfin_url
# ---------------------------------------------------------------------------


def test_jellyfin_url_set_for_episode(client, session):
    """jellyfin_url is set when a media server is enabled and file has item id."""
    series = _make_series(session, tmdb_id=6016)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000,
                   jellyfin_item_id="jf-12345")
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    ms = MediaServerModel(kind="jellyfin", base_url="http://jellyfin.local",
                          api_key_encrypted="fake", enabled=True, public_url="http://jellyfin.local")
    with client.app.state.session_factory() as db_s:
        db_s.add(ms)
        db_s.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["jellyfin_url"] == "http://jellyfin.local/web/#/details?id=jf-12345"


def test_jellyfin_url_null_when_no_media_server(client, session):
    """jellyfin_url is null when no media server is configured."""
    series = _make_series(session, tmdb_id=6017)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000,
                   jellyfin_item_id="jf-12345")
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["jellyfin_url"] is None


def test_jellyfin_url_null_when_media_server_disabled(client, session):
    """jellyfin_url is null when media server is disabled."""
    series = _make_series(session, tmdb_id=6018)
    season = Season(title_id=series.id, season_number=1)
    mf = MediaFile(title_id=series.id, path="/shows/series/s01e01.mkv", size=1000,
                   jellyfin_item_id="jf-12345")
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    ep.file = mf
    season.episodes.append(ep)
    series.seasons.append(season)
    session.commit()

    ms = MediaServerModel(kind="jellyfin", base_url="http://jellyfin.local",
                          api_key_encrypted="fake", enabled=False, public_url="http://jellyfin.local")
    with client.app.state.session_factory() as db_s:
        db_s.add(ms)
        db_s.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["jellyfin_url"] is None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_422_end_before_start(client, session):
    """end < start returns 422."""
    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-30&end=2025-06-01")
    assert resp.status_code == 422


def test_422_range_too_large(client, session):
    """63-day range returns 422."""
    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-08-02")
    assert resp.status_code == 422


def test_422_missing_start(client, session):
    """Missing start parameter returns 422."""
    _login(client)
    resp = client.get("/api/v1/calendar?end=2025-06-30")
    assert resp.status_code == 422


def test_200_exactly_62_days(client, session):
    """Exactly 62-day range returns 200."""
    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-07-31")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------


def test_401_when_logged_out(client, session):
    """Unauthenticated request returns 401."""
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 401


def test_viewer_gets_200(client, session):
    """VIEWER role gets 200."""
    _login(client, role=Role.VIEWER)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200


def test_manager_gets_200(client, session):
    """MANAGER role gets 200."""
    _login(client, role=Role.MANAGER)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Every item has exactly the documented key set
# ---------------------------------------------------------------------------


def test_every_item_has_exactly_documented_keys(client, session):
    """Every item in the response has exactly the documented key set."""
    series = _make_series(session, tmdb_id=6019)
    season = Season(title_id=series.id, season_number=1)
    ep = Episode(
        episode_number=1,
        air_date=date(2025, 6, 10),
        monitored=True,
        title_id=series.id,
        season_number=1,
    )
    season.episodes.append(ep)
    series.seasons.append(season)

    _make_movie(session, tmdb_id=5009,
                in_cinemas=date(2025, 6, 15))
    session.commit()

    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    for item in resp.json()["items"]:
        extra = set(item.keys()) - ITEM_KEYS
        missing = ITEM_KEYS - set(item.keys())
        assert not extra and not missing, (
            f"Unexpected keys: {extra} extra, {missing} missing"
        )


def test_response_has_start_end_items(client, session):
    """Top-level response has start, end, items keys."""
    _login(client)
    resp = client.get("/api/v1/calendar?start=2025-06-01&end=2025-06-30")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"start", "end", "items"}
    assert body["start"] == "2025-06-01"
    assert body["end"] == "2025-06-30"


# ---------------------------------------------------------------------------
# Direct calendar_items with fixed today
# ---------------------------------------------------------------------------


def test_movie_today_arg_affects_unaired(session):
    """calendar_items(today=…) controls movie unaired/missing per-item."""
    _make_movie(
        session, tmdb_id=5099,
        in_cinemas=date(2030, 6, 1),
        digital_release=date(2030, 6, 20),
    )
    session.commit()

    today = date(2030, 6, 15)
    items = calendar_items(
        session,
        start=date(2030, 6, 1),
        end=date(2030, 6, 30),
        today=today,
    )
    by_kind = {i["kind"]: i for i in items}
    assert by_kind["cinemas"]["status"] == "missing"
    assert by_kind["digital"]["status"] == "unaired"
