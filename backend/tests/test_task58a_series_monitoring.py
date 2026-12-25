"""Task 58a: series type, monitor option on add, season/episode monitor toggles."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from all_togetharr.catalog.models import (
    Episode,
    MonitorOption,
    Season,
    Title,
    TitleType,
)
from all_togetharr.catalog.monitoring import apply_monitor_option
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import UserExistsError, create_user
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
TITLES_URL = "/api/v1/titles"
ROUTES = {
    "/3/tv/1396": "tv_1396.json",
    "/3/tv/1396/season/0": "tv_1396_season_0.json",
    "/3/tv/1396/season/1": "tv_1396_season_1.json",
    "/3/movie/603": "movie_603.json",
}
MOVIE = {"tmdb_id": 603, "type": "movie"}
SERIES = {"tmdb_id": 1396, "type": "series"}


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeTmdb:
    def __init__(self):
        self.requests = []
        self.response = None
        self.before_reply = None

    def __call__(self, request):
        self.requests.append(request)
        if self.before_reply is not None:
            self.before_reply(request)
        if self.response is not None:
            return self.response
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))


@pytest.fixture
def fake():
    return FakeTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def login_as(client, role=Role.MANAGER, name="Mike"):
    try:
        with client.app.state.session_factory() as db_session:
            create_user(db_session, name, role, password=PASSWORD)
            db_session.commit()
    except UserExistsError:
        pass
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def make_title(spec):
    title = Title(type=TitleType.SERIES, tmdb_id=1, name="Test")
    for season_number, episodes in spec:
        season = Season(season_number=season_number)
        for episode_number, air_date, file_id in episodes:
            season.episodes.append(Episode(
                episode_number=episode_number,
                air_date=air_date,
                file_id=file_id,
            ))
        title.seasons.append(season)
    return title


TODAY = date(2026, 6, 1)
SPEC = [
    (0, [(1, date(2009, 2, 17), None)]),
    (1, [(1, date(2008, 1, 20), None), (2, date(2008, 1, 27), None)]),
    (2, [(1, None, 42), (2, date(2026, 1, 1), None)]),
    (3, []),
]


def test_apply_monitor_option_all():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.all, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [True, True]
    assert [ep.monitored for ep in s2.episodes] == [True, True]
    assert s0.monitored is False
    assert s1.monitored is True
    assert s2.monitored is True
    assert s3.monitored is True


def test_apply_monitor_option_missing():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.missing, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [True, True]
    assert [ep.monitored for ep in s2.episodes] == [False, True]
    assert s0.monitored is False
    assert s1.monitored is True
    assert s2.monitored is True
    assert s3.monitored is True


def test_apply_monitor_option_future():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.future, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [False, False]
    assert [ep.monitored for ep in s2.episodes] == [True, False]
    assert s0.monitored is False
    assert s1.monitored is False
    assert s2.monitored is True
    assert s3.monitored is True


def test_apply_monitor_option_first_season():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.first_season, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [True, True]
    assert [ep.monitored for ep in s2.episodes] == [False, False]
    assert s0.monitored is False
    assert s1.monitored is True
    assert s2.monitored is False
    assert s3.monitored is False


def test_apply_monitor_option_latest_season():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.latest_season, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [False, False]
    assert [ep.monitored for ep in s2.episodes] == [False, False]
    assert s0.monitored is False
    assert s1.monitored is False
    assert s2.monitored is False
    assert s3.monitored is True


def test_apply_monitor_option_pilot():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.pilot, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [True, False]
    assert [ep.monitored for ep in s2.episodes] == [False, False]
    assert s0.monitored is False
    assert s1.monitored is True
    assert s2.monitored is False
    assert s3.monitored is False


def test_apply_monitor_option_none():
    title = make_title(SPEC)
    apply_monitor_option(title, MonitorOption.none, TODAY)
    s0, s1, s2, s3 = title.seasons
    assert [ep.monitored for ep in s0.episodes] == [False]
    assert [ep.monitored for ep in s1.episodes] == [False, False]
    assert [ep.monitored for ep in s2.episodes] == [False, False]
    assert s0.monitored is False
    assert s1.monitored is False
    assert s2.monitored is False
    assert s3.monitored is False


@pytest.mark.parametrize(
    "option,season_2_monitored,season_3_monitored",
    [
        (MonitorOption.all, True, True),
        (MonitorOption.missing, True, True),
        (MonitorOption.future, True, True),
        (MonitorOption.latest_season, False, True),
        (MonitorOption.first_season, False, False),
        (MonitorOption.pilot, False, False),
        (MonitorOption.none, False, False),
    ],
)
def test_apply_monitor_option_empty_seasons(option, season_2_monitored, season_3_monitored):
    title = make_title([
        (1, [(1, date(2008, 1, 20), None)]),
        (2, []),
        (3, []),
    ])
    apply_monitor_option(title, option, TODAY)
    season_2, season_3 = title.seasons[1], title.seasons[2]
    assert season_2.monitored is season_2_monitored
    assert season_3.monitored is season_3_monitored


def test_apply_monitor_option_season_zero_never_monitored():
    title = make_title(SPEC)
    for option in MonitorOption:
        apply_monitor_option(title, option, TODAY)
        assert title.seasons[0].monitored is False
        assert all(not ep.monitored for ep in title.seasons[0].episodes)


def test_add_series_default_monitor(api, session):
    login_as(api)

    response = api.post(TITLES_URL, json=SERIES)

    assert response.status_code == 201
    body = response.json()
    assert body["series_type"] == "standard"
    stored = session.get(Title, body["id"])
    assert stored.series_type == "standard"
    s0, s1 = stored.seasons
    assert s0.monitored is False
    assert all(not ep.monitored for ep in s0.episodes)
    assert s1.monitored is True
    assert [ep.monitored for ep in s1.episodes] == [True, True]


def test_add_series_with_pilot_monitor(api, session):
    login_as(api)

    response = api.post(TITLES_URL, json={**SERIES, "monitor": "pilot"})

    assert response.status_code == 201
    stored = session.get(Title, response.json()["id"])
    s0, s1 = stored.seasons
    assert s0.monitored is False
    assert s1.monitored is True
    assert [ep.monitored for ep in s1.episodes] == [True, False]


def test_add_series_with_none_monitor(api, session):
    login_as(api)

    response = api.post(TITLES_URL, json={**SERIES, "monitor": "none"})

    assert response.status_code == 201
    stored = session.get(Title, response.json()["id"])
    assert all(not season.monitored for season in stored.seasons)
    assert all(not ep.monitored for season in stored.seasons for ep in season.episodes)


def test_add_movie_with_monitor_is_accepted(api, session):
    login_as(api)

    response = api.post(TITLES_URL, json={**MOVIE, "monitor": "pilot"})

    assert response.status_code == 201
    body = response.json()
    assert body["series_type"] is None
    stored = session.get(Title, body["id"])
    assert stored.series_type is None


def test_add_series_with_invalid_monitor_is_rejected(api, session):
    login_as(api)

    response = api.post(TITLES_URL, json={**SERIES, "monitor": "bogus"})

    assert response.status_code == 422


def _add_series(api, session, **overrides):
    login_as(api)
    response = api.post(TITLES_URL, json={**SERIES, **overrides})
    assert response.status_code == 201
    stored = session.get(Title, response.json()["id"])
    return stored


def test_patch_season_cascades_to_episodes(api, session):
    stored = _add_series(api, session)
    season = stored.seasons[1]

    response = api.patch(
        f"{TITLES_URL}/{stored.id}/seasons/{season.season_number}",
        json={"monitored": False},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["monitored"] is False
    assert [ep["monitored"] for ep in body["episodes"]] == [False, False]

    response = api.patch(
        f"{TITLES_URL}/{stored.id}/seasons/{season.season_number}",
        json={"monitored": True},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["monitored"] is True
    assert [ep["monitored"] for ep in body["episodes"]] == [True, True]


def test_patch_episode_on_sets_season_monitored(api, session):
    stored = _add_series(api, session, monitor="none")
    season = stored.seasons[1]
    episode = season.episodes[0]
    assert season.monitored is False

    response = api.patch(
        f"{TITLES_URL}/{stored.id}/episodes/{episode.id}",
        json={"monitored": True},
    )
    assert response.status_code == 200
    assert response.json()["monitored"] is True
    session.expire_all()
    assert session.get(Season, season.id).monitored is True


def test_patch_season_404s(api, session):
    stored = _add_series(api, session)

    assert api.patch(
        f"{TITLES_URL}/999999/seasons/1", json={"monitored": False}
    ).status_code == 404
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/seasons/99", json={"monitored": False}
    ).status_code == 404


def test_patch_episode_404s(api, session):
    stored = _add_series(api, session)

    other = Title(type=TitleType.SERIES, tmdb_id=1397, name="Other")
    other_season = Season(season_number=1)
    other_season.episodes.append(Episode(episode_number=1))
    other.seasons.append(other_season)
    session.add(other)
    session.commit()

    assert api.patch(
        f"{TITLES_URL}/{stored.id}/episodes/999999", json={"monitored": True}
    ).status_code == 404
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/episodes/{other.seasons[0].episodes[0].id}",
        json={"monitored": True},
    ).status_code == 404


def test_patch_season_and_episode_require_manager(api, session):
    stored = _add_series(api, session)
    season = stored.seasons[1]
    episode = season.episodes[0]

    login_as(api, Role.VIEWER, name="Viewer")
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/seasons/{season.season_number}",
        json={"monitored": False},
    ).status_code == 403
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/episodes/{episode.id}",
        json={"monitored": True},
    ).status_code == 403

    login_as(api, Role.REQUESTER, name="Requester")
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/seasons/{season.season_number}",
        json={"monitored": False},
    ).status_code == 403
    assert api.patch(
        f"{TITLES_URL}/{stored.id}/episodes/{episode.id}",
        json={"monitored": True},
    ).status_code == 403


def test_patch_title_series_type_on_series(api, session):
    stored = _add_series(api, session)

    response = api.patch(f"{TITLES_URL}/{stored.id}", json={"series_type": "daily"})

    assert response.status_code == 200
    assert response.json()["series_type"] == "daily"
    session.expire_all()
    assert session.get(Title, stored.id).series_type == "daily"


def test_patch_title_series_type_on_movie_is_rejected(api, session):
    login_as(api)
    response = api.post(TITLES_URL, json=MOVIE)
    assert response.status_code == 201
    stored = session.get(Title, response.json()["id"])

    response = api.patch(f"{TITLES_URL}/{stored.id}", json={"series_type": "daily"})

    assert response.status_code == 422
    assert response.json()["detail"] == "series_type only applies to series"


def test_migration_0031_series_type(tmp_path, monkeypatch):
    db_file = tmp_path / "mig.db"
    engine = create_engine(f"sqlite:///{db_file}")

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0030_jellyfin_sync")

    with engine.begin() as connection:
        for title_type, tmdb_id, name in (
            ("series", 1396, "Breaking Bad"),
            ("movie", 603, "The Matrix"),
        ):
            connection.execute(text(
                "INSERT INTO titles (type, tmdb_id, name, status, monitored, tags, "
                "added_at, watched_by) "
                "VALUES (:type, :tmdb_id, :name, 'approved', 1, '[]', "
                "'2026-01-01 00:00:00', '[]')"
            ), {"type": title_type, "tmdb_id": tmdb_id, "name": name})

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    with engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT type, series_type FROM titles ORDER BY tmdb_id"
        )).all()
    assert rows == [("movie", None), ("series", "standard")]

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("titles")}
    assert "series_type" in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0030_jellyfin_sync")

    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("titles")}
    assert "series_type" not in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    engine.dispose()
