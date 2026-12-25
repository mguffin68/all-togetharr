"""Task 27: Download client settings and path mapping."""

import logging

import pytest
from alembic import command
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.downloads.models import (
    RemotePathMapping,
)
from all_togetharr.downloads.service import build_client, map_remote_path, to_local_path
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

PASSWORD = "correct horse battery"
CLIENT_URL = "/api/v1/download-client"
MAPPING_URL = "/api/v1/remote-path-mappings"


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


# ---------------------------------------------------------------------------
# Migration upgrade/downgrade round trip
# ---------------------------------------------------------------------------


def test_migration_0015_upgrade_downgrade(settings, tmp_path, monkeypatch):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations

    engine = create_db_engine(settings)
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "download_clients" in insp.get_table_names()
    assert "remote_path_mappings" in insp.get_table_names()

    client_cols = {c["name"] for c in insp.get_columns("download_clients")}
    assert "kind" in client_cols
    assert "base_url" in client_cols
    assert "password_encrypted" in client_cols
    assert "category" in client_cols
    assert "enabled" in client_cols
    assert "last_success_at" in client_cols
    assert "last_error_kind" in client_cols
    assert "consecutive_failures" in client_cols
    assert "updated_at" in client_cols

    mapping_cols = {c["name"] for c in insp.get_columns("remote_path_mappings")}
    assert "remote_path" in mapping_cols
    assert "local_path" in mapping_cols

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0014_releases")

    insp = sa_inspect(engine)
    assert "download_clients" not in insp.get_table_names()
    assert "remote_path_mappings" not in insp.get_table_names()

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "download_clients" in insp.get_table_names()
    assert "remote_path_mappings" in insp.get_table_names()

    engine.dispose()


# ---------------------------------------------------------------------------
# Admin-only access
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER, Role.MANAGER])
def test_non_admin_gets_403_on_client_routes(client, role, session):
    login_as(client, role)

    assert client.get(CLIENT_URL).status_code == 403
    assert client.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "user",
        "password": "pass",
    }).status_code == 403
    assert client.delete(CLIENT_URL).status_code == 403
    assert client.post(f"{CLIENT_URL}/test").status_code == 403


def test_anonymous_gets_401_on_client_routes(client):
    assert client.get(CLIENT_URL).status_code == 401
    assert client.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "user",
        "password": "pass",
    }).status_code == 401


@pytest.mark.parametrize("role", [Role.VIEWER, Role.REQUESTER, Role.MANAGER])
def test_non_admin_gets_403_on_mapping_routes(client, role, tmp_path):
    login_as(client, role)
    assert client.get(MAPPING_URL).status_code == 403
    assert client.post(MAPPING_URL, json={
        "remote_path": "/remote",
        "local_path": str(tmp_path),
    }).status_code == 403


def test_anonymous_gets_401_on_mapping_routes(client):
    assert client.get(MAPPING_URL).status_code == 401


# ---------------------------------------------------------------------------
# PUT create
# ---------------------------------------------------------------------------


def test_put_create_returns_200_and_stores_config(admin, session):
    response = admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "secretpass",
        "category": "movies",
        "enabled": True,
    })

    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "qbittorrent"
    assert body["base_url"] == "https://qb.example.com"
    assert body["username"] == "admin"
    assert body["has_password"] is True
    assert body["category"] == "movies"
    assert body["enabled"] is True

    stored = session.get(DownloadClientModel, 1)
    assert stored is not None
    assert stored.kind == "qbittorrent"
    assert stored.password_encrypted != "secretpass"


def test_put_default_category(admin):
    response = admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })
    assert response.status_code == 200
    assert response.json()["category"] == "all-togetharr"


# ---------------------------------------------------------------------------
# PUT replace
# ---------------------------------------------------------------------------


