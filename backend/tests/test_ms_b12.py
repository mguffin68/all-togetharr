"""Stage 3 B12/B13: choose the media server client by server kind."""

import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import MediaFile, Title, TitleStatus, TitleType
from all_togetharr.media_server import jobs as jobs_mod
from all_togetharr.media_server import servers as servers_mod
from all_togetharr.media_server import sync as sync_mod
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.servers import build_client
from all_togetharr.media_server.silo import SiloClient
from all_togetharr.media_server.silo_ids import to_dashed
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "server-api-key-abcde"
JELLYFIN_URL = "http://jellyfin.test:8096"
SILO_URL = "http://silo-compat.test:8098"
SILO_NATIVE_URL = "http://silo-native.test:8090"
USER_ID = "fedcba9876543210fedcba9876543210"
MOVIE_ID = "0123456789abcdef0123456789abcdef"
DASHED_MOVIE_ID = to_dashed(MOVIE_ID)


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def _make_config(db, secret_box, *, kind, **kwargs):
    defaults = {"base_url": JELLYFIN_URL, "native_url": None, "enabled": True}
    if kind == "silo":
        defaults.update(base_url=SILO_URL, native_url=SILO_NATIVE_URL)
    defaults.update(kwargs)
    config = MediaServer(
        kind=kind,
        base_url=defaults["base_url"],
        native_url=defaults["native_url"],
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=defaults["enabled"],
        path_mappings=defaults.get("path_mappings", []),
        is_active=True,
    )
    db.add(config)
    db.commit()
    db.refresh(config)
    return config


# ---------------------------------------------------------------------------
# build_client
# ---------------------------------------------------------------------------


def test_build_client_returns_jellyfin_client_with_transport():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json={"Version": "10.9.0"})

    server = SimpleNamespace(kind="jellyfin", base_url=JELLYFIN_URL, native_url=None)
    client = build_client(server, API_KEY, transport=httpx.MockTransport(handler))
    assert type(client) is JellyfinClient
    with client:
        assert client.system_info() == "10.9.0"
    assert requests[0].url.path == "/System/Info"
    assert requests[0].headers["Authorization"].endswith(f'Token="{API_KEY}"')


def test_build_client_returns_silo_client_with_transport():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/System/Info/Public":
            return httpx.Response(
                200,
                json={
                    "Id": "b2d9e6c9-1237-5add-a687-5dae547ece33",
                    "Version": "12.1.0",
                },
            )
        if req.url.path == "/Users/Me":
            return httpx.Response(200, json={"Id": USER_ID})
        return httpx.Response(404)

    server = SimpleNamespace(kind="silo", base_url=SILO_URL, native_url=SILO_NATIVE_URL)
    client = build_client(server, API_KEY, transport=httpx.MockTransport(handler))
    assert type(client) is SiloClient
    with client:
        assert client.system_info() == "12.1.0"
    assert [req.url.path for req in requests] == ["/System/Info/Public", "/Users/Me"]


def test_build_client_passes_native_url_to_silo_client():
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.host == "silo-compat.test":
            return httpx.Response(
                302,
                headers={"Location": f"{SILO_NATIVE_URL}/images/poster.webp"},
            )
        if req.url.host == "silo-native.test":
            return httpx.Response(200, content=b"webp", headers={"Content-Type": "image/webp"})
        return httpx.Response(404)

    server = SimpleNamespace(kind="silo", base_url=SILO_URL, native_url=SILO_NATIVE_URL)
    client = build_client(server, API_KEY, transport=httpx.MockTransport(handler))
    with client:
        assert client.primary_image(MOVIE_ID) == (b"webp", "image/webp")
    assert len(requests) == 2
    assert requests[1].url == httpx.URL(f"{SILO_NATIVE_URL}/images/poster.webp")
    assert "authorization" not in requests[1].headers


def test_build_client_rejects_unknown_kind():
    with pytest.raises(ValueError):
        build_client(SimpleNamespace(kind="plex", base_url="http://plex"), API_KEY)
    with pytest.raises(ValueError):
        build_client(None, API_KEY)


# ---------------------------------------------------------------------------
# Jobs choose the client by active server kind
# ---------------------------------------------------------------------------


