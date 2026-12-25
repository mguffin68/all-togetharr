"""Task 136c: indexer routes keep the persisted Cardigann session right."""

from datetime import UTC, datetime, timedelta

import pytest

from all_togetharr.indexers.cardigann.client import SessionBlob
from all_togetharr.indexers.cardigann.probe import ProbeResult
from all_togetharr.indexers.factory import definition_loader
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.routes import (
    get_cardigann_factory,
    get_cardigann_prober,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
URL = "/api/v1/indexers"
SITE = "https://tracker.test/"

YAML = """\
id: testdef
name: TestDef
type: private
links: ["https://tracker.test/", "https://mirror.test/"]
requestDelay: 2
caps:
  categorymappings:
    - {id: 1, cat: Movies}
  modes:
    search: [q]
settings:
  - {name: username, type: text, label: U}
  - {name: password, type: password, label: P}
login:
  path: account/login.php
  method: form
  form: form#login
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
  error:
    - selector: div.error
  test:
    path: index.php
    selector: a[href="logout.php"]
search:
  paths:
    - path: browse.php
  rows:
    selector: tr
  fields:
    title:
      selector: a
    download:
      selector: a
      attribute: href
"""

BLOB = SessionBlob({"sid": "c00kie-s3cr3t"}, datetime.now(UTC) + timedelta(days=1), "ua")


def login_as(client, role, name="Admin"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def definition_file(client, settings):
    path = settings.config_dir / "definitions" / "custom" / "testdef.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(YAML)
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


class FakeFactory:
    def __init__(self, loader):
        self.transport = None
        self.flaresolverr_transport = None
        self.loader = loader
        self.sessions = {}


def install_fake(admin, settings):
    fake = FakeFactory(definition_loader(settings.config_dir))
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: fake
    return fake


def install_ok_prober(admin):
    admin.app.dependency_overrides[get_cardigann_prober] = lambda: (
        lambda *a, **k: ProbeResult(
            ok=True,
            login_ok=True,
            categories=[2000],
            modes=["search"],
            result_count=1,
            sample=["x"],
            session=BLOB,
        )
    )


def install_failed_prober(admin):
    admin.app.dependency_overrides[get_cardigann_prober] = lambda: (
        lambda *a, **k: ProbeResult(
            ok=False,
            login_ok=False,
            categories=[],
            modes=[],
            result_count=0,
            sample=[],
            error_kind="unauthorized",
            session=None,
        )
    )


def create_indexer(admin):
    resp = admin.post(URL, json=cardigann_body())
    assert resp.status_code == 201
    return resp.json()["id"]


def seed_session(admin, indexer_id):
    with admin.app.state.session_factory() as db:
        row = db.get(Indexer, indexer_id)
        row.session_encrypted = admin.app.state.secret_box.encrypt(BLOB.to_json())
        db.commit()


def read_session(admin, indexer_id):
    with admin.app.state.session_factory() as db:
        row = db.get(Indexer, indexer_id)
        encrypted = row.session_encrypted
        if encrypted is None:
            return None
        decrypted = admin.app.state.secret_box.decrypt(encrypted)
    return SessionBlob.from_json(decrypted)


def test_saved_test_persists_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    install_ok_prober(admin)

    indexer_id = create_indexer(admin)
    response = admin.post(f"{URL}/{indexer_id}/test")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert read_session(admin, indexer_id).cookies == {"sid": "c00kie-s3cr3t"}
    assert fake.sessions[indexer_id] == BLOB
    assert "c00kie-s3cr3t" not in response.text


def test_saved_test_persists_without_factory(admin, definition_file):
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: None
    install_ok_prober(admin)

    indexer_id = create_indexer(admin)
    response = admin.post(f"{URL}/{indexer_id}/test")

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert read_session(admin, indexer_id).cookies == {"sid": "c00kie-s3cr3t"}


def test_failed_test_keeps_column_empty(admin, definition_file, settings):
    install_fake(admin, settings)
    install_failed_prober(admin)

    indexer_id = create_indexer(admin)
    response = admin.post(f"{URL}/{indexer_id}/test")

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error_kind"] == "unauthorized"
    assert read_session(admin, indexer_id) is None


def test_url_change_clears_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    fake.sessions[indexer_id] = BLOB

    response = admin.put(f"{URL}/{indexer_id}", json={"url": "https://mirror.test"})

    assert response.status_code == 200
    assert read_session(admin, indexer_id) is None
    assert indexer_id not in fake.sessions


def test_settings_change_clears_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    fake.sessions[indexer_id] = BLOB

    response = admin.put(f"{URL}/{indexer_id}", json={"settings": {"password": "newpass"}})

    assert response.status_code == 200
    assert read_session(admin, indexer_id) is None
    assert indexer_id not in fake.sessions


def test_same_settings_keep_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    fake.sessions[indexer_id] = BLOB

    response = admin.put(
        f"{URL}/{indexer_id}",
        json={"settings": {"username": "bob", "password": "hunter2"}},
    )

    assert response.status_code == 200
    assert read_session(admin, indexer_id).cookies == {"sid": "c00kie-s3cr3t"}
    assert fake.sessions[indexer_id] == BLOB


def test_same_url_keeps_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    fake.sessions[indexer_id] = BLOB

    response = admin.put(f"{URL}/{indexer_id}", json={"url": "https://tracker.test"})

    assert response.status_code == 200
    assert read_session(admin, indexer_id).cookies == {"sid": "c00kie-s3cr3t"}
    assert fake.sessions[indexer_id] == BLOB


def test_name_priority_categories_keep_session(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    fake.sessions[indexer_id] = BLOB

    response = admin.put(
        f"{URL}/{indexer_id}",
        json={"name": "TD2", "priority": 10, "categories": [2000, 5000]},
    )

    assert response.status_code == 200
    assert read_session(admin, indexer_id).cookies == {"sid": "c00kie-s3cr3t"}
    assert fake.sessions[indexer_id] == BLOB


def test_delete_drops_memory(admin, definition_file, settings):
    fake = install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    fake.sessions[indexer_id] = BLOB

    response = admin.delete(f"{URL}/{indexer_id}")

    assert response.status_code == 204
    assert indexer_id not in fake.sessions


def test_no_session_in_responses_or_logs(admin, definition_file, settings, caplog):
    install_fake(admin, settings)
    indexer_id = create_indexer(admin)
    seed_session(admin, indexer_id)
    caplog.clear()

    listed = admin.get(URL)
    assert listed.status_code == 200
    for forbidden in ("session_encrypted", "c00kie-s3cr3t", "sid"):
        assert forbidden not in listed.text

    fetched = admin.get(f"{URL}/{indexer_id}")
    if fetched.status_code not in (405, 404):
        assert fetched.status_code == 200
        for forbidden in ("session_encrypted", "c00kie-s3cr3t", "sid"):
            assert forbidden not in fetched.text

    renamed = admin.put(f"{URL}/{indexer_id}", json={"name": "TD3"})
    assert renamed.status_code == 200
    for forbidden in ("session_encrypted", "c00kie-s3cr3t", "sid"):
        assert forbidden not in renamed.text

    assert "c00kie-s3cr3t" not in caplog.text