def test_put_replace_updates_config(admin, session):
    # Create
    admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "initial",
    })

    # Replace
    response = admin.put(CLIENT_URL, json={
        "base_url": "https://qb-new.example.com",
        "username": "newuser",
        "password": "newpass",
        "enabled": False,
    })

    assert response.status_code == 200
    body = response.json()
    assert body["base_url"] == "https://qb-new.example.com"
    assert body["username"] == "newuser"
    assert body["enabled"] is False

    stored = session.get(DownloadClientModel, 1)
    assert stored.password_encrypted != "initial"
    assert stored.password_encrypted != "newpass"


def test_get_returns_has_password_true_no_password_key(admin):
    """After PUT, GET returns has_password=True and no 'password' or
    'password_encrypted' key in the response body."""
    admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "secret",
    })

    response = admin.get(CLIENT_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["has_password"] is True
    assert "password" not in body
    assert "password_encrypted" not in body


# ---------------------------------------------------------------------------
# Null password rules
# ---------------------------------------------------------------------------


def test_put_null_password_keeps_stored(admin, session):
    initial_password = "original-pass"
    admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": initial_password,
    })

    before_encrypted = session.get(DownloadClientModel, 1).password_encrypted

    response = admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
    })

    assert response.status_code == 200
    stored = session.get(DownloadClientModel, 1)
    assert stored.password_encrypted == before_encrypted


def test_put_null_password_with_no_stored_is_422(admin):
    assert admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
    }).status_code == 422


# ---------------------------------------------------------------------------
# Invalid URLs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [
    "ftp://qb.example.com",
    "qb.example.com",
    "",
])
def test_put_rejects_invalid_base_url(client, url):
    login_as(client, Role.ADMIN)
    assert client.put(CLIENT_URL, json={
        "base_url": url,
        "username": "admin",
        "password": "pass",
    }).status_code == 422


# ---------------------------------------------------------------------------
# Password never in response or logs
# ---------------------------------------------------------------------------


def test_password_never_in_response(admin, caplog):
    admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "super-secret-password-xyz",
    })

    get_resp = admin.get(CLIENT_URL)
    assert get_resp.status_code == 200
    body = get_resp.json()
    assert "super-secret-password-xyz" not in str(body)
    assert "super-secret-password-xyz" not in get_resp.text

    caplog.set_level(logging.DEBUG)

    # Override the factory to simulate a successful test
    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def version(self):
            return "4.6.0"
        def close(self):
            pass

    routes_mod.QBittorrentClient = MockClient  # type: ignore

    test_resp = admin.post(f"{CLIENT_URL}/test")
    assert test_resp.status_code == 200
    assert "super-secret-password-xyz" not in str(test_resp.json())
    assert "super-secret-password-xyz" not in test_resp.text
    assert "super-secret-password-xyz" not in caplog.text

    routes_mod.QBittorrentClient = original


# ---------------------------------------------------------------------------
# GET 404 when no config
# ---------------------------------------------------------------------------


def test_get_404_when_none_set(admin):
    # Start fresh - no config
    with admin.app.state.session_factory() as db_session:
        db_session.query(DownloadClientModel).delete()
        db_session.commit()

    assert admin.get(CLIENT_URL).status_code == 404


# ---------------------------------------------------------------------------
# DELETE 204
# ---------------------------------------------------------------------------


def test_delete_returns_204(admin):
    admin.put(CLIENT_URL, json={
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })

    assert admin.delete(CLIENT_URL).status_code == 204
    assert admin.get(CLIENT_URL).status_code == 404


# ---------------------------------------------------------------------------
# DELETE 404 when none set
# ---------------------------------------------------------------------------


def test_delete_404_when_none_set(admin):
    with admin.app.state.session_factory() as db_session:
        db_session.query(DownloadClientModel).delete()
        db_session.commit()

    assert admin.delete(CLIENT_URL).status_code == 404


# ---------------------------------------------------------------------------
# Test endpoint – success
# ---------------------------------------------------------------------------


def test_test_endpoint_success(admin, session):
    admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })

    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def version(self):
            return "4.6.0"
        def close(self):
            pass

    routes_mod.QBittorrentClient = MockClient  # type: ignore

    response = admin.post(f"{CLIENT_URL}/test")

    routes_mod.QBittorrentClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["version"] == "4.6.0"

    session.commit()
    stored = session.get(DownloadClientModel, 1)
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None


