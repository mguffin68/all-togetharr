"""Stage 3 B26: Jellyfin user picker only runs while Jellyfin is active."""

import pytest
from sqlalchemy import select

from all_togetharr.import_lists.routes import get_jellyfin_factory
from all_togetharr.media_server.models import MediaServer
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


@pytest.fixture
def admin_client(client):
    client.app.state.job_runner.stop()
    with client.app.state.session_factory() as db:
        if db.scalar(select(User.id).where(User.name_key == "admin")) is None:
            create_user(db, "admin", Role.ADMIN, password=PASSWORD)
        db.commit()
    resp = client.post("/api/v1/auth/login", json={"name": "admin", "password": PASSWORD})
    assert resp.status_code == 200
    return client


def _add_server(
    db,
    kind,
    *,
    active,
    enabled=True,
    key="ciphertext-key",
):
    row = MediaServer(
        kind=kind,
        base_url=f"http://{kind}.test:8096",
        native_url="http://silo.test:8090" if kind == "silo" else None,
        api_key_encrypted=key,
        enabled=enabled,
        path_mappings=[],
        is_active=active,
    )
    db.add(row)
    db.flush()
    return row


def _set_active(db, kind):
    for row in db.query(MediaServer).all():
        row.is_active = False
    db.flush()
    db.query(MediaServer).filter_by(kind=kind).update({"is_active": True})
    db.commit()


class FakeJellyfin:
    users = [{"id": "user-1", "name": "Mike"}]

    def __init__(self, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def list_users(self):
        return list(self.users)


def _override(client, record):
    def factory(base_url, key):
        record.append((base_url, key))
        return FakeJellyfin(base_url, key)

    client.app.dependency_overrides[get_jellyfin_factory] = lambda: factory


def test_jellyfin_active_lists_users(admin_client):
    client = admin_client
    with client.app.state.session_factory() as db:
        server = _add_server(
            db,
            "jellyfin",
            active=True,
            key=client.app.state.secret_box.encrypt("KEY"),
        )
        _add_server(db, "silo", active=False)
        db.commit()
        base_url = server.base_url
    record = []
    _override(client, record)

    resp = client.get("/api/v1/import-lists/jellyfin-users")

    assert resp.status_code == 200
    assert resp.json() == {"items": [{"id": "user-1", "name": "Mike"}]}
    assert record == [(base_url, "KEY")]


def test_silo_active_returns_409_without_contact_or_decrypt(admin_client):
    client = admin_client

    class ExplodingBox:
        def decrypt(self, value):
            raise AssertionError("must not decrypt while Silo is active")

    client.app.state.secret_box = ExplodingBox()
    with client.app.state.session_factory() as db:
        # Inactive Jellyfin has the lower id; active Silo must win.
        jellyfin = _add_server(db, "jellyfin", active=False)
        silo = _add_server(db, "silo", active=False)
        assert jellyfin.id < silo.id
        db.commit()
    with client.app.state.session_factory() as db:
        _set_active(db, "silo")
    record = []
    _override(client, record)

    resp = client.get("/api/v1/import-lists/jellyfin-users")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Jellyfin is not the active media server"
    assert record == []


def test_nothing_saved_returns_409_not_set_up(admin_client):
    client = admin_client
    record = []
    _override(client, record)

    resp = client.get("/api/v1/import-lists/jellyfin-users")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Jellyfin is not set up"
    assert record == []


def test_disabled_jellyfin_returns_409_not_set_up_without_contact(admin_client):
    client = admin_client
    with client.app.state.session_factory() as db:
        _add_server(db, "jellyfin", active=True, enabled=False)
        db.commit()
    record = []
    _override(client, record)

    resp = client.get("/api/v1/import-lists/jellyfin-users")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Jellyfin is not set up"
    assert record == []


def test_disabled_silo_active_returns_409_not_active(admin_client):
    client = admin_client
    with client.app.state.session_factory() as db:
        _add_server(db, "jellyfin", active=False)
        _add_server(db, "silo", active=False, enabled=False)
        db.commit()
    with client.app.state.session_factory() as db:
        _set_active(db, "silo")
    record = []
    _override(client, record)

    resp = client.get("/api/v1/import-lists/jellyfin-users")

    assert resp.status_code == 409
    assert resp.json()["detail"] == "Jellyfin is not the active media server"
    assert record == []
