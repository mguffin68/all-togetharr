"""Task 47a: Jellyfin item sync — path mapping, client, sync, jobs, API."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import all_togetharr.catalog.models
import all_togetharr.platform.jobs.models
from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.main import create_app
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.jobs import refresh_media_server
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.routes import get_jellyfin_factory
from all_togetharr.media_server.service import to_app_path, to_jellyfin_path
from all_togetharr.media_server.sync import sync_media_server
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "jellyfin-api-key-abcde"
BASE_URL = "http://jellyfin.example.com"
PUBLIC_URL = "https://jellyfin.example.com"
PASSWORD = "correct horse battery"

FIXTURES = Path(__file__).parent / "fixtures" / "jellyfin"
USERS_FIXTURE = FIXTURES / "users.json"
MOVIES_FIXTURE = FIXTURES / "items_movies.json"
PLAYED_ADMIN_FIXTURE = FIXTURES / "user_items_played_admin.json"
PLAYED_EMPTY_FIXTURE = FIXTURES / "user_items_played_empty.json"

ADMIN_ID = "9b2418789e554a568ad12cb54ef4122c"
VIEWER2_ID = "be8d359ac7414405a70158f52205e106"
MOVIE_ID = "c48c70ab523f38b7fe9e68f7541ae817"
MOVIE_PATH = "/data/media/movies/E2E Movie (2020)/E2E Movie (2020) [Bluray-1080p].mkv"

MEDIA_URL = "/api/v1/media-server"
TITLES_URL = "/api/v1/titles"


def load_fixture(name):
    with open(name) as f:
        return json.load(f)


def make_transport(*, fail_users=False):
    users = load_fixture(USERS_FIXTURE)
    movies = load_fixture(MOVIES_FIXTURE)
    played = {
        ADMIN_ID: load_fixture(PLAYED_ADMIN_FIXTURE),
        VIEWER2_ID: load_fixture(PLAYED_EMPTY_FIXTURE),
    }

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        params = req.url.params
        if path == "/Users":
            if fail_users:
                return httpx.Response(500)
            return httpx.Response(200, json=users)
        if path == "/Items":
            assert params["Recursive"] == "true"
            assert params["IncludeItemTypes"] in ("Movie", "Episode")
            assert params["Fields"] == "Path"
            assert "IsPlayed" not in params
            return httpx.Response(200, json=movies)
        if path.startswith("/Users/") and path.endswith("/Items"):
            user_id = path.split("/")[2]
            assert params["Recursive"] == "true"
            assert params["IncludeItemTypes"] in ("Movie", "Movie,Episode")
            assert params["Fields"] == "Path"
            assert params["IsPlayed"] == "true"
            empty = {"Items": [], "TotalRecordCount": 0, "StartIndex": 0}
            return httpx.Response(200, json=played.get(user_id, empty))
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def client_factory_for(transport):
    return lambda u, k: JellyfinClient(u, k, transport=transport)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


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
    config = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        **kwargs,
    )
    db_session.add(config)
    db_session.commit()
    db_session.refresh(config)
    return config


def make_title(db_session, name="E2E Movie (2020)", watched_by=None):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=12345,
        name=name,
        year=2020,
        status=TitleStatus.AVAILABLE,
        watched_by=watched_by or [],
    )
    db_session.add(title)
    db_session.commit()
    db_session.refresh(title)
    return title


def make_file(db_session, title, path, jellyfin_item_id=None):
    file = MediaFile(title_id=title.id, path=path, size=1000, jellyfin_item_id=jellyfin_item_id)
    db_session.add(file)
    db_session.commit()
    db_session.refresh(file)
    return file


def login_as(client, role, name=None):
    if name is None:
        name = f"User-{role.value}"
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Path mapping helpers
# ---------------------------------------------------------------------------


def test_to_jellyfin_path_longest_prefix_wins():
    mappings = [
        {"app_path": "/movies", "jellyfin_path": "/data/media/movies"},
        {"app_path": "/movies/2020", "jellyfin_path": "/data/media/movies/2020"},
    ]
    assert (
        to_jellyfin_path("/movies/2020/Movie/movie.mkv", mappings)
        == "/data/media/movies/2020/Movie/movie.mkv"
    )


def test_to_jellyfin_path_component_boundary():
    mappings = [{"app_path": "/data/media", "jellyfin_path": "/mnt/media"}]
    assert to_jellyfin_path("/data/media2/movie.mkv", mappings) == "/data/media2/movie.mkv"
    assert to_jellyfin_path("/data/media/movie.mkv", mappings) == "/mnt/media/movie.mkv"


def test_to_jellyfin_path_no_match_unchanged():
    mappings = [{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}]
    assert to_jellyfin_path("/other/movie.mkv", mappings) == "/other/movie.mkv"


def test_to_app_path_longest_prefix_wins():
    mappings = [
        {"app_path": "/movies", "jellyfin_path": "/data/media/movies"},
        {"app_path": "/movies/2020", "jellyfin_path": "/data/media/movies/2020"},
    ]
    assert (
        to_app_path("/data/media/movies/2020/Movie/movie.mkv", mappings)
        == "/movies/2020/Movie/movie.mkv"
    )


def test_to_app_path_component_boundary_and_no_match():
    mappings = [{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}]
    assert to_app_path("/data/media/movies2/movie.mkv", mappings) == "/data/media/movies2/movie.mkv"
    assert to_app_path("/other/movie.mkv", mappings) == "/other/movie.mkv"


def test_path_helpers_strip_trailing_slashes():
    mappings = [{"app_path": "/movies/", "jellyfin_path": "/data/media/movies/"}]
    assert to_jellyfin_path("/movies/movie.mkv", mappings) == "/data/media/movies/movie.mkv"
    assert to_app_path("/data/media/movies/movie.mkv", mappings) == "/movies/movie.mkv"


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------


def test_sync_matches_file_and_title(db_session, secret_box):
    make_config(db_session, secret_box)
    title = make_title(db_session)
    file = make_file(db_session, title, MOVIE_PATH)

    result = sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    assert result == {"matched": 1, "unmatched": 0, "users": 2, "episodes": 0}
    db_session.refresh(file)
    assert file.jellyfin_item_id == MOVIE_ID
    db_session.refresh(title)
    assert title.watched_by == ["admin"]



def test_sync_with_path_mapping(db_session, secret_box):
    make_config(
        db_session,
        secret_box,
        path_mappings=[{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}],
    )
    title = make_title(db_session)
    file = make_file(
        db_session,
        title,
        "/movies/E2E Movie (2020)/E2E Movie (2020) [Bluray-1080p].mkv",
    )

    result = sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    assert result == {"matched": 1, "unmatched": 0, "users": 2, "episodes": 0}
    db_session.refresh(file)
    assert file.jellyfin_item_id == MOVIE_ID
    db_session.refresh(title)
    assert title.watched_by == ["admin"]



def test_sync_clears_stale_ids_and_unmatched_titles(db_session, secret_box):
    make_config(db_session, secret_box)
    title = make_title(db_session, name="Unknown Movie", watched_by=["stale-user"])
    file = make_file(
        db_session,
        title,
        "/data/media/movies/Unknown/Unknown.mkv",
        jellyfin_item_id="stale-id",
    )

    result = sync_media_server(
        db_session,
        secret_box=secret_box,
        client_factory=client_factory_for(make_transport()),
    )

    assert result == {"matched": 0, "unmatched": 1, "users": 2, "episodes": 0}
    db_session.refresh(file)
    assert file.jellyfin_item_id is None
    db_session.refresh(title)
    assert title.watched_by == []


def test_sync_failure_records_failure_and_keeps_data(db_session, secret_box):
    config = make_config(db_session, secret_box)
    title = make_title(db_session, watched_by=["stale-user"])
    file = make_file(db_session, title, MOVIE_PATH, jellyfin_item_id="stale-id")

    with pytest.raises(JellyfinError, match="unreachable"):
        sync_media_server(
            db_session,
            secret_box=secret_box,
            client_factory=client_factory_for(make_transport(fail_users=True)),
        )

    db_session.expire_all()
    stored_file = db_session.get(MediaFile, file.id)
    assert stored_file.jellyfin_item_id == "stale-id"
    stored_title = db_session.get(Title, title.id)
    assert stored_title.watched_by == ["stale-user"]
    stored_config = db_session.get(MediaServerModel, config.id)
    assert stored_config.consecutive_failures >= 1
    assert stored_config.last_error_kind == "unreachable"


def test_sync_skipped_without_config(db_session, secret_box):
    result = sync_media_server(db_session, secret_box=secret_box)
    assert result == {"skipped": True}


def test_sync_skipped_when_disabled(db_session, secret_box):
    make_config(db_session, secret_box, enabled=False)
    result = sync_media_server(db_session, secret_box=secret_box)
    assert result == {"skipped": True}


def test_sync_skipped_on_decrypt_failure(db_session, secret_box):
    config = MediaServerModel(
        kind="jellyfin",
        base_url=BASE_URL,
        api_key_encrypted="garbage-ciphertext",
        enabled=True,
    )
    db_session.add(config)
    db_session.commit()

    result = sync_media_server(db_session, secret_box=secret_box)

    assert result == {"skipped": True}
    db_session.expire_all()
    stored = db_session.get(MediaServerModel, config.id)
    assert stored.last_error_kind == "unauthorized"
    assert stored.consecutive_failures >= 1


# ---------------------------------------------------------------------------
# Refresh job
# ---------------------------------------------------------------------------


def test_refresh_sends_mapped_path(db_session, secret_box):
    make_config(
        db_session,
        secret_box,
        path_mappings=[{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}],
    )
    received = []

    class MockClient:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def refresh_path(self, path):
            received.append(path)

        def close(self):
            pass

    refresh_media_server(
        db_session,
        {"path": "/movies/E2E Movie (2020)/x.mkv"},
        secret_box=secret_box,
        client_factory=lambda u, k: MockClient(),
    )

    assert received == ["/data/media/movies/E2E Movie (2020)/x.mkv"]


def test_refresh_enqueues_jellyfin_sync_after_success(db_session, secret_box):
    make_config(db_session, secret_box)

    class MockClient:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def refresh_path(self, path):
            pass

        def close(self):
            pass

    before = datetime.now(UTC)
    refresh_media_server(
        db_session,
        {"path": "/movies/x.mkv"},
        secret_box=secret_box,
        client_factory=lambda u, k: MockClient(),
    )
    after = datetime.now(UTC)

    jobs = db_session.query(all_togetharr.platform.jobs.models.Job).filter_by(
        name="jellyfin_sync"
    ).all()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.max_attempts == 1
    assert (
        before + timedelta(minutes=1, seconds=30)
        < job.run_at
        < after + timedelta(minutes=2, seconds=30)
    )


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------


def test_put_media_server_round_trips_path_mappings_and_public_url(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "path_mappings": [{"app_path": "/movies/", "jellyfin_path": "/data/media/movies/"}],
            "public_url": "https://jellyfin.example.com/",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["path_mappings"] == [
            {"app_path": "/movies", "jellyfin_path": "/data/media/movies"}
        ]
        assert body["public_url"] == "https://jellyfin.example.com"

        resp = client.get(MEDIA_URL)
        assert resp.status_code == 200
        body = resp.json()
        assert body["path_mappings"] == [
            {"app_path": "/movies", "jellyfin_path": "/data/media/movies"}
        ]
        assert body["public_url"] == "https://jellyfin.example.com"

        # Omitted fields are kept
        resp = client.put(MEDIA_URL, json={"base_url": "http://new.example.com"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["path_mappings"] == [
            {"app_path": "/movies", "jellyfin_path": "/data/media/movies"}
        ]
        assert body["public_url"] == "https://jellyfin.example.com"


def test_put_media_server_public_url_null_clears_it(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "public_url": PUBLIC_URL,
        })
        assert resp.status_code == 200
        assert resp.json()["public_url"] == PUBLIC_URL

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "public_url": None,
        })
        assert resp.status_code == 200
        assert resp.json()["public_url"] is None

        resp = client.get(MEDIA_URL)
        assert resp.status_code == 200
        assert resp.json()["public_url"] is None


def test_put_media_server_public_url_omitted_keeps_value(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "public_url": PUBLIC_URL,
        })
        assert resp.status_code == 200
        assert resp.json()["public_url"] == PUBLIC_URL

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
        })
        assert resp.status_code == 200
        assert resp.json()["public_url"] == PUBLIC_URL

        resp = client.get(MEDIA_URL)
        assert resp.status_code == 200
        assert resp.json()["public_url"] == PUBLIC_URL


def test_put_media_server_path_mappings_null_clears_it(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "path_mappings": [{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}],
        })
        assert resp.status_code == 200
        assert resp.json()["path_mappings"] == [
            {"app_path": "/movies", "jellyfin_path": "/data/media/movies"}
        ]

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "path_mappings": None,
        })
        assert resp.status_code == 200
        assert resp.json()["path_mappings"] == []


def test_put_media_server_rejects_relative_path(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "path_mappings": [{"app_path": "movies", "jellyfin_path": "/data/media/movies"}],
        })
        assert resp.status_code == 422


def test_put_media_server_rejects_non_http_public_url(settings):
    with TestClient(create_app(settings)) as client:
        login_as(client, Role.ADMIN)

        resp = client.put(MEDIA_URL, json={
            "base_url": BASE_URL,
            "api_key": API_KEY,
            "public_url": "ftp://jellyfin.example.com",
        })
        assert resp.status_code == 422


def _create_title_with_file(client, *, jellyfin_item_id=MOVIE_ID, watched_by=None):
    with client.app.state.session_factory() as db_session:
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="E2E Movie (2020)",
            year=2020,
            status=TitleStatus.AVAILABLE,
            watched_by=watched_by or [],
        )
        db_session.add(title)
        db_session.flush()
        file = MediaFile(
            title_id=title.id,
            path=MOVIE_PATH,
            size=1000,
            jellyfin_item_id=jellyfin_item_id,
        )
        db_session.add(file)
        db_session.commit()
        db_session.refresh(title)
        return title.id


def test_get_title_jellyfin_url_uses_public_url(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
        "public_url": PUBLIC_URL,
    })
    title_id = _create_title_with_file(client)

    resp = client.get(f"{TITLES_URL}/{title_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["jellyfin_url"] == f"{PUBLIC_URL}/web/#/details?id={MOVIE_ID}"


def test_get_title_jellyfin_url_uses_base_url_when_public_url_missing(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })
    title_id = _create_title_with_file(client)

    resp = client.get(f"{TITLES_URL}/{title_id}")
    assert resp.status_code == 200
    assert resp.json()["jellyfin_url"] == f"{BASE_URL}/web/#/details?id={MOVIE_ID}"


def test_get_title_jellyfin_url_null_without_matched_file(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })
    title_id = _create_title_with_file(client, jellyfin_item_id=None)

    resp = client.get(f"{TITLES_URL}/{title_id}")
    assert resp.status_code == 200
    assert resp.json()["jellyfin_url"] is None


def test_get_title_jellyfin_url_null_when_disabled(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
        "enabled": False,
    })
    title_id = _create_title_with_file(client)

    resp = client.get(f"{TITLES_URL}/{title_id}")
    assert resp.status_code == 200
    assert resp.json()["jellyfin_url"] is None


def test_get_title_includes_watched_by(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })
    title_id = _create_title_with_file(client, watched_by=["admin"])

    resp = client.get(f"{TITLES_URL}/{title_id}")
    assert resp.status_code == 200
    assert resp.json()["watched_by"] == ["admin"]


def test_sync_endpoint_returns_counts(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })
    _create_title_with_file(client)

    transport = make_transport()
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: client_factory_for(transport)
    try:
        resp = client.post(f"{MEDIA_URL}/sync")
    finally:
        client.app.dependency_overrides.pop(get_jellyfin_factory, None)

    assert resp.status_code == 200
    body = resp.json()
    assert body["matched"] == 1
    assert body["unmatched"] == 0
    assert body["users"] == 2
    assert body["episodes"] == 0
    assert body["skipped"] is False


def test_sync_endpoint_viewer_gets_403(client):
    login_as(client, Role.VIEWER)
    resp = client.post(f"{MEDIA_URL}/sync")
    assert resp.status_code == 403


def test_sync_endpoint_502_on_failure(client):
    login_as(client, Role.ADMIN)
    client.put(MEDIA_URL, json={
        "base_url": BASE_URL,
        "api_key": API_KEY,
    })

    transport = make_transport(fail_users=True)
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: client_factory_for(transport)
    try:
        resp = client.post(f"{MEDIA_URL}/sync")
    finally:
        client.app.dependency_overrides.pop(get_jellyfin_factory, None)

    assert resp.status_code == 502
    assert resp.json()["detail"] == "unreachable"