# ---------------------------------------------------------------------------
# Test endpoint – DownloadClientError kinds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("error_kind", [
    "unauthorized",
    "unreachable",
    "rejected",
    "bad_response",
])
def test_test_endpoint_error_kinds(admin, session, error_kind):
    admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })

    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def version(self):
            from all_togetharr.downloads.client import DownloadClientError, DownloadClientErrorKind
            raise DownloadClientError(DownloadClientErrorKind(error_kind))
        def close(self):
            pass

    routes_mod.QBittorrentClient = MockClient  # type: ignore

    response = admin.post(f"{CLIENT_URL}/test")

    routes_mod.QBittorrentClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == error_kind

    session.commit()
    stored = session.get(DownloadClientModel, 1)
    assert stored.consecutive_failures >= 1
    assert stored.last_error_kind == error_kind


# ---------------------------------------------------------------------------
# Test endpoint – decrypt error
# ---------------------------------------------------------------------------


def test_test_endpoint_decrypt_error(admin, session):
    admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })

    # Corrupt the key so decrypt will fail
    with admin.app.state.session_factory() as db_session:
        stored = db_session.get(DownloadClientModel, 1)
        stored.password_encrypted = "garbage-ciphertext"
        db_session.commit()

    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient

    routes_mod.QBittorrentClient = MockClientFail  # type: ignore

    response = admin.post(f"{CLIENT_URL}/test")

    routes_mod.QBittorrentClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"

    session.commit()
    stored = session.get(DownloadClientModel, 1)
    assert stored.consecutive_failures >= 1


class MockClientFail:
    def __init__(self, *a, **kw):
        pass
    def __enter__(self):
        return self
    def __exit__(self, *a):
        pass
    def version(self):
        from all_togetharr.downloads.client import DownloadClientError, DownloadClientErrorKind
        raise DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
    def close(self):
        pass


# ---------------------------------------------------------------------------
# Test endpoint – 404 when none set
# ---------------------------------------------------------------------------


def test_test_endpoint_404_when_none_set(admin):
    with admin.app.state.session_factory() as db_session:
        db_session.query(DownloadClientModel).delete()
        db_session.commit()

    assert admin.post(f"{CLIENT_URL}/test").status_code == 404


# ---------------------------------------------------------------------------
# Mapping CRUD
# ---------------------------------------------------------------------------


def test_mapping_create_returns_201(tmp_path, admin):
    response = admin.post(MAPPING_URL, json={
        "remote_path": "/downloads",
        "local_path": str(tmp_path),
    })

    assert response.status_code == 201
    body = response.json()
    assert body["remote_path"] == "/downloads"
    assert body["local_path"] == str(tmp_path)


def test_mapping_list_sorted_by_remote_path(tmp_path, admin):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    admin.post(MAPPING_URL, json={
        "remote_path": "/alpha",
        "local_path": str(tmp_path / "a"),
    })
    admin.post(MAPPING_URL, json={
        "remote_path": "/beta",
        "local_path": str(tmp_path / "b"),
    })

    response = admin.get(MAPPING_URL)
    assert response.status_code == 200
    items = response.json()
    assert len(items) == 2
    assert items[0]["remote_path"] == "/alpha"
    assert items[1]["remote_path"] == "/beta"


def test_mapping_delete_returns_204(tmp_path, admin):
    resp = admin.post(MAPPING_URL, json={
        "remote_path": "/to-delete",
        "local_path": str(tmp_path),
    })
    mapping_id = resp.json()["id"]

    assert admin.delete(f"{MAPPING_URL}/{mapping_id}").status_code == 204
    assert admin.get(MAPPING_URL).json() == []


def test_mapping_delete_404(tmp_path, admin):
    assert admin.delete(f"{MAPPING_URL}/9999").status_code == 404