def _wrapped_build(monkeypatch, target_module, mock_transport, seen):
    real_build = servers_mod.build_client

    def wrapped(server, api_key, *, transport=None):
        assert transport is None
        seen.append((server.kind, server.base_url, api_key))
        return real_build(server, api_key, transport=mock_transport)

    monkeypatch.setattr(target_module, "build_client", wrapped)


def test_refresh_job_uses_silo_client_and_skips_full_refresh(db_session, secret_box, monkeypatch):
    config = _make_config(
        db_session,
        secret_box,
        kind="silo",
        path_mappings=[{"app_path": "/movies", "jellyfin_path": "/mnt/media/movies"}],
    )
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    seen: list[tuple[str, str, str]] = []
    _wrapped_build(monkeypatch, jobs_mod, httpx.MockTransport(handler), seen)

    jobs_mod.refresh_media_server(
        db_session,
        {"path": "/movies/Film (2020)/film.mkv"},
        secret_box=secret_box,
    )

    assert seen == [("silo", SILO_URL, API_KEY)]
    assert [req.method for req in requests] == ["POST"]
    assert [req.url.path for req in requests] == ["/Library/Media/Updated"]
    body = json.loads(requests[0].content.decode())
    assert body == {
        "Updates": [{"Path": "/mnt/media/movies/Film (2020)/film.mkv", "UpdateType": "Created"}]
    }
    assert all(req.url.path != "/Library/Refresh" for req in requests)
    assert all(req.headers["Authorization"].endswith(f'Token="{API_KEY}"') for req in requests)

    db_session.expire_all()
    stored = db_session.get(MediaServer, config.id)
    assert stored.last_error_kind is None
    assert stored.consecutive_failures == 0
    assert stored.last_success_at is not None
    jobs = db_session.query(Job).filter_by(name="jellyfin_sync").all()
    assert len(jobs) == 1
    assert jobs[0].max_attempts == 1


def test_refresh_job_uses_jellyfin_client_and_full_refresh(db_session, secret_box, monkeypatch):
    _make_config(db_session, secret_box, kind="jellyfin")
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    seen: list[tuple[str, str, str]] = []
    _wrapped_build(monkeypatch, jobs_mod, httpx.MockTransport(handler), seen)

    jobs_mod.refresh_media_server(
        db_session,
        {"path": "/data/media/movies/film.mkv"},
        secret_box=secret_box,
    )

    assert seen == [("jellyfin", JELLYFIN_URL, API_KEY)]
    assert [req.url.path for req in requests] == [
        "/Library/Media/Updated",
        "/Library/Refresh",
    ]
    jobs = db_session.query(Job).filter_by(name="jellyfin_sync").all()
    assert len(jobs) == 1


def test_refresh_job_keeps_existing_client_factory_argument(db_session, secret_box, monkeypatch):
    _make_config(db_session, secret_box, kind="silo")
    monkeypatch.setattr(
        jobs_mod,
        "build_client",
        lambda *a, **k: pytest.fail("client_factory must be used when given"),
    )
    received: list[str] = []

    class MockClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def refresh_path(self, path):
            received.append(path)

        def close(self):
            pass

    jobs_mod.refresh_media_server(
        db_session,
        {"path": "/movies/film.mkv"},
        secret_box=secret_box,
        client_factory=lambda u, k: MockClient(),
    )

    assert received == ["/movies/film.mkv"]


def test_refresh_job_logs_name_the_active_server(db_session, secret_box, monkeypatch, caplog):
    config = _make_config(db_session, secret_box, kind="silo")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    seen: list[tuple[str, str, str]] = []
    _wrapped_build(monkeypatch, jobs_mod, httpx.MockTransport(handler), seen)
    with caplog.at_level(logging.WARNING):
        with pytest.raises(JellyfinError):
            jobs_mod.refresh_media_server(
                db_session, {"path": "/media/film.mkv"}, secret_box=secret_box
            )
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "all_togetharr.jobs.jellyfin_refresh"
    ]
    assert "Silo refresh failed: unauthorized" in warnings
    assert all("Jellyfin" not in message for message in warnings)

    caplog.clear()
    config.api_key_encrypted = "not-valid-ciphertext"
    db_session.commit()
    with caplog.at_level(logging.WARNING):
        jobs_mod.refresh_media_server(
            db_session, {"path": "/media/film.mkv"}, secret_box=secret_box
        )
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.name == "all_togetharr.jobs.jellyfin_refresh"
    ]
    assert "Silo: decrypt failed, not retrying" in warnings


