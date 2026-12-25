"""Task 63a: Jellyfin episodes — item ids, watched state, play links."""

import json
from datetime import date

import httpx
import pytest
from alembic import command
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Episode, MediaFile, Season, Title, TitleStatus, TitleType
from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.sync import sync_media_server
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox

BASE_URL = "http://jellyfin.example.com"
PUBLIC_URL = "https://jellyfin.example.com"
PASSWORD = "correct horse battery"
API_KEY = "jellyfin-api-key-abcde"

MOVIE_ID = "movie-item-001"
EP1_ID = "ep-item-001"
EP2_ID = "ep-item-002"
EP3_ID = "ep-item-003"

MIKE_ID = "mike-user-id"
ANNA_ID = "anna-user-id"

APP_MOVIES = "/movies"
APP_SERIES = "/series/breaking-bad"
JELLYFIN_MOVIES = "/data/media/movies"
JELLYFIN_SERIES = "/data/media/series/Breaking Bad"


def load_fixture(name):
    with open(name) as f:
        return json.load(f)


def make_transport(*, fail_episodes=False):
    movie_response = {
        "Items": [
            {
                "Id": MOVIE_ID,
                "Name": "E2E Movie",
                "Path": f"{JELLYFIN_MOVIES}/E2E Movie (2020).mkv",
                "Type": "Movie",
            }
        ],
        "TotalRecordCount": 1,
        "StartIndex": 0,
    }
    episodes_response = {
        "Items": [
            {
                "Id": EP1_ID,
                "Name": "Episode 1",
                "Path": f"{JELLYFIN_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv",
                "Type": "Episode",
            },
            {
                "Id": EP2_ID,
                "Name": "Episode 2",
                "Path": f"{JELLYFIN_SERIES}/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv",
                "Type": "Episode",
            },
            {
                "Id": EP3_ID,
                "Name": "Episode 3",
                "Path": f"{JELLYFIN_SERIES}/Season 1/"
                "Breaking Bad - S01E03 - And the Bag's in the River.mkv",
                "Type": "Episode",
            },
        ],
        "TotalRecordCount": 3,
        "StartIndex": 0,
    }
    played_mike = {
        "Items": [
            {"Id": EP1_ID, "Type": "Episode"},
            {"Id": EP2_ID, "Type": "Episode"},
            {"Id": MOVIE_ID, "Type": "Movie"},
        ],
        "TotalRecordCount": 3,
        "StartIndex": 0,
    }
    played_anna = {
        "Items": [
            {"Id": EP1_ID, "Type": "Episode"},
        ],
        "TotalRecordCount": 1,
        "StartIndex": 0,
    }

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        params = req.url.params

        if path == "/Users":
            return httpx.Response(
                200,
                json=[
                    {"Id": MIKE_ID, "Name": "mike"},
                    {"Id": ANNA_ID, "Name": "anna"},
                ],
            )

        if path == "/Items":
            it = params.get("IncludeItemTypes", "")
            if it == "Movie":
                return httpx.Response(200, json=movie_response)
            if it == "Episode":
                if fail_episodes:
                    return httpx.Response(500)
                return httpx.Response(200, json=episodes_response)
            return httpx.Response(400)

        if path.startswith("/Users/") and path.endswith("/Items"):
            user_id = path.split("/")[2]
            if user_id == MIKE_ID:
                return httpx.Response(200, json=played_mike)
            if user_id == ANNA_ID:
                return httpx.Response(200, json=played_anna)
            return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0, "StartIndex": 0})

        return httpx.Response(404)

    return httpx.MockTransport(handler)


def client_factory_for(transport):
    return lambda u, k: JellyfinClient(u, k, transport=transport)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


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


def make_config(db_session, secret_box, **kwargs):
    kwargs.setdefault("enabled", True)
    kwargs.setdefault("base_url", BASE_URL)
    kwargs.setdefault("public_url", PUBLIC_URL)
    kwargs.setdefault(
        "path_mappings",
        [
            {"app_path": APP_MOVIES, "jellyfin_path": JELLYFIN_MOVIES},
            {"app_path": APP_SERIES, "jellyfin_path": JELLYFIN_SERIES},
        ],
    )
    config = MediaServerModel(
        kind="jellyfin",
        api_key_encrypted=secret_box.encrypt(API_KEY),
        **kwargs,
    )
    db_session.add(config)
    db_session.commit()
    db_session.refresh(config)
    return config


