"""Task 24: Indexer API – CRUD, test endpoint, health tracking."""

import logging
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import sessionmaker

from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import get_torznab_factory
from all_togetharr.indexers.service import record_failure, record_success
from all_togetharr.indexers.torznab import (
    Caps,
    TorznabClient,
    TorznabError,
    TorznabErrorKind,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

FIXTURES = Path(__file__).parent / "fixtures" / "torznab"
PASSWORD = "correct horse battery"
URL = "/api/v1/indexers"
API_KEY = "super-secret-indexer-key-12345"


def fixture(name):
    return (FIXTURES / name).read_bytes()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def create_indexer(api, name="TestIndexer", **extra):
    body = {
        "name": name,
        "base_url": "https://example.com/api",
        "api_key": API_KEY,
        "categories": [2000],
        "priority": extra.pop("priority", 25),
        "enabled": extra.pop("enabled", True),
    }
    body.update(extra)
    return api.post(URL, json=body)


def make_caps_response(movie_available=True, supported_params="q,imdbid,tmdbid"):
    avail = "yes" if movie_available else "no"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2005/feed">
  <channel>
    <title>Test</title>
    <torznab:capabilities>
      <movie-search available="{avail}" supportedParams="{supported_params}"/>
      <categories>
        <category id="2000" name="Movies"/>
      </categories>
    </torznab:capabilities>
  </channel>
</rss>""".encode()


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


def test_create_returns_201_and_stores_indexer(admin, session):
    response = create_indexer(admin)

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "TestIndexer"
    assert body["base_url"] == "https://example.com/api"
    assert body["has_api_key"] is True
    assert body["categories"] == [2000]
    assert body["priority"] == 25
    assert body["enabled"] is True
    assert body["id"] is not None

    stored = session.get(Indexer, body["id"])
    assert stored.name == "TestIndexer"
    assert stored.api_key_encrypted != API_KEY


def test_create_key_is_encrypted_and_decrypts(admin, session):
    response = create_indexer(admin, name="EncKey")

    stored = session.get(Indexer, response.json()["id"])
    # The ciphertext must differ from the plain key
    assert stored.api_key_encrypted != API_KEY
    # Decrypt it back
    secret_box: SecretBox = admin.app.state.secret_box
    assert secret_box.decrypt(stored.api_key_encrypted) == API_KEY


def test_create_stores_key_never_in_response(admin):
    response = create_indexer(admin)

    body_text = str(response.json())
    assert API_KEY not in body_text


# ---------------------------------------------------------------------------
# List order
# ---------------------------------------------------------------------------


def test_list_ordered_by_priority_then_name(admin, session):
    create_indexer(admin, name="Alpha", priority=50)
    create_indexer(admin, name="Beta", priority=10)
    create_indexer(admin, name="Gamma", priority=10)

    response = admin.get(URL)

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 3
    assert items[0]["name"] == "Beta"
    assert items[1]["name"] == "Gamma"
    assert items[2]["name"] == "Alpha"


def test_list_empty_at_first(admin):
    response = admin.get(URL)
    assert response.status_code == 200
    assert response.json() == []


# ---------------------------------------------------------------------------
# Get
# ---------------------------------------------------------------------------


def test_get_returns_indexer(admin):
    resp = create_indexer(admin, name="GetMe")
    idx_id = resp.json()["id"]

    response = admin.get(f"{URL}/{idx_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "GetMe"
    assert body["id"] == idx_id
    assert body["has_api_key"] is True


# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------


def test_update_changes_fields(admin):
    resp = create_indexer(admin, name="UpdateMe", priority=10)
    idx_id = resp.json()["id"]

    response = admin.put(
        f"{URL}/{idx_id}",
        json={"name": "Renamed", "priority": 42, "enabled": False},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Renamed"
    assert body["priority"] == 42
    assert body["enabled"] is False
    assert body["has_api_key"] is True


def test_update_without_api_key_keeps_old_key(admin, session):
    resp = create_indexer(admin, name="NoKeyUpdate")
    idx_id = resp.json()["id"]

    old_encrypted = session.get(Indexer, idx_id).api_key_encrypted

    response = admin.put(
        f"{URL}/{idx_id}",
        json={"name": "NoKeyUpdate2"},
    )
    session.commit()

    assert response.status_code == 200
    stored = session.get(Indexer, idx_id)
    assert stored.api_key_encrypted == old_encrypted
    secret_box: SecretBox = admin.app.state.secret_box
    assert secret_box.decrypt(stored.api_key_encrypted) == API_KEY


def test_update_with_new_api_key_stores_encrypted(admin, session):
    resp = create_indexer(admin, name="RekeyMe")
    idx_id = resp.json()["id"]

    new_key = "brand-new-key-abcde"
    response = admin.put(
        f"{URL}/{idx_id}",
        json={"api_key": new_key},
    )
    session.commit()

    assert response.status_code == 200
    stored = session.get(Indexer, idx_id)
    assert stored.api_key_encrypted != API_KEY
    assert stored.api_key_encrypted != new_key
    secret_box: SecretBox = admin.app.state.secret_box
    assert secret_box.decrypt(stored.api_key_encrypted) == new_key


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def test_delete_returns_204(admin):
    resp = create_indexer(admin, name="DeleteMe")
    idx_id = resp.json()["id"]

    response = admin.delete(f"{URL}/{idx_id}")

    assert response.status_code == 204
    assert admin.get(URL).json() == []


def test_delete_unknown_is_404(admin):
    assert admin.delete(f"{URL}/9999").status_code == 404


def test_get_deleted_is_404(admin):
    resp = create_indexer(admin, name="Gone")
    idx_id = resp.json()["id"]
    admin.delete(f"{URL}/{idx_id}")

    assert admin.get(f"{URL}/{idx_id}").status_code == 404


# ---------------------------------------------------------------------------
# Validation 422 – create
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("body", [
    {"name": "", "base_url": "https://x.com", "api_key": "k",
     "categories": [2000], "priority": 25, "enabled": True},
    {"name": "Bad", "base_url": "ftp://x.com", "api_key": "k",
     "categories": [2000], "priority": 25, "enabled": True},
    {"name": "Bad", "base_url": "https://x.com", "api_key": "k",
     "categories": [], "priority": 25, "enabled": True},
    {"name": "Bad", "base_url": "https://x.com", "api_key": "k",
     "categories": [-1], "priority": 25, "enabled": True},
    {"name": "Bad", "base_url": "https://x.com", "api_key": "k",
     "categories": [2000], "priority": 0, "enabled": True},
    {"name": "Bad", "base_url": "https://x.com", "api_key": "k",
     "categories": [2000], "priority": 51, "enabled": True},
])
def test_create_validation_rejects_bad_bodies(admin, body):
    assert admin.post(URL, json=body).status_code == 422


def test_create_missing_api_key_is_422(admin):
    body = {"name": "Nok", "base_url": "https://x.com",
            "categories": [2000], "priority": 25, "enabled": True}
    assert admin.post(URL, json=body).status_code == 422


def test_create_non_bool_enabled_is_422(admin):
    body = {"name": "Nok", "base_url": "https://x.com",
            "api_key": "k", "categories": [2000],
            "priority": 25, "enabled": "yes"}
    assert admin.post(URL, json=body).status_code == 422


# ---------------------------------------------------------------------------
# Validation 422 – PUT bypass
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("body", [
    {"categories": []},
    {"categories": [-1]},
    {"api_key": ""},
    {"priority": 0},
    {"base_url": "ftp://x"},
])
def test_put_validation_rejects_bodies(admin, body):
    resp = create_indexer(admin, name="PutVal")
    idx_id = resp.json()["id"]
    assert admin.put(f"{URL}/{idx_id}", json=body).status_code == 422


# ---------------------------------------------------------------------------
# Duplicate name 409
# ---------------------------------------------------------------------------


def test_duplicate_name_on_create_is_409(admin):
    create_indexer(admin, name="Dup")
    assert create_indexer(admin, name="Dup").status_code == 409


def test_duplicate_name_on_rename_is_409(admin):
    create_indexer(admin, name="AlphaDup")
    create_indexer(admin, name="BetaDup")
    id_alpha = [i for i in admin.get(URL).json() if i["name"] == "AlphaDup"][0]["id"]

    response = admin.put(
        f"{URL}/{id_alpha}",
        json={"name": "BetaDup"},
    )

    assert response.status_code == 409


# ---------------------------------------------------------------------------
# Unknown id 404
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["get", "put", "delete", "test"])
def test_unknown_id_returns_404(admin, method):
    if method == "get":
        assert admin.get(f"{URL}/9999").status_code == 404
    elif method == "put":
        assert admin.put(f"{URL}/9999", json={"name": "X"}).status_code == 404
    elif method == "delete":
        assert admin.delete(f"{URL}/9999").status_code == 404
    elif method == "test":
        assert admin.post(f"{URL}/9999/test").status_code == 404


# ---------------------------------------------------------------------------
# Role checks – viewer and manager get 403
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.VIEWER, Role.MANAGER])
def test_viewer_and_manager_get_403_on_all_routes(client, role, session):
    login_as(client, role)

    # Create an indexer directly in the DB for this client's session

    from all_togetharr.platform.secrets import SecretBox
    config_dir = client.app.state.settings.config_dir
    key_path = config_dir / "secret.key"
    # Ensure the key exists
    if not key_path.exists():
        key_path.parent.mkdir(parents=True, exist_ok=True)
        from cryptography.fernet import Fernet
        key_path.write_bytes(Fernet.generate_key())
    box = SecretBox(key_path.read_bytes())

    idx = Indexer(
        name="RoleTestIndexer",
        base_url="https://example.com/api",
        api_key_encrypted=box.encrypt("test-key"),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    session.add(idx)
    session.commit()
    idx_id = idx.id

    assert client.get(URL).status_code == 403

    assert client.post(URL, json={
        "name": "X", "base_url": "https://x.com",
        "api_key": "k", "categories": [2000],
        "priority": 25, "enabled": True,
    }).status_code == 403

    assert client.get(f"{URL}/{idx_id}").status_code == 403
    assert client.put(f"{URL}/{idx_id}", json={"name": "Y"}).status_code == 403
    assert client.delete(f"{URL}/{idx_id}").status_code == 403
    assert client.post(f"{URL}/{idx_id}/test").status_code == 403


# ---------------------------------------------------------------------------
# No response body leaks key or ciphertext
# ---------------------------------------------------------------------------


def test_no_response_contains_plain_key_or_ciphertext(admin, session):
    resp = create_indexer(admin, name="LeakTest")
    idx_id = resp.json()["id"]

    # Verify create response
    stored = session.get(Indexer, idx_id)
    ciphertext = stored.api_key_encrypted
    for r in [resp]:
        text = r.text
        assert API_KEY not in text
        assert ciphertext not in text

    get_resp = admin.get(f"{URL}/{idx_id}")
    assert API_KEY not in get_resp.text
    assert ciphertext not in get_resp.text

    list_resp = admin.get(URL)
    assert API_KEY not in list_resp.text
    assert ciphertext not in list_resp.text

    update_resp = admin.put(
        f"{URL}/{idx_id}",
        json={"name": "LeakTest2"},
    )
    assert API_KEY not in update_resp.text
    assert ciphertext not in update_resp.text

    # Test ok – use mock
    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClientOk:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])

    routes_mod.TorznabClient = MockClientOk  # type: ignore

    test_ok_resp = admin.post(f"{URL}/{idx_id}/test")
    assert API_KEY not in test_ok_resp.text
    assert ciphertext not in test_ok_resp.text

    # Test fail – use mock
    class MockClientFail:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    routes_mod.TorznabClient = MockClientFail  # type: ignore

    test_fail_resp = admin.post(f"{URL}/{idx_id}/test")
    assert API_KEY not in test_fail_resp.text
    assert ciphertext not in test_fail_resp.text

    routes_mod.TorznabClient = original


# ---------------------------------------------------------------------------
# Test endpoint – success
# ---------------------------------------------------------------------------


def test_endpoint_success_records_health_and_returns_caps(admin, session):
    resp = create_indexer(admin, name="SuccessTester")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            return Caps(movie_search_params=frozenset(["imdbid", "tmdbid"]), categories=[2000])

    routes_mod.TorznabClient = MockClient  # type: ignore

    response = admin.post(f"{URL}/{idx_id}/test")

    routes_mod.TorznabClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is True
    assert body["movie_search_params"] == ["imdbid", "tmdbid"]
    assert body["categories"] == [2000]

    session.commit()
    stored = session.get(Indexer, idx_id)
    assert stored.last_success_at is not None
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None


# ---------------------------------------------------------------------------
# Test endpoint – failure (401 and Torznab error code 100)
# ---------------------------------------------------------------------------


def test_endpoint_failure_401_returns_unauthorized(admin, session):
    resp = create_indexer(admin, name="FailTester")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClient401:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    routes_mod.TorznabClient = MockClient401  # type: ignore

    response = admin.post(f"{URL}/{idx_id}/test")

    routes_mod.TorznabClient = original

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"

    session.commit()
    stored = session.get(Indexer, idx_id)
    assert stored.consecutive_failures == 1
    assert stored.last_error_kind == "unauthorized"
    assert stored.last_success_at is None


def test_endpoint_second_failure_increments_consecutive_failures(admin, session):
    resp = create_indexer(admin, name="DoubleFail")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClientFail:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    routes_mod.TorznabClient = MockClientFail  # type: ignore

    admin.post(f"{URL}/{idx_id}/test")
    session.commit()
    stored1 = session.get(Indexer, idx_id)
    assert stored1.consecutive_failures == 1

    admin.post(f"{URL}/{idx_id}/test")
    session.commit()
    stored2 = session.get(Indexer, idx_id)
    assert stored2.consecutive_failures == 2

    routes_mod.TorznabClient = original


def test_endpoint_success_resets_consecutive_failures(admin, session):
    resp = create_indexer(admin, name="ResetTest")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClientFail:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    routes_mod.TorznabClient = MockClientFail  # type: ignore

    admin.post(f"{URL}/{idx_id}/test")
    session.commit()
    stored = session.get(Indexer, idx_id)
    assert stored.consecutive_failures == 1

    # Now succeed
    class MockClientOk:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])

    routes_mod.TorznabClient = MockClientOk  # type: ignore

    admin.post(f"{URL}/{idx_id}/test")
    session.commit()
    stored = session.get(Indexer, idx_id)
    assert stored.consecutive_failures == 0
    assert stored.last_error_kind is None
    assert stored.last_success_at is not None

    routes_mod.TorznabClient = original


def test_endpoint_failure_with_torznab_error_code_100(admin, session):
    resp = create_indexer(admin, name="Code100")
    idx_id = resp.json()["id"]

    import all_togetharr.indexers.routes as routes_mod
    original = routes_mod.TorznabClient

    class MockClient100:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    routes_mod.TorznabClient = MockClient100  # type: ignore

    response = admin.post(f"{URL}/{idx_id}/test")

    routes_mod.TorznabClient = original

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "unauthorized"

    stored = session.get(Indexer, idx_id)
    assert stored.consecutive_failures == 1


# ---------------------------------------------------------------------------
# Test endpoint – decrypt error returns 200 {ok:false, error_kind}
# ---------------------------------------------------------------------------


def test_endpoint_decrypt_error_returns_unauthorized(admin, session):
    resp = create_indexer(admin, name="DecryptFail")
    idx_id = resp.json()["id"]

    # Corrupt the stored key so decrypt raises SecretDecryptError
    with admin.app.state.session_factory() as db_session:
        stored = db_session.get(Indexer, idx_id)
        stored.api_key_encrypted = "garbage-ciphertext"
        db_session.commit()

    response = admin.post(f"{URL}/{idx_id}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unauthorized"

    session.commit()
    stored = session.get(Indexer, idx_id)
    assert stored.consecutive_failures == 1
    assert stored.last_error_kind == "unauthorized"


# ---------------------------------------------------------------------------
# API key not in logs during test endpoint
# ---------------------------------------------------------------------------


def test_api_key_not_in_logs_during_test_endpoint(admin, caplog):
    resp = create_indexer(admin, name="LogTest")
    idx_id = resp.json()["id"]

    caps_xml = make_caps_response(movie_available=True, supported_params="q")

    def handler(request):
        return httpx.Response(200, content=caps_xml)

    # Override the factory dependency with a real TorznabClient
    admin.app.dependency_overrides[get_torznab_factory] = lambda: lambda u, k: TorznabClient(
        u, k, transport=httpx.MockTransport(handler)
    )

    caplog.set_level(logging.DEBUG)

    admin.post(f"{URL}/{idx_id}/test")

    admin.app.dependency_overrides.clear()

    assert API_KEY not in caplog.text


def test_api_key_not_in_logs_on_failure(admin, caplog):
    resp = create_indexer(admin, name="LogFailTest")
    idx_id = resp.json()["id"]

    def handler(request):
        return httpx.Response(401, text="forbidden")

    admin.app.dependency_overrides[get_torznab_factory] = lambda: lambda u, k: TorznabClient(
        u, k, transport=httpx.MockTransport(handler)
    )

    caplog.set_level(logging.DEBUG)

    admin.post(f"{URL}/{idx_id}/test")

    admin.app.dependency_overrides.clear()

    assert API_KEY not in caplog.text


# ---------------------------------------------------------------------------
# record_success / record_failure unit tests
# ---------------------------------------------------------------------------


def test_record_success_sets_fields(session, settings, tmp_path):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations
    engine = create_db_engine(settings)
    run_migrations(engine)
    box = SecretBox(load_or_create_key(tmp_path / "keys"))

    with sessionmaker(bind=engine)() as db:
        idx = Indexer(
            name="UnitSuccess",
            base_url="https://example.com/api",
            api_key_encrypted=box.encrypt("key"),
            consecutive_failures=3,
            last_error_kind="unauthorized",
        )
        db.add(idx)
        db.commit()
        db.refresh(idx)
        record_success(db, idx)
        db.commit()

        db.refresh(idx)
        assert idx.last_success_at is not None
        assert idx.last_error_kind is None
        assert idx.consecutive_failures == 0

    engine.dispose()


def test_record_failure_increments_and_sets_kind(session, settings, tmp_path):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations
    engine = create_db_engine(settings)
    run_migrations(engine)
    box = SecretBox(load_or_create_key(tmp_path / "keys"))

    with sessionmaker(bind=engine)() as db:
        idx = Indexer(
            name="UnitFail",
            base_url="https://example.com/api",
            api_key_encrypted=box.encrypt("key"),
            consecutive_failures=0,
        )
        db.add(idx)
        db.commit()
        db.refresh(idx)

        record_failure(db, idx, "unauthorized")
        db.commit()
        db.refresh(idx)
        assert idx.consecutive_failures == 1
        assert idx.last_error_kind == "unauthorized"

        record_failure(db, idx, "rate_limited")
        db.commit()
        db.refresh(idx)
        assert idx.consecutive_failures == 2
        assert idx.last_error_kind == "rate_limited"

    engine.dispose()


# ---------------------------------------------------------------------------
# Migration upgrade/downgrade round trip
# ---------------------------------------------------------------------------


def test_migration_0013_upgrade_downgrade(settings, tmp_path, monkeypatch):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations

    engine = create_db_engine(settings)
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "indexers" in insp.get_table_names()
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_success_at" in cols
    assert "last_error_kind" in cols
    assert "consecutive_failures" in cols

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0012_indexers")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_success_at" not in cols
    assert "last_error_kind" not in cols
    assert "consecutive_failures" not in cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    cols = {c["name"] for c in insp.get_columns("indexers")}
    assert "last_success_at" in cols
    assert "last_error_kind" in cols
    assert "consecutive_failures" in cols

    engine.dispose()
