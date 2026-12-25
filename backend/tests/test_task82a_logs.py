"""Task 82a: In-app log buffer and indexer error detail."""

import logging

import httpx
import pytest

from all_togetharr.indexers.routes import get_torznab_factory
from all_togetharr.indexers.torznab import TorznabClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.logging import get_log_buffer

URL = "/api/v1/indexers"
PASSWORD = "correct horse battery"
API_KEY = "super-secret-indexer-key-12345"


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


@pytest.fixture(autouse=True)
def clear_log_buffer():
    get_log_buffer().clear()
    yield
    get_log_buffer().clear()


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


def test_buffer_capacity_bound(client):
    buffer = get_log_buffer()
    log = logging.getLogger("test.buffer.bound")
    for i in range(buffer.capacity + 10):
        log.info("message %s", i)

    assert len(buffer.records()) == buffer.capacity
    newest = list(reversed(buffer.records()))[0]
    assert str(buffer.capacity + 9) in newest["message"]


def test_component_mapping(admin):
    expected = {
        "all_togetharr.indexers.torznab": "indexers",
        "all_togetharr.downloads.foo": "downloads",
        "all_togetharr.catalog.foo": "catalog",
        "all_togetharr.metadata.tmdb": "catalog",
        "all_togetharr.media_server.jellyfin": "media_server",
        "all_togetharr.notifications.foo": "notifications",
        "all_togetharr.importer.foo": "importer",
        "all_togetharr.decisions.foo": "decisions",
        "all_togetharr.requests.foo": "requests",
        "all_togetharr.request": "http",
        "uvicorn.error": "server",
        "httpx": "server",
        "httpcore": "server",
        "some.other.logger": "other",
    }
    for name in expected:
        logging.getLogger(name).warning("test %s", name)

    response = admin.get("/api/v1/logs?limit=100")
    assert response.status_code == 200
    data = response.json()
    assert set(data["components"]) == set(expected.values())
    found_components = {entry["component"] for entry in data["entries"]}
    assert found_components == set(expected.values())


def test_component_filter_and_limit(admin):
    log = logging.getLogger("all_togetharr.indexers.torznab")
    for i in range(5):
        log.warning("indexer event %s", i)
    logging.getLogger("all_togetharr.downloads.foo").warning("download event")

    response = admin.get("/api/v1/logs?component=indexers&limit=3")
    assert response.status_code == 200
    data = response.json()
    assert len(data["entries"]) == 3
    assert all(entry["component"] == "indexers" for entry in data["entries"])
    assert "download event" not in {e["message"] for e in data["entries"]}


def test_level_filter_minimum_level(admin):
    log = logging.getLogger("all_togetharr.catalog.foo")
    log.info("info message")
    log.warning("warning message")
    log.error("error message")

    response = admin.get("/api/v1/logs?level=WARNING")
    assert response.status_code == 200
    data = response.json()
    messages = {entry["message"] for entry in data["entries"]}
    assert "warning message" in messages
    assert "error message" in messages
    assert "info message" not in messages


def test_invalid_level_returns_422(admin):
    response = admin.get("/api/v1/logs?level=NOPE")
    assert response.status_code == 422


def test_logs_endpoint_requires_authentication(client):
    response = client.get("/api/v1/logs")
    assert response.status_code == 401


def test_logs_endpoint_requires_admin(client):
    login_as(client, Role.VIEWER, name="Viewer")
    response = client.get("/api/v1/logs")
    assert response.status_code == 403


@pytest.mark.parametrize(
    "secret,message",
    [
        ("apikey=secret123", "call apikey=secret123 here"),
        ("api_key=secret123", "call api_key=secret123 here"),
        ('"apikey": "secret123"', 'json "apikey": "secret123" end'),
        ("'api_key': 'secret123'", "json 'api_key': 'secret123' end"),
        ("apikey%3Dsecret123", "encoded apikey%3Dsecret123 here"),
        ("X-Api-Key: secret123", "header X-Api-Key: secret123 end"),
        ("Authorization: Bearer secret123", "header Authorization: Bearer secret123 end"),
        ("token=secret123", "call token=secret123 here"),
        ("password=secret123", "call password=secret123 here"),
    ],
)
def test_redaction_patterns(admin, secret, message):
    logging.getLogger("all_togetharr.indexers.torznab").warning(message)

    response = admin.get("/api/v1/logs")
    assert response.status_code == 200
    text = str(response.json())
    assert "secret123" not in text
    assert "REDACTED" in text


def test_authorization_redaction_keeps_scheme(admin):
    logging.getLogger("all_togetharr.indexers.torznab").warning(
        "header Authorization: Bearer secret123 end"
    )

    response = admin.get("/api/v1/logs")
    assert response.status_code == 200
    entry = response.json()["entries"][0]
    assert "Authorization: Bearer REDACTED" in entry["message"]
    assert "secret123" not in entry["message"]


def test_exception_log_entry_is_stored_and_redacted(admin):
    log = logging.getLogger("all_togetharr.indexers.torznab")
    try:
        raise ValueError("something failed with apikey=secret123")
    except Exception:
        log.exception("handler failed")

    response = admin.get("/api/v1/logs?component=indexers")
    assert response.status_code == 200
    entry = response.json()["entries"][0]
    assert entry["level"] == "ERROR"
    assert entry["exception"]
    assert "ValueError" in entry["exception"]
    assert "something failed" in entry["exception"]
    assert "secret123" not in entry["exception"]
    assert "apikey=REDACTED" in entry["exception"]


def test_failing_indexer_returns_detail_and_logs_cause(admin):
    resp = create_indexer(admin, name="FailingIndexer")
    idx_id = resp.json()["id"]

    def handler(request):
        raise httpx.ConnectError("Connection refused")

    admin.app.dependency_overrides[get_torznab_factory] = lambda: lambda u, k: TorznabClient(
        u, k, transport=httpx.MockTransport(handler)
    )

    response = admin.post(f"{URL}/{idx_id}/test")
    admin.app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["error_kind"] == "unreachable"
    assert body["detail"]
    assert "refused" in body["detail"].lower()

    logs = admin.get("/api/v1/logs?component=indexers").json()
    indexer_entries = [e for e in logs["entries"] if "Torznab" in e["message"]]
    assert indexer_entries
    assert any("refused" in e["message"].lower() for e in indexer_entries)
    assert all(API_KEY not in e["message"] for e in indexer_entries)