# ---------------------------------------------------------------------------
# Mapping validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("remote_path", ["remote", "remote/", ""])
def test_mapping_rejects_remote_path_not_starting_with_slash(tmp_path, admin, remote_path):
    assert admin.post(MAPPING_URL, json={
        "remote_path": remote_path,
        "local_path": str(tmp_path),
    }).status_code == 422


def test_mapping_rejects_local_path_not_starting_with_slash(tmp_path, admin):
    assert admin.post(MAPPING_URL, json={
        "remote_path": "/remote",
        "local_path": "local",
    }).status_code == 422


def test_mapping_rejects_missing_local_dir(admin, tmp_path):
    assert admin.post(MAPPING_URL, json={
        "remote_path": "/remote",
        "local_path": "/nonexistent/path/xyz",
    }).status_code == 422


def test_mapping_trailing_slashes_stripped(tmp_path, admin):
    response = admin.post(MAPPING_URL, json={
        "remote_path": "/downloads/",
        "local_path": str(tmp_path) + "/",
    })
    assert response.status_code == 201
    body = response.json()
    assert body["remote_path"] == "/downloads"
    assert body["local_path"] == str(tmp_path)


def test_mapping_duplicate_remote_path_is_409(tmp_path, admin):
    (tmp_path / "other").mkdir()
    admin.post(MAPPING_URL, json={
        "remote_path": "/downloads",
        "local_path": str(tmp_path),
    })

    assert admin.post(MAPPING_URL, json={
        "remote_path": "/downloads",
        "local_path": str(tmp_path / "other"),
    }).status_code == 409


# ---------------------------------------------------------------------------
# map_remote_path pure function tests
# ---------------------------------------------------------------------------


def test_map_remote_path_segment_boundary():
    """Matches on whole path segments: /downloads matches /downloads/x but not /downloads2/x."""
    mappings = [
        RemotePathMapping(remote_path="/downloads", local_path="/data/downloads"),
    ]

    assert map_remote_path("/downloads/movie.mp4", mappings) == "/data/downloads/movie.mp4"
    # /downloads2 should NOT match
    assert map_remote_path("/downloads2/movie.mp4", mappings) == "/downloads2/movie.mp4"


def test_map_remote_path_longest_prefix_wins():
    """Longer matching prefix wins over shorter."""
    mappings = [
        RemotePathMapping(remote_path="/downloads", local_path="/data"),
        RemotePathMapping(remote_path="/downloads/movies", local_path="/data/movies"),
    ]

    assert map_remote_path("/downloads/movies/movie.mp4", mappings) == "/data/movies/movie.mp4"
    assert map_remote_path("/downloads/tv/show.mp4", mappings) == "/data/tv/show.mp4"


def test_map_remote_path_no_match_returns_original():
    """With no matching mapping, return the path unchanged."""
    mappings: list = []
    assert map_remote_path("/some/other/path", mappings) == "/some/other/path"


def test_map_remote_path_root():
    """Root / mapping."""
    mappings = [
        RemotePathMapping(remote_path="/", local_path="/mnt/all"),
    ]

    assert map_remote_path("/", mappings) == "/mnt/all"
    assert map_remote_path("/anything", mappings) == "/mnt/all/anything"


def test_map_remote_path_trailing_slashes_ignored():
    """Trailing slashes on input are ignored."""
    mappings = [
        RemotePathMapping(remote_path="/downloads", local_path="/data"),
    ]

    assert map_remote_path("/downloads/", mappings) == "/data"
    assert map_remote_path("/downloads/movie.mp4", mappings) == "/data/movie.mp4"


def test_map_remote_path_path_equal_to_mapping_returns_local():
    """A path that exactly matches a remote_path returns its local_path."""
    mappings = [
        RemotePathMapping(remote_path="/downloads", local_path="/data/downloads"),
    ]

    assert map_remote_path("/downloads", mappings) == "/data/downloads"


# ---------------------------------------------------------------------------
# to_local_path – mappings apply only to a saved qBittorrent client
# ---------------------------------------------------------------------------


