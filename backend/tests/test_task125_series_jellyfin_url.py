"""Tests for issue #125: series-level Jellyfin item ID and jellyfin_url."""

import importlib
import os

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from cryptography.fernet import Fernet
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    RootFolder,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError, _parse_series_id
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.sync import sync_media_server
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config, run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "jellyfin-api-key-125"
BASE_URL = "http://jellyfin.internal:8096/"
PUBLIC_URL = "https://jellyfin.example.test/"
PASSWORD = "correct horse battery"

_INSERT_TITLE_ROW = """
INSERT INTO titles (type, tmdb_id, name, status, monitored, tags, watched_by,
  minimum_availability, added_at)
VALUES ('series', 1396, 'Breaking Bad', 'available', 1, '[]', '[]', 'released',
        '2026-01-01 00:00:00')
"""


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _db_url(tmp_path):
    return f"sqlite:///{tmp_path / 't.db'}"


def _alembic_cfg(tmp_path, monkeypatch):
    url = _db_url(tmp_path)
    monkeypatch.setenv("DATABASE_URL", url)
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    return cfg


def _engine(tmp_path):
    return create_engine(_db_url(tmp_path))


def _login_as(client, role: Role, name: str):
    with client.app.state.session_factory() as db:
        create_user(db, name, role, password=PASSWORD)
        db.commit()
    resp = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert resp.status_code == 200


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'sync.db'}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


def _make_media_server(
    db,
    secret_box,
    *,
    enabled=True,
    base_url=BASE_URL,
    public_url=None,
    path_mappings=None,
):
    server = MediaServerModel(
        kind="jellyfin",
        base_url=base_url,
        public_url=public_url,
        api_key_encrypted=secret_box.encrypt(API_KEY),
        enabled=enabled,
        path_mappings=path_mappings or [],
    )
    db.add(server)
    db.commit()
    db.refresh(server)
    return server


def _make_series(
    db,
    tmdb_id: int,
    name: str,
    *,
    jellyfin_item_id: str | None = None,
    status=TitleStatus.AVAILABLE,
):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        status=status,
        jellyfin_item_id=jellyfin_item_id,
    )
    db.add(title)
    db.flush()
    season = Season(title_id=title.id, season_number=1)
    db.add(season)
    db.flush()
    return title, season


def _make_episode_file(
    db,
    title: Title,
    episode_number: int,
    path: str,
    *,
    jellyfin_item_id: str | None = None,
    season_number: int = 1,
):
    mf = MediaFile(title_id=title.id, path=path, size=1024, jellyfin_item_id=jellyfin_item_id)
    db.add(mf)
    db.flush()
    ep = Episode(
        title_id=title.id,
        season_number=season_number,
        episode_number=episode_number,
        name=f"Ep {episode_number}",
        file_id=mf.id,
    )
    db.add(ep)
    db.flush()
    return mf, ep


def _make_sync_transport(
    *,
    movies=None,
    episodes=None,
    users=None,
    played_by_user=None,
    fail_status: int | None = None,
):
    movies = movies or []
    episodes = episodes or []
    users = users or []
    played_by_user = played_by_user or {}

    def handler(req: httpx.Request) -> httpx.Response:
        if fail_status is not None:
            return httpx.Response(fail_status)
        path = req.url.path
        params = req.url.params
        if path == "/Items":
            assert params["Recursive"] == "true"
            assert params["Fields"] == "Path"
            assert "IsPlayed" not in params
            if params["IncludeItemTypes"] == "Movie":
                return httpx.Response(200, json={"Items": movies})
            if params["IncludeItemTypes"] == "Episode":
                return httpx.Response(200, json={"Items": episodes})
            return httpx.Response(400)
        if path == "/Users":
            return httpx.Response(200, json=users)
        if path.startswith("/Users/") and path.endswith("/Items"):
            uid = path.split("/")[2]
            return httpx.Response(200, json={"Items": played_by_user.get(uid, [])})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _factory_for(transport):
    return lambda url, key: JellyfinClient(url, key, transport=transport)


# ---------------------------------------------------------------------------
# 1. Alembic migration 0050_title_jellyfin_item_id
# ---------------------------------------------------------------------------


