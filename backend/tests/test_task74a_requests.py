"""Task 74a: media requests backend (table, defaults, POST/GET/DELETE)."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import func, inspect, select

from all_togetharr.catalog.history import HistoryEvent, HistoryEventType
from all_togetharr.catalog.models import (
    MediaFile,
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.models import QualityDefinition, QualityProfile
from all_togetharr.metadata.tmdb import (
    EpisodeDetails,
    SeasonDetails,
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
)
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.jobs.models import Job, JobStatus
from all_togetharr.platform.migrations import alembic_config
from all_togetharr.requests.models import MediaRequest

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"

FIXTURES_PATH = FIXTURES


def fixture(name):
    return json.loads((FIXTURES_PATH / name).read_text())


ROUTES = {
    "/3/movie/603": "movie_603.json",
    "/3/tv/1396": "tv_1396.json",
    "/3/tv/1396/season/0": "tv_1396_season_0.json",
    "/3/tv/1396/season/1": "tv_1396_season_1.json",
}


class FakeTmdb:
    def __init__(self):
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        name = ROUTES.get(request.url.path)
        if name is None:
            return httpx.Response(404, json=fixture("error_404.json"))
        return httpx.Response(200, json=fixture(name))

    def details(self, tmdb_id, title_type):
        self.requests.append(("details", tmdb_id, title_type))
        if tmdb_id == 603:
            m = fixture("movie_603.json")
            return TitleDetails(
                tmdb_id=603,
                type=TitleType.MOVIE,
                name=m.get("title", "Heat"),
                year=m.get("year"),
                overview=m.get("overview", ""),
                poster_path=m.get("poster_path"),
                imdb_id=m.get("imdb_id"),
                tvdb_id=m.get("tvdb_id"),
                runtime_minutes=m.get("runtime"),
                seasons=[],
                release_dates=None,
            )
        if tmdb_id == 1396:
            t = fixture("tv_1396.json")
            seasons = []
            for s in t.get("seasons", []):
                sn = s.get("season_number", 0)
                ep_count = s.get("episode_count", 0)
                episodes = [
                    EpisodeDetails(
                        season_number=sn,
                        episode_number=i + 1,
                        name=f"Episode {i + 1}",
                        air_date=date(2008, 1, 1),
                    )
                    for i in range(ep_count)
                ]
                seasons.append(SeasonDetails(
                    season_number=sn,
                    episodes=episodes,
                ))
            seasons.append(SeasonDetails(
                season_number=2,
                episodes=[
                    EpisodeDetails(
                        season_number=2,
                        episode_number=i + 1,
                        name=f"Episode {i + 1}",
                        air_date=date(2009, 1, 1),
                    )
                    for i in range(13)
                ],
            ))
            return TitleDetails(
                tmdb_id=1396,
                type=TitleType.SERIES,
                name=t.get("name", "Lost"),
                year=t.get("first_air_date", "")[:4] if t.get("first_air_date") else None,
                overview=t.get("overview", ""),
                poster_path=t.get("poster_path"),
                imdb_id=t.get("imdb_id"),
                tvdb_id=t.get("tvdb_id"),
                runtime_minutes=t.get("runtime"),
                seasons=seasons,
                release_dates=None,
            )
        raise TmdbError(TmdbErrorKind.NOT_FOUND)


PASSWORD = "correct horse battery"
REQUESTS_URL = "/api/v1/requests"


@pytest.fixture
def fake_tmdb(client):
    fake = FakeTmdb()
    client.app.dependency_overrides[get_tmdb_client] = lambda: fake
    yield fake
    client.app.dependency_overrides.clear()


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as db_session:
        existing = db_session.scalar(
            select(User.id).where(User.name_key == name.casefold())
        )
        if existing is None:
            create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert resp.status_code == 200


def _make_profile(session, name="HD", quality_names=None):
    if quality_names is None:
        quality_names = ["Bluray-1080p", "WEBDL-1080p"]
    for qn in quality_names:
        if not session.query(QualityDefinition).filter_by(name=qn).first():
            qd = QualityDefinition(name=qn, rank=1, min_mb_per_min=0.3, max_mb_per_min=6.0)
            session.add(qd)
    if not session.query(QualityProfile).filter_by(name=name).first():
        profile = QualityProfile(name=name, qualities=quality_names, cutoff="Bluray-1080p")
        session.add(profile)
    session.flush()
    return session.query(QualityProfile).filter_by(name=name).first()


def _make_root(session, tmp_path, name="data"):
    root = tmp_path / name
    root.mkdir(parents=True, exist_ok=True)
    rf = RootFolder(path=str(root))
    session.add(rf)
    session.flush()
    return root, rf


def _setup_defaults(client, tmp_path):
    """Create a quality profile, root folder, and set request defaults."""
    with client.app.state.session_factory() as session:
        root, rf = _make_root(session, tmp_path)
        profile = _make_profile(session)
        profile_id = profile.id
        folder_id = rf.id
        session.commit()
    _login(client, Role.ADMIN)
    _create_defaults(client, profile_id, folder_id)
    return profile_id, folder_id


def _create_defaults(client, profile_id, folder_id):
    """Set request defaults via the API."""
    resp = client.put(
        REQUESTS_URL + "/settings",
        json={
            "movie_quality_profile_id": profile_id,
            "movie_root_folder_id": folder_id,
            "series_quality_profile_id": profile_id,
            "series_root_folder_id": folder_id,
            "series_monitor": "all",
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _create_requester(client):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, "Alice", Role.REQUESTER, password=PASSWORD)
        db_session.commit()
    resp = client.post(
        "/api/v1/auth/login",
        json={"name": "Alice", "password": PASSWORD},
    )
    assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


class TestSettings:
    def test_get_settings_as_admin(self, client, tmp_path):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        resp = client.get(REQUESTS_URL + "/settings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["movie_quality_profile_id"] == profile_id
        assert data["movie_root_folder_id"] == folder_id
        assert data["series_monitor"] == "all"

    def test_put_missing_profile_gives_422(self, client):
        _login(client, Role.ADMIN)
        resp = client.put(
            REQUESTS_URL + "/settings",
            json={
                "movie_quality_profile_id": 99999,
                "movie_root_folder_id": 1,
                "series_quality_profile_id": 1,
                "series_root_folder_id": 1,
                "series_monitor": "all",
            },
        )
        assert resp.status_code == 422
        assert "Quality profile not found" in resp.json()["detail"]

    def test_put_none_clears_ids(self, client, tmp_path):
        _setup_defaults(client, tmp_path)
        resp = client.put(
            REQUESTS_URL + "/settings",
            json={
                "movie_quality_profile_id": None,
                "movie_root_folder_id": None,
                "series_quality_profile_id": None,
                "series_root_folder_id": None,
                "series_monitor": "future",
            },
        )
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "movie_quality_profile_id": None,
            "movie_root_folder_id": None,
            "series_quality_profile_id": None,
            "series_root_folder_id": None,
            "series_monitor": "future",
        }

    def test_put_bad_monitor_or_missing_field_gives_422(self, client):
        _login(client, Role.ADMIN)
        resp = client.put(
            REQUESTS_URL + "/settings",
            json={
                "movie_quality_profile_id": None,
                "movie_root_folder_id": None,
                "series_quality_profile_id": None,
                "series_root_folder_id": None,
                "series_monitor": "bogus",
            },
        )
        assert resp.status_code == 422
        resp = client.put(REQUESTS_URL + "/settings", json={"series_monitor": "all"})
        assert resp.status_code == 422

    def test_requester_gets_403_on_get(self, client):
        _login(client, Role.ADMIN)
        _create_requester(client)
        resp = client.get(REQUESTS_URL + "/settings")
        assert resp.status_code == 403

    def test_requester_gets_403_on_put(self, client):
        _login(client, Role.ADMIN)
        _create_requester(client)
        resp = client.put(
            REQUESTS_URL + "/settings",
            json={
                "movie_quality_profile_id": 1,
                "movie_root_folder_id": 1,
                "series_quality_profile_id": 1,
                "series_root_folder_id": 1,
                "series_monitor": "all",
            },
        )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# No defaults
# ---------------------------------------------------------------------------


class TestNoDefaults:
    def test_post_gives_409(self, client, fake_tmdb):
        _login(client, Role.ADMIN)
        _create_requester(client)
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp.status_code == 409
        assert "aren't set up" in resp.json()["detail"]

    def test_health_no_warning_without_requester(self, client):
        _login(client, Role.ADMIN)
        from all_togetharr.platform.health import run_checks
        checks = run_checks(client.app.state.session_factory())
        sources = {c.source for c in checks}
        assert "requests" not in sources

    def test_health_warning_with_requester(self, client):
        _login(client, Role.ADMIN)
        _create_requester(client)
        from all_togetharr.platform.health import run_checks
        checks = run_checks(client.app.state.session_factory())
        sources = {c.source for c in checks}
        assert "requests" in sources
        req_checks = [c for c in checks if c.source == "requests"]
        assert len(req_checks) == 1
        assert req_checks[0].level == "warning"

    def test_health_gone_after_defaults_set(self, client, tmp_path):
        _login(client, Role.ADMIN)
        _create_requester(client)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _login(client, Role.ADMIN)
        _create_defaults(client, profile_id, folder_id)
        from all_togetharr.platform.health import clear_cache, run_checks
        clear_cache()
        checks = run_checks(client.app.state.session_factory())
        sources = {c.source for c in checks}
        assert "requests" not in sources


# ---------------------------------------------------------------------------
# Movie request
# ---------------------------------------------------------------------------


class TestMovieRequest:
    def test_request_movie(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["already_available"] is False
        data = body["request"]
        assert data["status"] == "requested"
        assert data["stage"] == "approved"
        assert data["seasons"] is None
        assert data["user"]["name"] == "Alice"

        with client.app.state.session_factory() as session:
            title = session.scalar(select(Title).where(Title.tmdb_id == 603))
            assert title is not None
            assert title.status == TitleStatus.APPROVED
            assert title.quality_profile_id == profile_id
            assert title.root_folder_id == folder_id

            # Check auto_search_title job was queued
            auto_jobs = session.scalars(
                select(Job).where(Job.name == "auto_search_title")
            ).all()
            assert len(auto_jobs) >= 1
            found = any(j.payload.get("title_id") == title.id for j in auto_jobs)
            assert found

            # Check history event
            events = session.scalars(
                select(HistoryEvent).where(
                    HistoryEvent.title_id == title.id,
                    HistoryEvent.type == HistoryEventType.REQUESTED,
                )
            ).all()
            assert len(events) == 1
            assert events[0].payload["user"] == "Alice"

    def test_same_requester_posts_again(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp.status_code == 200
        assert resp.json()["already_available"] is False

        with client.app.state.session_factory() as session:
            user = session.scalar(
                select(User).where(User.name == "Alice")
            )
            count = session.scalar(
                select(func.count()).select_from(MediaRequest).where(
                    MediaRequest.user_id == user.id
                )
            )
            assert count == 1
            title = session.scalar(select(Title).where(Title.tmdb_id == 603))
            jobs = session.scalars(
                select(Job).where(
                    Job.name == "auto_search_title",
                    Job.status == JobStatus.PENDING,
                )
            ).all()
            assert len([j for j in jobs if j.payload.get("title_id") == title.id]) == 1
            events = session.scalars(
                select(HistoryEvent).where(
                    HistoryEvent.title_id == title.id,
                    HistoryEvent.type == HistoryEventType.REQUESTED,
                )
            ).all()
            assert len(events) == 1

    def test_second_requester_gets_second_row(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})

        with client.app.state.session_factory() as session:
            create_user(session, "Bob", Role.REQUESTER, password=PASSWORD)
            session.commit()

        resp2 = client.post(
            "/api/v1/auth/login",
            json={"name": "Bob", "password": PASSWORD},
        )
        assert resp2.status_code == 200

        resp2 = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp2.status_code == 201

        # Login back as admin to count
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            count = session.scalar(select(func.count()).select_from(MediaRequest))
            assert count == 2

    def test_movie_already_has_file(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        # Create the title with a media file
        with client.app.state.session_factory() as session:
            title = Title(
                type=TitleType.MOVIE, tmdb_id=603, name="Test Movie",
                year=2024, status=TitleStatus.APPROVED,
                quality_profile_id=profile_id, root_folder_id=folder_id,
            )
            session.add(title)
            session.flush()
            mf = MediaFile(
                title_id=title.id, path=str(tmp_path / "test.mp4"), size=1024
            )
            session.add(mf)
            session.commit()

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"request": None, "already_available": True}

        with client.app.state.session_factory() as session:
            count = session.scalar(select(func.count()).select_from(MediaRequest))
            assert count == 0


# ---------------------------------------------------------------------------
# Series request
# ---------------------------------------------------------------------------


class TestSeriesRequest:
    def test_series_specific_seasons(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [2]},
        )
        assert resp.status_code == 201

        with client.app.state.session_factory() as session:
            title = session.scalar(
                select(Title).where(Title.tmdb_id == 1396)
            )
            assert title is not None
            seasons = {s.season_number: s for s in title.seasons}
            # Season 2 should be monitored
            assert seasons[2].monitored is True
            for ep in seasons[2].episodes:
                assert ep.monitored is True
            # Season 1 should NOT be monitored (monitor=none was used)
            assert seasons[1].monitored is False
            for ep in seasons[1].episodes:
                assert ep.monitored is False

            jobs = session.scalars(
                select(Job).where(Job.name == "auto_search_series")
            ).all()
            assert any(j.payload.get("title_id") == title.id for j in jobs)

    def test_series_merge_seasons(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [2]},
        )

        _login(client, Role.REQUESTER, "Alice")

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [1]},
        )
        assert resp.status_code == 200
        data = resp.json()["request"]
        assert data["seasons"] == [1, 2]
        assert data["status"] == "requested"

        with client.app.state.session_factory() as session:
            user = session.scalar(
                select(User).where(User.name == "Alice")
            )
            title = session.scalar(
                select(Title).where(Title.tmdb_id == 1396)
            )
            req = session.scalar(
                select(MediaRequest).where(
                    MediaRequest.user_id == user.id,
                    MediaRequest.title_id == title.id,
                )
            )
            assert req is not None
            assert req.seasons == [1, 2]
            seasons = {s.season_number: s for s in title.seasons}
            assert seasons[1].monitored is True
            assert all(ep.monitored for ep in seasons[1].episodes)

    def test_series_whole_series(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [1]},
        )

        _login(client, Role.REQUESTER, "Alice")

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series"},
        )
        assert resp.status_code == 200
        data = resp.json()["request"]
        assert data["seasons"] is None


class TestPerUserSeasons:
    def test_seasons_do_not_leak_between_users(self, client, tmp_path, fake_tmdb):
        _setup_defaults(client, tmp_path)
        _create_requester(client)
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [1]},
        )
        assert resp.status_code == 201
        assert resp.json()["request"]["seasons"] == [1]

        with client.app.state.session_factory() as session:
            create_user(session, "Bob", Role.REQUESTER, password=PASSWORD)
            session.commit()
        _login(client, Role.REQUESTER, "Bob")
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [2]},
        )
        assert resp.status_code == 201
        assert resp.json()["request"]["seasons"] == [2]

        with client.app.state.session_factory() as session:
            rows = {
                r.user.name: r.seasons
                for r in session.scalars(select(MediaRequest)).all()
            }
        assert rows == {"Alice": [1], "Bob": [2]}

    def test_missing_season_on_existing_series(self, client, tmp_path, fake_tmdb):
        _setup_defaults(client, tmp_path)
        _create_requester(client)
        client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [1]},
        )
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [2, 7, 9]},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"] == "Season 7 doesn't exist"
        with client.app.state.session_factory() as session:
            row = session.scalar(select(MediaRequest))
            assert row.seasons == [1]


class TestPostRoles:
    def test_viewer_cannot_post(self, client, tmp_path, fake_tmdb):
        _setup_defaults(client, tmp_path)
        _login(client, Role.VIEWER, "Viewer")
        resp = client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})
        assert resp.status_code == 403
        with client.app.state.session_factory() as session:
            assert session.scalar(select(Title).where(Title.tmdb_id == 603)) is None

    def test_signed_out_cannot_post(self, client):
        resp = client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_season_does_not_exist(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 1396, "type": "series", "seasons": [1, 5]},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"] == "Season 5 doesn't exist"

        with client.app.state.session_factory() as session:
            title = session.scalar(
                select(Title).where(Title.tmdb_id == 1396)
            )
            assert title is None

    def test_empty_seasons(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "series", "seasons": []},
        )
        assert resp.status_code == 422

    def test_movie_with_seasons(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie", "seasons": [1]},
        )
        assert resp.status_code == 422

    def test_season_zero(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)
        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "series", "seasons": [0]},
        )
        assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Unmonitored movie becomes monitored
# ---------------------------------------------------------------------------


class TestUnmonitoredMovie:
    def test_unmonitored_movie_becomes_monitored(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        # Create unmonitored movie
        with client.app.state.session_factory() as session:
            title = Title(
                type=TitleType.MOVIE, tmdb_id=603, name="Test Movie",
                year=2024, status=TitleStatus.APPROVED, monitored=False,
                quality_profile_id=profile_id, root_folder_id=folder_id,
            )
            session.add(title)
            session.commit()

        _login(client, Role.REQUESTER, "Alice")

        resp = client.post(
            REQUESTS_URL,
            json={"tmdb_id": 603, "type": "movie"},
        )
        assert resp.status_code == 201

        with client.app.state.session_factory() as session:
            new_title = session.scalar(
                select(Title).where(Title.tmdb_id == 603)
            )
            assert new_title.monitored is True
            jobs = session.scalars(
                select(Job).where(Job.name == "auto_search_title")
            ).all()
            assert any(j.payload.get("title_id") == new_title.id for j in jobs)


# ---------------------------------------------------------------------------
# GET requests
# ---------------------------------------------------------------------------


class TestGetRequests:
    def test_requester_sees_own_rows(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})

        _login(client, Role.REQUESTER, "Alice")

        resp = client.get(REQUESTS_URL)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 1
        assert len(data["items"]) == 1
        item = data["items"][0]
        assert item["user"]["name"] == "Alice"
        assert item["stage"] == "approved"
        assert "poster_path" in item

    def test_manager_sees_all_rows(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})

        with client.app.state.session_factory() as session:
            create_user(session, "Bob", Role.REQUESTER, password=PASSWORD)
            session.commit()

        _login(client, Role.REQUESTER, "Bob")
        client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})

        resp = client.get(REQUESTS_URL)
        assert resp.status_code == 200
        bob_items = resp.json()["items"]
        assert [i["user"]["name"] for i in bob_items] == ["Bob"]

        _login(client, Role.MANAGER)

        resp = client.get(REQUESTS_URL)
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2
        # Newest first
        assert [i["user"]["name"] for i in data["items"]] == ["Bob", "Alice"]

    def test_viewer_gets_403(self, client):
        _login(client, Role.ADMIN)
        _login(client, Role.VIEWER, "Viewer")
        resp = client.get(REQUESTS_URL)
        assert resp.status_code == 403

    def test_signed_out_gets_401(self, client):
        resp = client.get(REQUESTS_URL)
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# DELETE requests
# ---------------------------------------------------------------------------


class TestDeleteRequest:
    def test_requester_gets_403(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})
        req_id = resp.json()["request"]["id"]

        resp = client.delete(REQUESTS_URL + f"/{req_id}")
        assert resp.status_code == 403

    def test_manager_gets_204(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})
        req_id = resp.json()["request"]["id"]

        _login(client, Role.MANAGER)

        resp = client.delete(REQUESTS_URL + f"/{req_id}")
        assert resp.status_code == 204

        with client.app.state.session_factory() as session:
            assert session.get(MediaRequest, req_id) is None
            # Title should still exist
            title = session.scalar(select(Title).where(Title.tmdb_id == 603))
            assert title is not None

    def test_unknown_id_gives_404(self, client):
        _login(client, Role.MANAGER)
        resp = client.delete(REQUESTS_URL + "/99999")
        assert resp.status_code == 404
        assert "Request not found" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# User deletion cascades
# ---------------------------------------------------------------------------


class TestUserDeletion:
    def test_deleting_user_removes_requests(self, client, tmp_path, fake_tmdb):
        _login(client, Role.ADMIN)
        with client.app.state.session_factory() as session:
            root, rf = _make_root(session, tmp_path)
            profile = _make_profile(session)
            profile_id = profile.id
            folder_id = rf.id
            session.commit()
        _create_defaults(client, profile_id, folder_id)
        _create_requester(client)

        resp = client.post(REQUESTS_URL, json={"tmdb_id": 603, "type": "movie"})
        assert resp.status_code == 201

        # Get Alice's user id
        with client.app.state.session_factory() as session:
            alice = session.scalar(
                select(User).where(User.name == "Alice")
            )
            alice_id = alice.id

        # Login as admin and delete Alice
        _login(client, Role.ADMIN)
        resp = client.delete(f"/api/v1/users/{alice_id}")
        assert resp.status_code == 204, resp.text

        with client.app.state.session_factory() as session:
            assert session.get(User, alice_id) is None
            count = session.scalar(select(func.count()).select_from(MediaRequest))
            assert count == 0


# ---------------------------------------------------------------------------
# Internal settings are hidden
# ---------------------------------------------------------------------------


class TestInternalSettings:
    def test_internal_key_gives_404(self, client):
        _login(client, Role.ADMIN)
        resp = client.get("/api/v1/settings/requests.movie_root_folder_id")
        assert resp.status_code == 404

    def test_settings_list_has_no_requests_keys(self, client):
        _login(client, Role.ADMIN)
        resp = client.get("/api/v1/settings")
        assert resp.status_code == 200
        keys = [item["key"] for item in resp.json()]
        assert not any(k.startswith("requests.") for k in keys)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


class TestMigration:
    def test_migration_downgrades_and_upgrades(self, client, settings, monkeypatch):
        monkeypatch.setenv("DATABASE_URL", settings.database_url)
        config = alembic_config()
        engine = client.app.state.engine

        # Upgrade to head (includes 0035)
        command.upgrade(config, "head")
        columns = {item["name"] for item in inspect(engine).get_columns("requests")}
        assert "id" in columns

        # Downgrade to 0034
        command.downgrade(config, "0034_episode_watched_by")
        tables = inspect(engine).get_table_names()
        assert "requests" not in tables

        # Upgrade back to head
        command.upgrade(config, "head")
        tables = inspect(engine).get_table_names()
        assert "requests" in tables
