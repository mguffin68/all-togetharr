"""Task 50: TMDB API key in Settings — health warning and test endpoint."""

import httpx
import pytest

import all_togetharr.platform.settings_routes as settings_routes
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.health import clear_cache

PASSWORD = "correct horse battery"
SECRET = "super-secret-tmdb-key-123"
HEALTH_URL = "/api/v1/health/checks"
TMDB_KEY_URL = "/api/v1/settings/tmdb.api_key"
TEST_URL = "/api/v1/settings/tmdb/test"


@pytest.fixture(autouse=True)
def _clear_health_cache():
    clear_cache()
    yield
    clear_cache()


def login_as(client, role=Role.ADMIN, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def fake_tmdb(handler):
    def factory(api_key, language="en-US", base_url=None, **kwargs):
        return TmdbClient(
            api_key,
            language,
            transport=httpx.MockTransport(handler),
            base_url=base_url or "http://fakes:8000/3",
        )

    return factory


def ok_handler(request):
    return httpx.Response(200, json={"images": {"secure_base_url": "http://fakes/"}})


def unauthorized_handler(request):
    return httpx.Response(401, json={"status_message": "Invalid API key"})


# Health

def test_health_reports_missing_tmdb_key(client):
    login_as(client)

    response = client.get(HEALTH_URL)

    assert response.status_code == 200
    tmdb = [i for i in response.json()["items"] if i["source"] == "tmdb"]
    assert len(tmdb) == 1
    assert tmdb[0]["level"] == "error"
    assert tmdb[0]["message"] == "No TMDB API key is set, so adding and matching movies won't work."
    assert tmdb[0]["fix"] == "Add your TMDB API key in Settings > Media > TMDB."


def test_health_clears_after_put(client):
    login_as(client)

    response = client.get(HEALTH_URL)
    assert any(i["source"] == "tmdb" for i in response.json()["items"])

    put = client.put(TMDB_KEY_URL, json={"value": SECRET})
    assert put.status_code == 200

    response = client.get(HEALTH_URL)
    assert not any(i["source"] == "tmdb" for i in response.json()["items"])


def test_health_clears_after_delete(client):
    login_as(client)
    client.put(TMDB_KEY_URL, json={"value": SECRET})

    response = client.get(HEALTH_URL)
    assert not any(i["source"] == "tmdb" for i in response.json()["items"])

    delete = client.delete(TMDB_KEY_URL)
    assert delete.status_code == 204

    response = client.get(HEALTH_URL)
    assert any(i["source"] == "tmdb" for i in response.json()["items"])


# Test endpoint

def test_test_endpoint_ok_for_accepted_key(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(ok_handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_test_endpoint_unauthorized_on_401(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(unauthorized_handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 200
    assert response.json() == {"ok": False, "error": "unauthorized"}


def test_test_endpoint_uses_the_typed_key(client, monkeypatch):
    seen: list[str | None] = []

    def handler(request):
        seen.append(request.url.params.get("api_key"))
        return httpx.Response(200, json={"images": {}})

    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": "typed-key-abc"})

    assert response.json() == {"ok": True}
    assert seen == ["typed-key-abc"]


def test_test_endpoint_uses_the_stored_key_when_no_body_key(client, monkeypatch):
    seen: list[str | None] = []

    def handler(request):
        seen.append(request.url.params.get("api_key"))
        return httpx.Response(200, json={"images": {}})

    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(handler))
    login_as(client)
    client.put(TMDB_KEY_URL, json={"value": SECRET})

    response = client.post(TEST_URL)

    assert response.json() == {"ok": True}
    assert seen == [SECRET]


def test_test_endpoint_not_configured(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(ok_handler))
    login_as(client)

    response = client.post(TEST_URL)

    assert response.status_code == 200
    assert response.json() == {"ok": False, "error": "not_configured"}


def test_test_endpoint_not_configured_when_body_key_is_blank(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(ok_handler))
    login_as(client)

    response = client.post(TEST_URL, json={"api_key": "   "})

    assert response.json() == {"ok": False, "error": "not_configured"}


def test_test_endpoint_non_admin_gets_403(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(ok_handler))
    login_as(client, role=Role.MANAGER, name="Manager")

    response = client.post(TEST_URL, json={"api_key": SECRET})

    assert response.status_code == 403


def test_responses_never_contain_the_key(client, monkeypatch):
    monkeypatch.setattr(settings_routes, "TmdbClient", fake_tmdb(ok_handler))
    login_as(client)

    put = client.put(TMDB_KEY_URL, json={"value": SECRET})
    get = client.get(TMDB_KEY_URL)
    test = client.post(TEST_URL, json={"api_key": SECRET})
    health = client.get(HEALTH_URL)

    for response in (put, get, test, health):
        assert SECRET not in response.text