def seed_client_and_mapping(session, kind):
    if kind is not None:
        session.add(DownloadClientModel(
            kind=kind,
            base_url="http://client:8080",
            username="admin",
            password_encrypted="x",  # to_local_path never decrypts it
        ))
    session.add(RemotePathMapping(remote_path="/downloads", local_path="/data/downloads"))
    session.commit()


def test_to_local_path_maps_for_saved_qbittorrent(session):
    seed_client_and_mapping(session, "qbittorrent")
    assert to_local_path(session, "/downloads/x") == "/data/downloads/x"


def test_to_local_path_identity_for_saved_embedded(session):
    seed_client_and_mapping(session, "embedded")
    assert to_local_path(session, "/downloads/x") == "/downloads/x"


def test_to_local_path_identity_without_client_config(session):
    seed_client_and_mapping(session, None)
    assert to_local_path(session, "/downloads/x") == "/downloads/x"


# ---------------------------------------------------------------------------
# Test endpoint – client is closed via __exit__ on error
# ---------------------------------------------------------------------------


def test_test_endpoint_closes_client_on_error(admin, session):
    """Client must be closed via __exit__ even when version() raises."""
    admin.put(CLIENT_URL, json={
        "kind": "qbittorrent",
        "base_url": "https://qb.example.com",
        "username": "admin",
        "password": "pass",
    })

    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient

    closed = []

    class MockClientError:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            closed.append(True)
        def version(self):
            from all_togetharr.downloads.client import DownloadClientError, DownloadClientErrorKind
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    routes_mod.QBittorrentClient = MockClientError  # type: ignore

    response = admin.post(f"{CLIENT_URL}/test")

    routes_mod.QBittorrentClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unreachable"
    assert closed == [True]


# ---------------------------------------------------------------------------
# CHECK constraint – kind must be qbittorrent
# ---------------------------------------------------------------------------


def test_kind_sabnzbd_raises_integrity_error(settings, tmp_path):
    from sqlalchemy.exc import IntegrityError

    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations

    engine = create_db_engine(settings)
    run_migrations(engine)

    with sessionmaker(bind=engine)() as db:
        client = DownloadClientModel(
            kind="sabnzbd",
            base_url="https://sabnzbd.example.com",
            username="admin",
            password_encrypted="some-encrypted-data",
        )
        db.add(client)
        with pytest.raises(IntegrityError):
            db.commit()

    engine.dispose()


# ---------------------------------------------------------------------------
# map_remote_path – local_path '/' edge case
# ---------------------------------------------------------------------------


def test_map_remote_path_local_root():
    """local_path '/' should not produce double slashes."""
    mappings = [
        RemotePathMapping(remote_path="/downloads", local_path="/"),
    ]

    assert map_remote_path("/downloads/movie.mp4", mappings) == "/movie.mp4"
    assert map_remote_path("/downloads", mappings) == "/"


def test_map_remote_path_remote_root_local_data():
    """remote '/' with local '/mnt/data'."""
    mappings = [
        RemotePathMapping(remote_path="/", local_path="/mnt/data"),
    ]

    assert map_remote_path("/", mappings) == "/mnt/data"
    assert map_remote_path("/movies/file.mkv", mappings) == "/mnt/data/movies/file.mkv"


# ---------------------------------------------------------------------------
# build_client returning None when disabled
# ---------------------------------------------------------------------------


def test_build_client_returns_none_when_disabled(settings, tmp_path):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations
    from all_togetharr.platform.secrets import SecretBox

    engine = create_db_engine(settings)
    run_migrations(engine)

    key_path = tmp_path / "secret.key"
    key_path.write_bytes(SecretBox.__module__.encode())  # placeholder, won't be used
    # Actually generate a proper key
    from cryptography.fernet import Fernet
    key_path.write_bytes(Fernet.generate_key())
    secret_box = SecretBox(key_path.read_bytes())

    with sessionmaker(bind=engine)() as db:
        client = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="admin",
            password_encrypted=secret_box.encrypt("pass"),
            enabled=False,
        )
        db.add(client)
        db.commit()

        result = build_client(db, secret_box)
        assert result is None

    engine.dispose()