# ---------------------------------------------------------------------------
# Sync while Silo is active is skipped until B10, and chooses the client
# ---------------------------------------------------------------------------


def _add_movie_file(db, *, path="/movies/Film.mkv", item_id="stale-id"):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=12345,
        name="Film",
        year=2020,
        status=TitleStatus.AVAILABLE,
        jellyfin_item_id="stale-series",
        watched_by=["Old"],
    )
    db.add(title)
    db.flush()
    media_file = MediaFile(
        title_id=title.id,
        path=path,
        size=100,
        jellyfin_item_id=item_id,
    )
    db.add(media_file)
    db.commit()
    return title, media_file


def test_sync_with_silo_active_decrypt_failure_skips_without_client_or_writes(
    db_session, secret_box, monkeypatch
):
    config = _make_config(db_session, secret_box, kind="silo")
    title, media_file = _add_movie_file(db_session)
    config.api_key_encrypted = "not-even-valid-ciphertext"
    db_session.commit()
    called: list[object] = []
    monkeypatch.setattr(
        sync_mod,
        "build_client",
        lambda *a, **k: called.append(a) or pytest.fail("build_client called"),
    )

    def fail_factory(u, k):
        called.append((u, k))
        pytest.fail("client factory called")

    result = sync_mod.sync_media_server(
        db_session, secret_box=secret_box, client_factory=fail_factory
    )

    assert result == {"skipped": True}
    assert called == []
    db_session.expire_all()
    stored_file = db_session.get(MediaFile, media_file.id)
    stored_title = db_session.get(Title, title.id)
    stored_config = db_session.get(MediaServer, config.id)
    assert stored_file.jellyfin_item_id == "stale-id"
    assert stored_title.jellyfin_item_id == "stale-series"
    assert stored_title.watched_by == ["Old"]
    assert stored_config.last_error_kind == "unauthorized"
    assert stored_config.consecutive_failures == 1
    assert stored_config.last_success_at is None
    assert db_session.query(Job).count() == 0


def test_sync_with_jellyfin_active_builds_jellyfin_client_by_default(
    db_session, secret_box, monkeypatch
):
    _make_config(
        db_session,
        secret_box,
        kind="jellyfin",
        path_mappings=[{"app_path": "/movies", "jellyfin_path": "/data/media/movies"}],
    )
    title, media_file = _add_movie_file(db_session)
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Items":
            item_type = req.url.params["IncludeItemTypes"]
            if item_type == "Movie":
                items = [{"Id": MOVIE_ID, "Path": "/data/media/movies/Film.mkv"}]
            else:
                items = []
            return httpx.Response(200, json={"Items": items, "TotalRecordCount": len(items)})
        if req.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": USER_ID, "Name": "Person"}])
        if req.url.path == f"/Users/{USER_ID}/Items":
            return httpx.Response(200, json={"Items": [{"Id": MOVIE_ID}], "TotalRecordCount": 1})
        return httpx.Response(404)

    seen: list[tuple[str, str, str]] = []
    _wrapped_build(monkeypatch, sync_mod, httpx.MockTransport(handler), seen)

    result = sync_mod.sync_media_server(db_session, secret_box=secret_box)

    assert seen == [("jellyfin", JELLYFIN_URL, API_KEY)]
    assert result == {"matched": 1, "unmatched": 0, "users": 1, "episodes": 0}
    db_session.expire_all()
    assert db_session.get(MediaFile, media_file.id).jellyfin_item_id == MOVIE_ID
    assert db_session.get(Title, title.id).watched_by == ["Person"]
    assert all(req.headers["Authorization"].endswith(f'Token="{API_KEY}"') for req in requests)


def test_sync_with_silo_disabled_also_skips(db_session, secret_box, monkeypatch):
    _make_config(db_session, secret_box, kind="silo", enabled=False)
    monkeypatch.setattr(
        sync_mod,
        "build_client",
        lambda *a, **k: pytest.fail("build_client called"),
    )
    assert sync_mod.sync_media_server(db_session, secret_box=secret_box) == {"skipped": True}


# ---------------------------------------------------------------------------
# main.py job handlers let the jobs choose the client
# ---------------------------------------------------------------------------