def make_series_title(db_session, name="Breaking Bad"):
    t = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name=name,
        year=2008,
        series_type="standard",
        status=TitleStatus.AVAILABLE,
    )
    db_session.add(t)
    db_session.flush()

    season = Season(season_number=1, title_id=t.id)
    db_session.add(season)
    db_session.flush()

    for i, d in enumerate([date(2008, 1, 20), date(2008, 1, 27), date(2008, 2, 3)], 1):
        ep = Episode(
            title_id=t.id,
            season_number=1,
            episode_number=i,
            name=f"Episode {i}",
            air_date=d,
            monitored=True,
            season=season,
        )
        db_session.add(ep)

    db_session.commit()
    db_session.refresh(t)
    return t


def make_movie_title(db_session, name="E2E Movie"):
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=12345,
        name=name,
        year=2020,
        status=TitleStatus.AVAILABLE,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


def make_file(db_session, title, path, jellyfin_item_id=None):
    f = MediaFile(
        title_id=title.id,
        path=path,
        size=1000,
        jellyfin_item_id=jellyfin_item_id,
    )
    db_session.add(f)
    db_session.commit()
    db_session.refresh(f)
    return f


def make_episode_file(db_session, episode, path, jellyfin_item_id=None):
    """Create a MediaFile linked to an episode."""
    f = MediaFile(
        title_id=episode.title_id,
        path=path,
        size=1000,
        jellyfin_item_id=jellyfin_item_id,
    )
    db_session.add(f)
    db_session.flush()
    episode.file_id = f.id
    db_session.commit()
    db_session.refresh(f)
    db_session.refresh(episode)
    return f


def login_as(client, role, name=None):
    if name is None:
        name = f"User-{role.value}"
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Sync: series with E01, E02 (mapped), E03 (no file)
# ---------------------------------------------------------------------------


def test_sync_series_episodes_count(db_session, secret_box):
    """E01/E02 files mapped, E03 has no file. episodes count is 2."""
    make_config(db_session, secret_box)
    title = make_series_title(db_session)
    db_session.refresh(title)

    eps = title.seasons[0].episodes
    assert len(eps) == 3

    # Create files for E01 and E02 with app paths that map to Jellyfin paths
    make_episode_file(
        db_session, eps[0], f"{APP_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv"
    )
    make_episode_file(
        db_session, eps[1], f"{APP_SERIES}/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv"
    )
    # E03 has no file

    result = sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    assert result["episodes"] == 2
    assert result["matched"] == 2  # 2 episode files matched
    assert result["unmatched"] == 0

    db_session.refresh(eps[0])
    db_session.refresh(eps[1])
    db_session.refresh(eps[2])
    assert eps[0].file.jellyfin_item_id == EP1_ID
    assert eps[1].file.jellyfin_item_id == EP2_ID
    assert eps[2].file is None


# ---------------------------------------------------------------------------
# Sync: watched_by on episodes and series
# ---------------------------------------------------------------------------


def test_sync_episode_watched_by(db_session, secret_box):
    """mike played E01+E02, anna played E01 only. E01.watched_by, E02.watched_by, E03.watched_by."""
    make_config(db_session, secret_box)
    title = make_series_title(db_session)
    db_session.refresh(title)

    eps = title.seasons[0].episodes
    make_episode_file(
        db_session, eps[0], f"{APP_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv"
    )
    make_episode_file(
        db_session, eps[1], f"{APP_SERIES}/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv"
    )
    # E03 has no file

    sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    db_session.refresh(eps[0])
    db_session.refresh(eps[1])
    db_session.refresh(eps[2])
    assert eps[0].watched_by == ["anna", "mike"]
    assert eps[1].watched_by == ["mike"]
    assert eps[2].watched_by == []

    # Series watched_by: only users who played ALL matched episodes
    db_session.refresh(title)
    assert title.watched_by == ["mike"]


# ---------------------------------------------------------------------------
# Series with no matched episodes: watched_by is []
# ---------------------------------------------------------------------------


def test_sync_series_no_matched_episodes(db_session, secret_box):
    """A series with no matched episodes has watched_by []."""
    make_config(db_session, secret_box)
    title = make_series_title(db_session)
    db_session.refresh(title)

    # No episode files at all
    sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    db_session.refresh(title)
    assert title.watched_by == []


# ---------------------------------------------------------------------------
# Movie watched_by unchanged
# ---------------------------------------------------------------------------


def test_sync_movie_watched_by_unchanged(db_session, secret_box):
    """A movie still gets its watched_by as before."""
    make_config(db_session, secret_box)
    title = make_movie_title(db_session)
    movie_file = make_file(
        db_session,
        title,
        f"{APP_MOVIES}/E2E Movie (2020).mkv",
    )

    sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    db_session.refresh(title)
    db_session.refresh(movie_file)
    assert movie_file.jellyfin_item_id == MOVIE_ID
    # Mike played the movie too
    assert title.watched_by == ["mike"]