def test_upgrade_adds_nullable_string_column(tmp_path, monkeypatch):
    cfg = _alembic_cfg(tmp_path, monkeypatch)
    command.upgrade(cfg, "0050_title_jellyfin_item_id")
    engine = _engine(tmp_path)
    columns = inspect(engine).get_columns("titles")
    col = next(c for c in columns if c["name"] == "jellyfin_item_id")
    assert col["nullable"] is True
    assert isinstance(col["type"], sa.String)
    assert col["type"].length == 64


def test_existing_rows_keep_null(tmp_path, monkeypatch):
    cfg = _alembic_cfg(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0049_indexer_events_error_message")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_TITLE_ROW))
    command.upgrade(cfg, "0050_title_jellyfin_item_id")
    with engine.begin() as conn:
        row = conn.execute(
            text("SELECT jellyfin_item_id, name FROM titles WHERE tmdb_id=1396")
        ).one()
    assert row == (None, "Breaking Bad")


def test_column_stores_a_value(tmp_path, monkeypatch):
    cfg = _alembic_cfg(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0050_title_jellyfin_item_id")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_TITLE_ROW))
        conn.execute(
            text("UPDATE titles SET jellyfin_item_id='a1b2c3d4' WHERE tmdb_id=1396")
        )
        val = conn.execute(
            text("SELECT jellyfin_item_id FROM titles WHERE tmdb_id=1396")
        ).scalar()
    assert val == "a1b2c3d4"


def test_downgrade_drops_column_and_reupgrades(tmp_path, monkeypatch):
    cfg = _alembic_cfg(tmp_path, monkeypatch)
    engine = _engine(tmp_path)
    command.upgrade(cfg, "0050_title_jellyfin_item_id")
    with engine.begin() as conn:
        conn.execute(text(_INSERT_TITLE_ROW))
        conn.execute(
            text("UPDATE titles SET jellyfin_item_id='ser-123' WHERE tmdb_id=1396")
        )
    command.downgrade(cfg, "0049_indexer_events_error_message")
    columns = inspect(engine).get_columns("titles")
    assert "jellyfin_item_id" not in [c["name"] for c in columns]
    with engine.begin() as conn:
        name = conn.execute(text("SELECT name FROM titles WHERE tmdb_id=1396")).scalar()
    assert name == "Breaking Bad"

    command.upgrade(cfg, "head")
    columns_after = inspect(engine).get_columns("titles")
    assert "jellyfin_item_id" in [c["name"] for c in columns_after]


def test_revision_chain():
    mod = importlib.import_module(
        "all_togetharr.migrations.versions.0050_title_jellyfin_item_id"
    )
    assert mod.revision == "0050_title_jellyfin_item_id"
    assert mod.down_revision == "0049_indexer_events_error_message"


def test_model_has_jellyfin_item_id():
    col = Title.__table__.c.jellyfin_item_id
    assert col.nullable is True
    assert isinstance(col.type, sa.String)
    assert col.type.length == 64


def test_model_matches_migration(tmp_path, monkeypatch):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    import all_togetharr.models  # noqa: F401
    from all_togetharr.platform.db import Base

    cfg = _alembic_cfg(tmp_path, monkeypatch)
    command.upgrade(cfg, "head")
    with _engine(tmp_path).connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert not [d for d in diff if "jellyfin_item_id" in repr(d)]


# ---------------------------------------------------------------------------
# 2. _parse_series_id & JellyfinClient.list_episodes / list_movies
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a" * 32, "a" * 32),
        ("  series-001  ", "series-001"),
        ("jf_series_1", "jf_series_1"),
        ("550e8400-e29b-41d4-a716-446655440000", "550e8400-e29b-41d4-a716-446655440000"),
        ("x" * 64, "x" * 64),
        ("x" * 65, None),
        ("", None),
        ("   ", None),
        (None, None),
        (12345, None),
        (True, None),
        ("abc def", None),
        ("abc?x=1", None),
        ("abc#frag", None),
        ("abc&bar=2", None),
        ("abc/def", None),
        ("abc\\def", None),
    ],
)
def test_parse_series_id(raw, expected):
    assert _parse_series_id(raw) == expected


