"""Task 130b: POST /api/v1/indexers/flaresolverr/test verifies a FlareSolverr URL."""

import httpx

from all_togetharr.indexers.routes import get_flaresolverr_http
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
URL = "/api/v1/indexers/flaresolverr/test"


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def use_fake(client, fake):
    client.app.dependency_overrides[get_flaresolverr_http] = lambda: fake


def test_ok_response(client):
    login_as(client, Role.ADMIN)
    calls = []

    def fake(url):
        calls.append(url)
        return httpx.Response(200, json={"msg": "FlareSolverr is ready!", "version": "3.3.21"})

    use_fake(client, fake)
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    assert response.json() == {"ok": True, "version": "3.3.21", "detail": None}
    assert calls == ["http://fs:8191"]
    client.app.dependency_overrides.clear()


def test_not_flaresolverr_html(client):
    login_as(client, Role.ADMIN)
    use_fake(client, lambda url: httpx.Response(200, text="<html>nginx</html>"))
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "not FlareSolverr" in body["detail"]
    assert "nginx" not in body["detail"]
    client.app.dependency_overrides.clear()


def test_unreachable(client):
    login_as(client, Role.ADMIN)

    def fake(url):
        raise httpx.ConnectError("boom")

    use_fake(client, fake)
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["detail"].startswith("Can't reach http://fs:8191")
    client.app.dependency_overrides.clear()


def test_bad_scheme(client):
    login_as(client, Role.ADMIN)
    response = client.post(URL, json={"url": "ftp://x"})
    assert response.status_code == 422
    client.app.dependency_overrides.clear()


def test_missing_url(client):
    login_as(client, Role.ADMIN)
    response = client.post(URL, json={})
    assert response.status_code == 422
    assert "not set" in str(response.json()["detail"])
    client.app.dependency_overrides.clear()


def test_saved_url_fallback(client):
    login_as(client, Role.ADMIN)
    calls = []

    def fake(url):
        calls.append(url)
        return httpx.Response(200, json={"msg": "FlareSolverr is ready!", "version": "3.3.21"})

    use_fake(client, fake)
    saved = client.put("/api/v1/settings/indexers.flaresolverr_url", json={"value": "http://saved:8191"})
    assert saved.status_code == 200
    response = client.post(URL, json={})
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert calls == ["http://saved:8191"]
    client.app.dependency_overrides.clear()


def test_not_flaresolverr_json(client):
    """A 200 JSON object whose msg lacks FlareSolverr is not FlareSolverr."""
    login_as(client, Role.ADMIN)
    use_fake(
        client,
        lambda url: httpx.Response(200, json={"msg": "Sonarr is ready", "version": "4.0"}),
    )
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert body["version"] is None
    assert "not FlareSolverr" in body["detail"]
    assert "HTTP 200" in body["detail"]
    client.app.dependency_overrides.clear()


def test_flaresolverr_json_wrong_status(client):
    """FlareSolverr-shaped JSON behind a non-200 status is rejected."""
    login_as(client, Role.ADMIN)
    def fake_500(url):
        return httpx.Response(500, json={"msg": "FlareSolverr is ready!", "version": "3.3.21"})

    use_fake(client, fake_500)
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    assert "HTTP 500" in body["detail"]
    client.app.dependency_overrides.clear()


def test_msg_check_is_case_sensitive(client):
    """A lower-case msg must not pass the FlareSolverr check."""
    login_as(client, Role.ADMIN)
    use_fake(client, lambda url: httpx.Response(200, json={"msg": "flaresolverr is ready!"}))
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 200
    body = response.json()
    assert body["ok"] is False
    client.app.dependency_overrides.clear()


def test_http_get_uses_five_second_timeout(monkeypatch):
    """get_flaresolverr_http's HTTP call passes the URL and timeout=5.0."""
    calls = {}

    def fake_get(url, timeout=None):
        calls["url"] = url
        calls["timeout"] = timeout
        return httpx.Response(200, json={"msg": "FlareSolverr is ready!"})

    monkeypatch.setattr("all_togetharr.indexers.routes.httpx.get", fake_get)
    resp = get_flaresolverr_http(None)("http://fs:8191")
    assert calls["url"] == "http://fs:8191"
    assert calls["timeout"] == 5.0
    assert resp.status_code == 200


def test_manager_forbidden(client):
    login_as(client, Role.MANAGER, "Mgr")
    response = client.post(URL, json={"url": "http://fs:8191"})
    assert response.status_code == 403
