"""Task 163b: POST /api/v1/root-folders/import/arr."""

import httpx
import pytest
import sqlalchemy.orm

from all_togetharr.catalog.routes import get_arr_fetcher
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
IMPORT_URL = "/api/v1/root-folders/import/arr"
LIST_URL = "/api/v1/root-folders"
RADARR_URL = "http://radarr:7878"
SONARR_URL = "http://sonarr:8989"


def login_as(client, role, name):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN, "Admin")
    return client


class FakeArr:
    """Records (base_url, api_key) and answers per base_url from the tmp tree."""

    def __init__(self, tree):
        self.calls = []
        self.tree = tree
        self.fail_urls = set()

    def __call__(self, base_url, api_key):
        self.calls.append((base_url, api_key))
        if base_url in self.fail_urls:
            return httpx.Response(401)
        if base_url == RADARR_URL:
            paths = [str(self.tree / "movies")]
        elif base_url == SONARR_URL:
            paths = [str(self.tree / "tv"), "/nowhere"]
        else:
            paths = []
        return httpx.Response(200, json=[{"path": path} for path in paths])


@pytest.fixture
def fake(admin, tmp_path):
    (tmp_path / "movies").mkdir()
    (tmp_path / "tv").mkdir()
    arr = FakeArr(tmp_path)
    admin.app.dependency_overrides[get_arr_fetcher] = lambda: arr
    yield arr
    admin.app.dependency_overrides.clear()


def spy_on_session_commit(monkeypatch):
    """Count Session.commit calls made after installation.

    Install just before the POST under test and read the count right
    after it, so login and other setup commits are not counted.
    """
    original_commit = sqlalchemy.orm.Session.commit
    calls = []

    def counting_commit(session, *args, **kwargs):
        calls.append(session)
        return original_commit(session, *args, **kwargs)

    monkeypatch.setattr(sqlalchemy.orm.Session, "commit", counting_commit)
    return calls


def body(apps=None, dry_run=True):
    if apps is None:
        apps = [
            {"kind": "radarr", "base_url": RADARR_URL, "api_key": "KEYRADARR"},
            {"kind": "sonarr", "base_url": SONARR_URL, "api_key": "KEYSONARR"},
        ]
    return {"apps": apps, "dry_run": dry_run}


def test_dry_run_plans_without_writing(admin, fake, monkeypatch):
    commits = spy_on_session_commit(monkeypatch)
    response = admin.post(IMPORT_URL, json=body())
    assert len(commits) == 0

    assert response.status_code == 200
    data = response.json()
    assert [(row["path"], row["sources"], row["status"]) for row in data["rows"]] == sorted([
        ("/nowhere", ["sonarr"], "missing_here"),
        (str(fake.tree / "movies"), ["radarr"], "add"),
        (str(fake.tree / "tv"), ["sonarr"], "add"),
    ])
    assert data["added"] == []
    assert data["errors"] == []
    assert admin.get(LIST_URL).json()["items"] == []


def test_real_run_adds_and_second_run_shows_exists(admin, fake, monkeypatch):
    commits = spy_on_session_commit(monkeypatch)
    first = admin.post(IMPORT_URL, json=body(dry_run=False))
    assert len(commits) >= 1

    assert first.status_code == 200
    assert first.json()["added"] == [str(fake.tree / "movies"), str(fake.tree / "tv")]
    listed = admin.get(LIST_URL).json()["items"]
    assert [item["path"] for item in listed] == [
        str(fake.tree / "movies"),
        str(fake.tree / "tv"),
    ]

    second = admin.post(IMPORT_URL, json=body(dry_run=False))

    assert second.status_code == 200
    second_data = second.json()
    assert second_data["added"] == []
    assert [(row["path"], row["status"]) for row in second_data["rows"]] == sorted([
        ("/nowhere", "missing_here"),
        (str(fake.tree / "movies"), "exists"),
        (str(fake.tree / "tv"), "exists"),
    ])


def test_one_failing_app_does_not_abort_the_other(admin, fake):
    fake.fail_urls.add(SONARR_URL)

    response = admin.post(IMPORT_URL, json=body())

    assert response.status_code == 200
    data = response.json()
    assert data["errors"] == [{"app": "sonarr", "kind": "unauthorized"}]
    assert [(row["path"], row["sources"], row["status"]) for row in data["rows"]] == [
        (str(fake.tree / "movies"), ["radarr"], "add"),
    ]
    assert data["added"] == []


def test_response_never_carries_the_key_or_url(admin, fake):
    apps = body()["apps"]
    apps[0]["api_key"] = "SECRETKEY123"

    response = admin.post(IMPORT_URL, json=body(apps=apps))

    assert response.status_code == 200
    assert "SECRETKEY123" not in response.text
    assert "radarr:7878" not in response.text
    assert (RADARR_URL, "SECRETKEY123") in fake.calls


def test_validation_rejects_bad_bodies(admin, fake):
    bad_scheme = body()
    bad_scheme["apps"][0]["base_url"] = "ftp://x"
    assert admin.post(IMPORT_URL, json=bad_scheme).status_code == 422

    duplicate = body()
    duplicate["apps"][1]["kind"] = "radarr"
    assert admin.post(IMPORT_URL, json=duplicate).status_code == 422

    assert admin.post(IMPORT_URL, json=body(apps=[])).status_code == 422

    empty_key = body()
    empty_key["apps"][0]["api_key"] = ""
    assert admin.post(IMPORT_URL, json=empty_key).status_code == 422


def test_manager_gets_403(client):
    login_as(client, Role.MANAGER, "Manager")

    assert client.post(IMPORT_URL, json=body()).status_code == 403


def test_logged_out_gets_401(client):
    assert client.post(IMPORT_URL, json=body()).status_code == 401
