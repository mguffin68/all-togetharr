"""Task 122d: cardigann indexer kind in the API."""

import pytest
from sqlalchemy.orm import Query

from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
URL = "/api/v1/indexers"
API_KEY = "super-secret-indexer-key-12345"

DEFINITION_YAML = """\
id: testdef
name: TestDef
type: private
links: ["https://tracker.test/", "https://mirror.tracker.test/"]
requestDelay: 2
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: username, type: text, label: U}
  - {name: password, type: password, label: P}
  - {name: freeleech, type: checkbox, label: F, default: false}
  - {name: sort, type: select, label: S, default: added, options: {added: Added, size: Size}}
  - {name: info_tpp, type: info, label: I}
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
"""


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
def definition_file(client, settings):
    path = settings.config_dir / "definitions" / "custom" / "testdef.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(DEFINITION_YAML)
    return path


def cardigann_body(**overrides):
    body = {
        "kind": "cardigann",
        "name": "TD",
        "definition_file": "testdef",
        "url": "https://tracker.test",
        "settings": {"username": "bob", "password": "hunter2"},
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    }
    body.update(overrides)
    return body


def torznab_body(**overrides):
    body = {
        "name": "TestIndexer",
        "base_url": "https://example.com/api",
        "api_key": API_KEY,
        "categories": [2000],
        "priority": 25,
        "enabled": True,
    }
    body.update(overrides)
    return body


def test_create_cardigann_returns_201(admin, definition_file):
    response = admin.post(URL, json=cardigann_body())

    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "cardigann"
    assert body["url"] == "https://tracker.test/"
    assert body["privacy"] == "private"
    assert body["request_delay_seconds"] == 2.0
    assert body["supports_search"] is True
    assert body["base_url"] is None
    assert body["has_api_key"] is False

    settings = {s["name"]: s for s in body["settings"]}
    assert settings["password"] == {
        "name": "password",
        "secret": True,
        "has_value": True,
        "value": None,
    }
    assert settings["username"]["value"] == "bob"
    assert settings["freeleech"]["value"] == "false"
    assert settings["sort"]["value"] == "added"
    assert "info_tpp" not in settings


def test_secret_never_appears_in_responses(admin, definition_file):
    response = admin.post(URL, json=cardigann_body())
    assert response.status_code == 201
    assert "hunter2" not in response.text

    indexer_id = response.json()["id"]

    get_one = admin.get(f"{URL}/{indexer_id}")
    assert get_one.status_code == 200
    assert "hunter2" not in get_one.text

    get_list = admin.get(URL)
    assert get_list.status_code == 200
    assert "hunter2" not in get_list.text

    put = admin.put(f"{URL}/{indexer_id}", json={"settings": {"username": "alice"}})
    assert put.status_code == 200
    assert "hunter2" not in put.text


@pytest.mark.parametrize(
    "override, detail_part",
    [
        ({"settings": {"nope": "x"}}, "settings.nope"),
        ({"settings": {"freeleech": "maybe"}}, "settings.freeleech"),
        ({"settings": {"sort": "seeders"}}, "settings.sort"),
        ({"url": "https://other.test/"}, "url:"),
        ({"definition_file": "missing"}, "definition_file:"),
    ],
)
def test_create_cardigann_validation_errors(admin, definition_file, override, detail_part):
    response = admin.post(URL, json=cardigann_body(**override))

    assert response.status_code == 422
    assert detail_part in response.json()["detail"]


def test_duplicate_definition_and_url_conflicts(admin, definition_file):
    first = admin.post(URL, json=cardigann_body())
    assert first.status_code == 201

    second = admin.post(URL, json=cardigann_body(name="OtherName"))
    assert second.status_code == 409


def test_update_url_conflict_and_row_unchanged(admin, definition_file):
    first = admin.post(URL, json=cardigann_body())
    assert first.status_code == 201

    second = admin.post(
        URL, json=cardigann_body(name="OtherName", url="https://mirror.tracker.test")
    )
    assert second.status_code == 201
    second_id = second.json()["id"]

    response = admin.put(f"{URL}/{second_id}", json={"url": "https://tracker.test"})
    assert response.status_code == 409
    assert response.json()["detail"] == "Indexer for this definition and url already exists"

    get_second = admin.get(f"{URL}/{second_id}")
    assert get_second.status_code == 200
    assert get_second.json()["url"] == "https://mirror.tracker.test/"