def test_main_refresh_handler_uses_active_silo_client(client, monkeypatch):
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(204)

    seen: list[str] = []
    real_build = servers_mod.build_client

    def wrapped(server, api_key, *, transport=None):
        seen.append(server.kind)
        return real_build(server, api_key, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(jobs_mod, "build_client", wrapped)
    with client.app.state.session_factory() as db:
        db.add(
            MediaServer(
                kind="silo",
                base_url=SILO_URL,
                native_url=SILO_NATIVE_URL,
                api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
                enabled=True,
                path_mappings=[],
                is_active=True,
            )
        )
        db.commit()
        refresh_handler = client.app.state.job_runner._handlers["jellyfin_refresh"]
        refresh_handler(db, {"path": "/data/media/movies/film.mkv"})
        assert db.query(Job).filter_by(name="jellyfin_sync").count() == 1

    assert seen == ["silo"]
    assert [req.url.path for req in requests] == ["/Library/Media/Updated"]


def test_main_sync_handler_uses_silo_client_through_build_client(client, monkeypatch):
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Items":
            return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
        return httpx.Response(404)

    seen: list[str] = []
    real_build = servers_mod.build_client

    def wrapped(server, api_key, *, transport=None):
        seen.append(server.kind)
        return real_build(server, api_key, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(sync_mod, "build_client", wrapped)
    with client.app.state.session_factory() as db:
        db.add(
            MediaServer(
                kind="silo",
                base_url=SILO_URL,
                native_url=SILO_NATIVE_URL,
                api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
                enabled=True,
                path_mappings=[],
                is_active=True,
            )
        )
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="Film",
            status=TitleStatus.AVAILABLE,
        )
        db.add(title)
        db.flush()
        media_file = MediaFile(
            title_id=title.id,
            path="/data/media/movies/film.mkv",
            size=100,
            jellyfin_item_id="stale-id",
        )
        db.add(media_file)
        db.commit()
        sync_handler = client.app.state.job_runner._handlers["jellyfin_sync"]
        sync_handler(db, {})
        db.expire_all()
        assert db.get(MediaFile, media_file.id).jellyfin_item_id is None

    assert seen == ["silo"]
    assert [req.url.path for req in requests] == ["/Items", "/Items", "/Items"]


def test_main_sync_handler_uses_jellyfin_client_through_build_client(client, monkeypatch):
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Items":
            if req.url.params["IncludeItemTypes"] == "Movie":
                items = [{"Id": MOVIE_ID, "Path": "/data/media/movies/film.mkv"}]
            else:
                items = []
            return httpx.Response(200, json={"Items": items, "TotalRecordCount": len(items)})
        if req.url.path == "/Users":
            return httpx.Response(200, json=[{"Id": USER_ID, "Name": "Person"}])
        if req.url.path == f"/Users/{USER_ID}/Items":
            return httpx.Response(200, json={"Items": [{"Id": MOVIE_ID}], "TotalRecordCount": 1})
        return httpx.Response(404)

    seen: list[str] = []
    real_build = servers_mod.build_client

    def wrapped(server, api_key, *, transport=None):
        seen.append(server.kind)
        return real_build(server, api_key, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(sync_mod, "build_client", wrapped)
    with client.app.state.session_factory() as db:
        db.add(
            MediaServer(
                kind="jellyfin",
                base_url=JELLYFIN_URL,
                api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
                enabled=True,
                path_mappings=[],
                is_active=True,
            )
        )
        title = Title(
            type=TitleType.MOVIE,
            tmdb_id=12345,
            name="Film",
            status=TitleStatus.AVAILABLE,
        )
        db.add(title)
        db.flush()
        media_file = MediaFile(
            title_id=title.id,
            path="/data/media/movies/film.mkv",
            size=100,
        )
        db.add(media_file)
        db.commit()
        sync_handler = client.app.state.job_runner._handlers["jellyfin_sync"]
        sync_handler(db, {})
        db.expire_all()
        assert db.get(MediaFile, media_file.id).jellyfin_item_id == MOVIE_ID

    assert seen == ["jellyfin"]
    assert [req.url.path for req in requests] == [
        "/Items",
        "/Items",
        "/Users",
        f"/Users/{USER_ID}/Items",
    ]