# ---------------------------------------------------------------------------
# Jellyfin 500 on episodes leaves DB unchanged
# ---------------------------------------------------------------------------


def test_sync_episodes_failure_unchanged(db_session, secret_box):
    """A Jellyfin 500 on the episodes request leaves all item ids and watched_by unchanged."""
    make_config(db_session, secret_box)
    title = make_series_title(db_session)
    db_session.refresh(title)

    eps = title.seasons[0].episodes
    make_episode_file(
        db_session, eps[0], f"{APP_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv"
    )

    # Pre-set stale data
    title.watched_by = ["stale-user"]
    db_session.commit()

    with pytest.raises(JellyfinError, match="unreachable"):
        sync_media_server(
            db_session,
            secret_box=secret_box,
            client_factory=client_factory_for(make_transport(fail_episodes=True)),
        )

    db_session.expire_all()
    stored_title = db_session.get(Title, title.id)
    assert stored_title.watched_by == ["stale-user"]
    stored_eps = db_session.query(Episode).all()
    for ep in stored_eps:
        assert ep.watched_by == []


# ---------------------------------------------------------------------------
# API: GET /titles/{id} for series
# ---------------------------------------------------------------------------


def test_api_title_detail_series_jellyfin_urls(settings, session, secret_box):
    """E01 has jellyfin_url, E03 has null, watched_by present; title jellyfin_url is null."""

    with TestClient(create_app(settings)) as client:
        login_as(client, Role.VIEWER)

        make_config(session, secret_box)
        title = make_series_title(session)
        session.refresh(title)

        eps = title.seasons[0].episodes

        # Manually set jellyfin_item_id on episode files (simulating sync result)
        f1 = make_episode_file(
            session, eps[0], f"{APP_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv"
        )
        f1.jellyfin_item_id = EP1_ID
        f2 = make_episode_file(
            session, eps[1], f"{APP_SERIES}/Season 1/Breaking Bad - S01E02 - Cat's in the Bag.mkv"
        )
        f2.jellyfin_item_id = EP2_ID
        # E03 has no file -> no jellyfin_item_id
        eps[2].file_id = None

        session.commit()

        resp = client.get(f"/api/v1/titles/{title.id}")
        assert resp.status_code == 200
        data = resp.json()

        # Title-level jellyfin_url is null for series
        assert data["jellyfin_url"] is None

        seasons = data["seasons"]
        assert len(seasons) == 1
        ep_data = seasons[0]["episodes"]
        assert len(ep_data) == 3

        # E01 has jellyfin_url
        assert ep_data[0]["jellyfin_url"] == f"{PUBLIC_URL}/web/#/details?id={EP1_ID}"
        assert ep_data[0]["watched_by"] == []

        # E02 has jellyfin_url
        assert ep_data[1]["jellyfin_url"] == f"{PUBLIC_URL}/web/#/details?id={EP2_ID}"
        assert ep_data[1]["watched_by"] == []

        # E03 has null jellyfin_url
        assert ep_data[2]["jellyfin_url"] is None
        assert ep_data[2]["watched_by"] == []


# ---------------------------------------------------------------------------
# API: disabled media server -> episode urls null
# ---------------------------------------------------------------------------


def test_api_disabled_media_server_episode_urls_null(settings, session, secret_box):
    """Disabled media server -> episode urls null."""
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.VIEWER)

        make_config(session, secret_box, enabled=False)
        title = make_series_title(session)
        session.refresh(title)

        eps = title.seasons[0].episodes
        f1 = make_episode_file(
            session, eps[0], f"{APP_SERIES}/Season 1/Breaking Bad - S01E01 - Pilot.mkv"
        )
        f1.jellyfin_item_id = EP1_ID

        session.commit()

        resp = client.get(f"/api/v1/titles/{title.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["jellyfin_url"] is None
        ep_data = data["seasons"][0]["episodes"]
        assert ep_data[0]["jellyfin_url"] is None


# ---------------------------------------------------------------------------
# Migration 0034 upgrade/downgrade
# ---------------------------------------------------------------------------


def test_migration_0034_upgrade_downgrade(tmp_path, monkeypatch):
    """Migration 0034 upgrade/downgrade."""
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0033_download_episodes")

    insp = inspect(engine)
    assert "episodes" in insp.get_table_names()

    # Upgrade to head (0034)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("episodes")}
    assert "watched_by" in cols

    # Check default and not null via SQLite introspection
    watched_by_col = next(c for c in insp.get_columns("episodes") if c["name"] == "watched_by")
    assert watched_by_col["nullable"] is False

    # Downgrade
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0033_download_episodes")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("episodes")}
    assert "watched_by" not in cols

    # Re-upgrade to head to leave DB clean
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
