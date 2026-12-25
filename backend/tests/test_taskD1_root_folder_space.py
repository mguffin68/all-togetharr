"""Task D1: Root folder total_space field."""

import shutil

import pytest

from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"
URL = "/api/v1/root-folders"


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


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "movies"
    path.mkdir()
    return path


def add(api, path):
    return api.post(URL, json={"path": str(path)})


def test_create_response_has_total_space(admin, folder):
    response = add(admin, folder)

    assert response.status_code == 201
    body = response.json()
    expected_total = shutil.disk_usage(folder).total
    assert body["total_space"] == pytest.approx(expected_total, rel=0.05)


def test_list_response_has_total_space(admin, folder):
    add(admin, folder)

    item = admin.get(URL).json()["items"][0]

    expected_total = shutil.disk_usage(folder).total
    assert item["total_space"] == pytest.approx(expected_total, rel=0.05)


def test_total_space_is_none_when_folder_gone(admin, folder):
    add(admin, folder)
    folder.rmdir()

    item = admin.get(URL).json()["items"][0]

    assert item["accessible"] is False
    assert item["free_space"] is None
    assert item["total_space"] is None


def test_total_space_matches_disk_usage_total(admin, folder):
    add(admin, folder)

    actual = shutil.disk_usage(folder)
    item = admin.get(URL).json()["items"][0]

    assert item["total_space"] == pytest.approx(actual.total, rel=0.05)