def test_list_episodes_extracts_series_id_and_list_movies_unchanged():
    transport = _make_sync_transport(
        movies=[{"Id": "m-1", "Path": "/movies/a.mkv", "SeriesId": "ignored"}],
        episodes=[
            {"Id": "ep-1", "Path": "/tv/s/s01e01.mkv", "SeriesId": "  ser-001 "},
            {"Id": "ep-2", "Path": "/tv/s/s01e02.mkv"},
            {"Id": "ep-3", "Path": "/tv/s/s01e03.mkv", "SeriesId": "bad?id=1"},
        ],
    )
    with JellyfinClient(BASE_URL, API_KEY, transport=transport) as client:
        assert client.list_movies() == [{"id": "m-1", "path": "/movies/a.mkv"}]
        assert client.list_episodes() == [
            {"id": "ep-1", "path": "/tv/s/s01e01.mkv", "series_id": "ser-001"},
            {"id": "ep-2", "path": "/tv/s/s01e02.mkv", "series_id": None},
            {"id": "ep-3", "path": "/tv/s/s01e03.mkv", "series_id": None},
        ]


# ---------------------------------------------------------------------------
# 3. sync_media_server() series ID persistence & clearing
# ---------------------------------------------------------------------------


def test_sync_stores_series_id_with_path_mappings_and_leaves_movies_null(db_session, secret_box):
    _make_media_server(
        db_session,
        secret_box,
        path_mappings=[
            {"app_path": "/tv", "jellyfin_path": "/jf/tv"},
            {"app_path": "/movies", "jellyfin_path": "/jf/movies"},
        ],
    )
    series, _ = _make_series(db_session, 100, "Andor")
    _make_episode_file(db_session, series, 1, "/tv/Andor/s01e01.mkv")
    movie = Title(type=TitleType.MOVIE, tmdb_id=200, name="Arrival", status=TitleStatus.AVAILABLE)
    db_session.add(movie)
    db_session.flush()
    movie_file = MediaFile(title_id=movie.id, path="/movies/Arrival.mkv", size=10)
    db_session.add(movie_file)
    db_session.commit()

    transport = _make_sync_transport(
        movies=[{"Id": "jf-mov-1", "Path": "/jf/movies/Arrival.mkv"}],
        episodes=[
            {
                "Id": "jf-ep-1",
                "Path": "/jf/tv/Andor/s01e01.mkv",
                "SeriesId": "jf-ser-andor",
            }
        ],
    )
    result = sync_media_server(
        db_session, secret_box=secret_box, client_factory=_factory_for(transport)
    )

    assert result == {"matched": 2, "unmatched": 0, "users": 0, "episodes": 1}
    db_session.refresh(series)
    db_session.refresh(movie)
    db_session.refresh(movie_file)
    assert series.jellyfin_item_id == "jf-ser-andor"
    assert movie.jellyfin_item_id is None
    assert movie_file.jellyfin_item_id == "jf-mov-1"


def test_sync_picks_lowest_file_id_and_skips_missing_series_id(db_session, secret_box):
    _make_media_server(db_session, secret_box)
    series, _ = _make_series(db_session, 101, "Severance")
    # Lowest file id matches an episode with no SeriesId -> must be skipped.
    _make_episode_file(db_session, series, 1, "/tv/Sev/s01e01.mkv")
    # Second file id matches ser-first -> must win over third file id (ser-second).
    _make_episode_file(db_session, series, 2, "/tv/Sev/s01e02.mkv")
    _make_episode_file(db_session, series, 3, "/tv/Sev/s01e03.mkv")
    db_session.commit()

    transport = _make_sync_transport(
        episodes=[
            {"Id": "ep-1", "Path": "/tv/Sev/s01e01.mkv"},
            {"Id": "ep-2", "Path": "/tv/Sev/s01e02.mkv", "SeriesId": "ser-first"},
            {"Id": "ep-3", "Path": "/tv/Sev/s01e03.mkv", "SeriesId": "ser-second"},
        ],
    )
    sync_media_server(db_session, secret_box=secret_box, client_factory=_factory_for(transport))

    db_session.refresh(series)
    assert series.jellyfin_item_id == "ser-first"