def test_update_race_commit_integrity_error(admin, definition_file, monkeypatch):
    first = admin.post(URL, json=cardigann_body())
    assert first.status_code == 201

    second = admin.post(
        URL, json=cardigann_body(name="OtherName", url="https://mirror.tracker.test")
    )
    assert second.status_code == 201
    second_id = second.json()["id"]

    # Bypass the duplicate pre-check so the commit itself hits the unique
    # constraint and must be translated to 409 rather than 500.
    monkeypatch.setattr(Query, "first", lambda self: None)
    response = admin.put(f"{URL}/{second_id}", json={"url": "https://tracker.test"})
    assert response.status_code == 409
    assert response.json()["detail"] == "Indexer conflicts with an existing one"

    # The session survives the rollback: the row is still reachable and its
    # url is unchanged by the failed update.
    get_second = admin.get(f"{URL}/{second_id}")
    assert get_second.status_code == 200
    assert get_second.json()["url"] == "https://mirror.tracker.test/"


def test_create_race_commit_integrity_error(admin, definition_file, monkeypatch):
    first = admin.post(URL, json=cardigann_body())
    assert first.status_code == 201

    # Bypass the duplicate pre-checks so the commit itself hits the unique
    # constraint on (kind, definition_file, url) and must be translated to
    # 409 rather than 500.
    monkeypatch.setattr(Query, "first", lambda self: None)
    response = admin.post(URL, json=cardigann_body(name="OtherName"))
    assert response.status_code == 409
    assert response.json()["detail"] == "Indexer conflicts with an existing one"

    monkeypatch.undo()
    get_list = admin.get(URL)
    assert get_list.status_code == 200
    cardigann_rows = [i for i in get_list.json() if i["kind"] == "cardigann"]
    assert len(cardigann_rows) == 1


def test_torznab_without_base_url_is_422(admin, definition_file):
    body = torznab_body()
    del body["base_url"]
    response = admin.post(URL, json=body)
    assert response.status_code == 422


def test_torznab_body_still_works(admin, definition_file):
    response = admin.post(URL, json=torznab_body())

    assert response.status_code == 201
    body = response.json()
    assert body["kind"] == "torznab"
    assert body["settings"] == []


def test_update_settings_merges_and_keeps_secret(admin, definition_file):
    created = admin.post(URL, json=cardigann_body())
    assert created.status_code == 201
    indexer_id = created.json()["id"]

    response = admin.put(f"{URL}/{indexer_id}", json={"settings": {"username": "alice"}})
    assert response.status_code == 200
    settings = {s["name"]: s for s in response.json()["settings"]}
    assert settings["username"]["value"] == "alice"
    assert settings["password"]["has_value"] is True
    assert settings["password"]["value"] is None


def test_update_cardigann_with_base_url_is_422(admin, definition_file):
    created = admin.post(URL, json=cardigann_body())
    assert created.status_code == 201
    indexer_id = created.json()["id"]

    response = admin.put(f"{URL}/{indexer_id}", json={"base_url": "http://x"})
    assert response.status_code == 422


def test_test_endpoint_on_cardigann_works(admin, definition_file):
    from all_togetharr.indexers.cardigann.probe import ProbeResult
    from all_togetharr.indexers.routes import get_cardigann_prober

    admin.app.dependency_overrides[get_cardigann_prober] = lambda: (
        lambda *args, **kwargs: ProbeResult(
            ok=True, login_ok=True, categories=[1], modes=["search"],
            result_count=2, sample=["One", "Two"],
        )
    )
    created = admin.post(URL, json=cardigann_body())
    assert created.status_code == 201
    indexer_id = created.json()["id"]

    response = admin.post(f"{URL}/{indexer_id}/test")
    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert response.json()["kind"] == "cardigann"
    assert response.json()["result_count"] == 2
    admin.app.dependency_overrides.clear()
