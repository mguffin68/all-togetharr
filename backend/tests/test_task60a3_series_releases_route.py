"""Task 60a3: series releases route with season/episode params and grab guard."""

from datetime import UTC, date, datetime

import pytest
from sqlalchemy import select

from all_togetharr.catalog.models import Episode, Season, Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.models import Download
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def seed_series(db, name="Breaking Bad", year=2008, **extra):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        imdb_id="tt0903747",
        tvdb_id=81189,
        name=name,
        year=year,
        series_type="standard",
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_movie(db, name="The Matrix", year=1999, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        imdb_id="tt0133093",
        name=name,
        year=year,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_episodes(db, title, season_number, episode_numbers, air_dates):
    season = Season(season_number=season_number)
    for ep_no, air_date in zip(episode_numbers, air_dates, strict=False):
        ep = Episode(
            season_number=season_number,
            episode_number=ep_no,
            air_date=air_date,
            monitored=True,
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()
    return season


def seed_release(db, title, name, episode_ids=None, season_pack=False,
                 search_season=None, search_episode=None, accepted=True,
                 size_bytes=1073741824, magnet_url="magnet:?fake"):
    now = datetime.now(UTC)
    row = Release(
        title_id=title.id,
        indexer_id=1,
        indexer_name="TestIndexer",
        guid=f"guid-{name}",
        name=name,
        size_bytes=size_bytes,
        seeders=10,
        peers=5,
        accepted=accepted,
        score=50,
        format_score=10,
        matched_formats=[],
        rejections=[],
        searched_at=now,
        search_season=search_season,
        search_episode=search_episode,
        episode_ids=episode_ids,
        season_pack=season_pack,
        magnet_url=magnet_url,
        download_url_encrypted=None,
    )
    db.add(row)
    db.flush()
    return row


# ------------------------------------------------------------------
# Series search with season=1&episode=1
# ------------------------------------------------------------------


def test_series_episode_search_returns_releases_with_episode_ids(admin, session):
    """Series with season=1&episode=1 returns 200 with releases carrying
    search_season 1, search_episode 1 and episode_ids."""
    title = seed_series(session, name="Breaking Bad", year=2008)
    seed_episodes(session, title, 1, [1, 2, 3], [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
    ])
    seed_release(
        session, title, "Breaking Bad S01E01 Pilot 1080p",
        episode_ids=[1], search_season=1, search_episode=1,
    )
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/releases?season=1&episode=1")

    assert response.status_code == 200
    body = response.json()
    assert body["cached"] is True
    assert body["title_id"] == title.id
    releases = body["releases"]
    assert len(releases) == 1
    r = releases[0]
    assert r["search_season"] == 1
    assert r["search_episode"] == 1
    assert r["episode_ids"] == [1]


# ------------------------------------------------------------------
# Season-only search returns season_pack
# ------------------------------------------------------------------


def test_series_season_only_returns_season_pack(admin, session):
    """Season-only search returns a row with season_pack true."""
    title = seed_series(session, name="Breaking Bad", year=2008)
    seed_episodes(session, title, 1, [1, 2, 3], [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
    ])
    seed_release(
        session, title, "Breaking Bad S01 2160p",
        season_pack=True, search_season=1,
    )
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/releases?season=1")

    assert response.status_code == 200
    body = response.json()
    releases = body["releases"]
    assert len(releases) == 1
    assert releases[0]["season_pack"] is True
    assert releases[0]["search_season"] == 1


# ------------------------------------------------------------------
# Episode without season -> 422
# ------------------------------------------------------------------


def test_series_episode_without_season_returns_422(admin, session):
    """Episode without season -> 422."""
    title = seed_series(session, name="Breaking Bad", year=2008)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/releases?episode=1")

    assert response.status_code == 422
    assert response.json()["detail"] == "season is required for series"


# ------------------------------------------------------------------
# Movie with season -> 422
# ------------------------------------------------------------------


def test_movie_with_season_returns_422(admin, session):
    """Movie with season -> 422."""
    title = seed_movie(session, name="The Matrix", year=1999)
    session.commit()

    response = admin.get(f"/api/v1/titles/{title.id}/releases?season=1")

    assert response.status_code == 422
    assert response.json()["detail"] == "season and episode only apply to series"


# ------------------------------------------------------------------
# Viewer -> 403
# ------------------------------------------------------------------


def test_series_releases_viewer_gets_403(client, session):
    """Viewer -> 403."""
    login_as(client, Role.VIEWER)
    title = seed_series(session, name="Breaking Bad", year=2008)
    session.commit()

    response = client.get(f"/api/v1/titles/{title.id}/releases?season=1")

    assert response.status_code == 403


# ------------------------------------------------------------------
# Grabbing a series release -> 201 with linked download_episodes
# ------------------------------------------------------------------


def test_grab_series_release_creates_linked_download(client, session):
    """Grab a S01E01 series release through the route -> 201,
    one Download with a download_episodes row for E01."""
    login_as(client, Role.ADMIN)
    title = seed_series(session, name="Breaking Bad", year=2008)
    title.status = TitleStatus.SEARCHING
    session.flush()
    seed_episodes(session, title, 1, [1, 2, 3], [
        date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3),
    ])
    # Get the actual episode ID for E01
    ep_id = session.query(Episode.id).filter(
        Episode.title_id == title.id,
        Episode.episode_number == 1,
    ).first()[0]
    rel = seed_release(
        session, title, "Breaking Bad S01E01 Pilot 1080p",
        episode_ids=[ep_id], search_season=1, search_episode=1,
    )
    # Seed indexer and client config
    idx = __import__("all_togetharr.indexers.models", fromlist=["Indexer"]).Indexer(
        name="TestIndexer",
        base_url="https://indexer.example.com",
        api_key_encrypted=client.app.state.secret_box.encrypt("api-key"),
        categories=[5000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    session.refresh(idx)
    # Update the release to use the actual indexer ID
    rel.indexer_id = idx.id
    session.flush()
    from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
    cc = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=client.app.state.secret_box.encrypt("qbpass"),
        category="all-togetharr",
        enabled=True,
    )
    session.add(cc)
    session.commit()

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    from all_togetharr.downloads.fetch import FetchedRelease
    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher
    client.app.dependency_overrides[get_download_client_factory] = lambda: MockClient
    client.app.dependency_overrides[get_release_fetcher] = (
        lambda: lambda u: FetchedRelease(magnet="magnet:?fake")
    )

    response = client.post(f"/api/v1/releases/{rel.id}/grab")
    client.app.dependency_overrides.clear()

    assert response.status_code == 201
    body = response.json()
    assert body["title_id"] == title.id
    assert body["state"] == "queued"

    # Verify DB state: one Download with one download_episodes row
    with client.app.state.session_factory() as db_session:
        from all_togetharr.downloads.models import DownloadEpisode
        downloads = db_session.execute(
            select(Download).where(Download.title_id == title.id)
        ).scalars().all()
        assert len(downloads) == 1
        dl = downloads[0]
        assert dl.season_pack is False
        deps = db_session.execute(
            select(Episode).join(
                DownloadEpisode,
                Episode.id == DownloadEpisode.episode_id,
            ).where(DownloadEpisode.download_id == dl.id)
        ).scalars().all()
        assert len(deps) == 1
        assert deps[0].episode_number == 1