def test_sync_clears_stale_series_id_when_unmatched(db_session, secret_box):
    _make_media_server(db_session, secret_box)
    series, _ = _make_series(db_session, 102, "Removed Show", jellyfin_item_id="old-ser-id")
    _make_episode_file(
        db_session, series, 1, "/tv/Removed/s01e01.mkv", jellyfin_item_id="old-ep-id"
    )
    db_session.commit()

    transport = _make_sync_transport(episodes=[])
    result = sync_media_server(
        db_session, secret_box=secret_box, client_factory=_factory_for(transport)
    )

    assert result == {"matched": 0, "unmatched": 1, "users": 0, "episodes": 0}
    db_session.refresh(series)
    assert series.jellyfin_item_id is None


def test_sync_preserves_series_id_on_jellyfin_error(db_session, secret_box):
    _make_media_server(db_session, secret_box)
    series, _ = _make_series(db_session, 103, "Keep Me", jellyfin_item_id="keep-ser-id")
    _make_episode_file(db_session, series, 1, "/tv/Keep/s01e01.mkv", jellyfin_item_id="keep-ep-id")
    db_session.commit()

    transport = _make_sync_transport(fail_status=500)
    with pytest.raises(JellyfinError):
        sync_media_server(db_session, secret_box=secret_box, client_factory=_factory_for(transport))

    db_session.refresh(series)
    assert series.jellyfin_item_id == "keep-ser-id"


# ---------------------------------------------------------------------------
# 4. DELETE /api/v1/titles/{id}/files/{file_id} clears last series file ID
# ---------------------------------------------------------------------------


def test_delete_series_files_clears_jellyfin_item_id_only_on_last_file(client, tmp_path):
    client.app.state.job_runner.stop()
    _login_as(client, Role.ADMIN, "Admin125")

    root_dir = tmp_path / "tv"
    os.makedirs(root_dir, exist_ok=True)
    ep1_path = root_dir / "Show" / "s01e01.mkv"
    ep2_path = root_dir / "Show" / "s01e02.mkv"
    ep1_path.parent.mkdir(parents=True, exist_ok=True)
    ep1_path.write_bytes(b"ep1")
    ep2_path.write_bytes(b"ep2")

    with client.app.state.session_factory() as db:
        db.add(RootFolder(path=str(root_dir)))
        series, _ = _make_series(db, 300, "Two Ep Show", jellyfin_item_id="ser-two-ep")
        mf1, _ = _make_episode_file(db, series, 1, str(ep1_path), jellyfin_item_id="ep-1")
        mf2, _ = _make_episode_file(db, series, 2, str(ep2_path), jellyfin_item_id="ep-2")
        db.commit()
        series_id, f1_id, f2_id = series.id, mf1.id, mf2.id

    # Deleting first of two files keeps title.jellyfin_item_id.
    resp1 = client.delete(f"/api/v1/titles/{series_id}/files/{f1_id}")
    assert resp1.status_code == 200
    with client.app.state.session_factory() as db:
        assert db.get(Title, series_id).jellyfin_item_id == "ser-two-ep"

    # Deleting the last remaining file clears title.jellyfin_item_id immediately.
    resp2 = client.delete(f"/api/v1/titles/{series_id}/files/{f2_id}")
    assert resp2.status_code == 200
    with client.app.state.session_factory() as db:
        assert db.get(Title, series_id).jellyfin_item_id is None


# ---------------------------------------------------------------------------
# 5. Catalog REST API: GET /api/v1/titles & GET /api/v1/titles/{id}
# ---------------------------------------------------------------------------


def test_series_jellyfin_url_exposed_for_viewer_and_preserves_invariants(client):
    _login_as(client, Role.VIEWER, "Viewer125")
    with client.app.state.session_factory() as db:
        _make_media_server(
            db,
            client.app.state.secret_box,
            base_url="http://jf.local:8096/",
            public_url="https://jf.public.test/",
        )
        synced, _ = _make_series(db, 401, "Synced Series", jellyfin_item_id="ser-synced-1")
        _make_episode_file(db, synced, 1, "/tv/s/s01e01.mkv", jellyfin_item_id="ep-synced-1")
        unsynced, _ = _make_series(db, 402, "Unsynced Series", jellyfin_item_id=None)
        injected, _ = _make_series(db, 403, "Injected Series", jellyfin_item_id="bad?id=1")
        movie = Title(
            type=TitleType.MOVIE,
            tmdb_id=404,
            name="Synced Movie",
            status=TitleStatus.AVAILABLE,
        )
        db.add(movie)
        db.flush()
        db.add(
            MediaFile(
                title_id=movie.id, path="/movies/m.mkv", size=100, jellyfin_item_id="mov-1"
            )
        )
        db.commit()
        synced_id, unsynced_id = synced.id, unsynced.id
        injected_id, movie_id = injected.id, movie.id

    list_resp = client.get("/api/v1/titles")
    assert list_resp.status_code == 200
    items = {item["id"]: item for item in list_resp.json()["items"]}
    assert items[synced_id]["jellyfin_url"] == "https://jf.public.test/web/#/details?id=ser-synced-1"
    assert items[unsynced_id]["jellyfin_url"] is None
    assert items[injected_id]["jellyfin_url"] is None
    assert items[movie_id]["jellyfin_url"] == "https://jf.public.test/web/#/details?id=mov-1"
    for item in items.values():
        assert "jellyfin_item_id" not in item

    detail_synced = client.get(f"/api/v1/titles/{synced_id}").json()
    assert detail_synced["jellyfin_url"] == "https://jf.public.test/web/#/details?id=ser-synced-1"
    assert detail_synced["jellyfin_item_id"] is None

    detail_movie = client.get(f"/api/v1/titles/{movie_id}").json()
    assert detail_movie["jellyfin_url"] == "https://jf.public.test/web/#/details?id=mov-1"
    assert detail_movie["jellyfin_item_id"] == "mov-1"


def test_series_jellyfin_url_falls_back_to_base_url_and_null_when_disabled(client):
    _login_as(client, Role.VIEWER, "Viewer125b")
    with client.app.state.session_factory() as db:
        series, _ = _make_series(db, 410, "Base URL Series", jellyfin_item_id="ser-base")
        db.commit()
        series_id = series.id

    # Unconfigured media server -> None
    assert client.get(f"/api/v1/titles/{series_id}").json()["jellyfin_url"] is None

    # Configured without public_url -> uses base_url stripped of trailing slash
    with client.app.state.session_factory() as db:
        server = _make_media_server(
            db, client.app.state.secret_box, base_url="http://jf.local:8096/", public_url=None
        )
        server_id = server.id
    assert (
        client.get(f"/api/v1/titles/{series_id}").json()["jellyfin_url"]
        == "http://jf.local:8096/web/#/details?id=ser-base"
    )

    # Disabled media server -> None
    with client.app.state.session_factory() as db:
        db.get(MediaServerModel, server_id).enabled = False
        db.commit()
    assert client.get(f"/api/v1/titles/{series_id}").json()["jellyfin_url"] is None


def test_list_titles_constant_query_count_with_multiple_synced_series(client):
    _login_as(client, Role.VIEWER, "Viewer125c")
    with client.app.state.session_factory() as db:
        _make_media_server(db, client.app.state.secret_box, public_url=PUBLIC_URL)
        _make_series(db, 500, "Series 0", jellyfin_item_id="ser-0")
        db.commit()

    def count_queries():
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        engine = client.app.state.engine
        event.listen(engine, "before_cursor_execute", record)
        try:
            resp = client.get("/api/v1/titles?page_size=50")
            assert resp.status_code == 200
            return len(statements), resp.json()["items"]
        finally:
            event.remove(engine, "before_cursor_execute", record)

    # Warm up auth/session caches, then measure with 1 series vs 10 series.
    count_one, items_one = count_queries()
    assert len(items_one) == 1

    with client.app.state.session_factory() as db:
        for i in range(1, 10):
            s, _ = _make_series(db, 500 + i, f"Series {i}", jellyfin_item_id=f"ser-{i}")
            _make_episode_file(db, s, 1, f"/tv/s{i}/s01e01.mkv", jellyfin_item_id=f"ep-{i}")
        db.commit()

    count_ten, items_ten = count_queries()
    assert len(items_ten) == 10
    assert count_ten == count_one
