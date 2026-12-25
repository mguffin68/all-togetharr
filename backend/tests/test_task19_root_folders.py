"""Task 19: root folders."""

import os
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from all_togetharr.catalog.models import RootFolder, Title, TitleType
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


def test_add_returns_the_folder(admin, folder):
    response = add(admin, folder)

    assert response.status_code == 201
    body = response.json()
    assert isinstance(body["id"], int)
    assert body["path"] == str(folder)
    assert body["accessible"] is True
    assert isinstance(body["free_space"], int)
    assert body["free_space"] > 0


def test_add_is_stored(admin, folder):
    add(admin, folder)

    with admin.app.state.session_factory() as session:
        rows = session.query(RootFolder).all()
    assert [row.path for row in rows] == [str(folder)]


def test_trailing_slash_is_dropped(admin, folder):
    response = admin.post(URL, json={"path": str(folder) + "/"})

    assert response.status_code == 201
    assert response.json()["path"] == str(folder)


def test_list_shows_folders_in_the_order_added(admin, tmp_path):
    first = tmp_path / "zeta"
    second = tmp_path / "alpha"
    first.mkdir()
    second.mkdir()
    add(admin, first)
    add(admin, second)

    response = admin.get(URL)

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["path"] for item in items] == [str(first), str(second)]
    assert all(item["accessible"] is True for item in items)
    assert all(isinstance(item["free_space"], int) for item in items)


def test_list_is_empty_at_first(admin):
    response = admin.get(URL)

    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_free_space_comes_from_the_disk(admin, folder):
    add(admin, folder)

    item = admin.get(URL).json()["items"][0]

    assert item["free_space"] == pytest.approx(shutil.disk_usage(folder).free, rel=0.05)


def test_missing_folder_is_listed_as_unreachable(admin, folder):
    add(admin, folder)
    folder.rmdir()

    item = admin.get(URL).json()["items"][0]

    assert item["path"] == str(folder)
    assert item["accessible"] is False
    assert item["free_space"] is None


def test_relative_path_is_rejected(admin):
    response = admin.post(URL, json={"path": "media/movies"})

    assert response.status_code == 422


def test_missing_path_is_rejected(admin, tmp_path):
    response = add(admin, tmp_path / "nope")

    assert response.status_code == 422


def test_file_is_rejected(admin, tmp_path):
    path = tmp_path / "movie.mkv"
    path.write_bytes(b"x")

    response = add(admin, path)

    assert response.status_code == 422


OUTSIDE_TEXT = (
    "This folder doesn't exist on the server. Create it there first, then add it here."
)


def data_dir(api):
    data = api.app.state.settings.data_dir
    data.mkdir(parents=True, exist_ok=True)
    return data


# ── Creating a missing folder inside the data folder ─────────────


def test_missing_folder_inside_data_answers_folder_missing(admin):
    path = data_dir(admin) / "media" / "movies"

    response = add(admin, path)

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "folder_missing"
    assert body["detail"] == "This folder doesn't exist yet."
    assert not path.exists()
    assert admin.get(URL).json() == {"items": []}


def test_missing_folder_outside_data_uses_the_server_text(admin, tmp_path):
    data_dir(admin)
    path = tmp_path / "elsewhere" / "movies"

    response = add(admin, path)

    assert response.status_code == 422
    body = response.json()
    assert "code" not in body
    assert body["detail"] == OUTSIDE_TEXT
    assert not path.exists()


def test_create_inside_data_makes_the_folder_and_adds_it(admin):
    path = data_dir(admin) / "media" / "movies"

    response = admin.post(URL, json={"path": str(path), "create": True})

    assert response.status_code == 201
    assert response.json()["path"] == str(path)
    assert path.is_dir()
    assert [item["path"] for item in admin.get(URL).json()["items"]] == [str(path)]


def test_create_false_never_creates_the_folder(admin):
    path = data_dir(admin) / "media" / "tv"

    response = admin.post(URL, json={"path": str(path), "create": False})

    assert response.status_code == 422
    assert response.json()["code"] == "folder_missing"
    assert not path.exists()


def test_create_true_works_for_an_existing_folder_inside_data(admin):
    data = data_dir(admin)
    path = data / "movies"
    path.mkdir()

    response = admin.post(URL, json={"path": str(path), "create": True})

    assert response.status_code == 201
    assert response.json()["path"] == str(path)


def test_regular_file_is_not_folder_missing_even_inside_data(admin):
    data = data_dir(admin)
    path = data / "movie.mkv"
    path.write_bytes(b"x")

    response = add(admin, path)

    assert response.status_code == 422
    assert "code" not in response.json()
    assert response.json()["detail"] == "Path must be a directory"

    created = admin.post(URL, json={"path": str(path), "create": True})
    assert created.status_code == 422
    assert path.is_file()


def test_broken_link_is_not_folder_missing(admin):
    data = data_dir(admin)
    link = data / "broken"
    link.symlink_to(data / "nowhere")

    response = add(admin, link)

    assert response.status_code == 422
    assert "code" not in response.json()
    assert response.json()["detail"] == "Path must be a directory"

    created = admin.post(URL, json={"path": str(link), "create": True})
    assert created.status_code == 422
    assert not (data / "nowhere").exists()
    assert admin.get(URL).json() == {"items": []}


# ── Creating is limited to the data folder ───────────────────────


def test_dotdot_escape_is_refused_and_creates_nothing(admin, tmp_path):
    data = data_dir(admin)
    path = data / ".." / "etc" / "x"

    response = admin.post(URL, json={"path": str(path), "create": True})

    assert response.status_code == 422
    assert "code" not in response.json()
    assert not (tmp_path / "etc").exists()
    assert admin.get(URL).json() == {"items": []}


def test_link_pointing_outside_is_refused_and_creates_nothing(admin, tmp_path):
    data = data_dir(admin)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = data / "escape"
    link.symlink_to(outside)

    through_link = admin.post(
        URL, json={"path": str(link / "movies"), "create": True}
    )
    as_is = admin.post(URL, json={"path": str(link), "create": True})

    assert through_link.status_code == 422
    assert "code" not in through_link.json()
    assert through_link.json()["detail"] == OUTSIDE_TEXT
    assert as_is.status_code == 422
    assert "code" not in as_is.json()
    assert list(outside.iterdir()) == []
    assert admin.get(URL).json() == {"items": []}


def test_sibling_folder_sharing_the_prefix_is_refused(admin):
    data = data_dir(admin)
    sibling = data.parent / (data.name + "2") / "x"

    response = admin.post(URL, json={"path": str(sibling), "create": True})

    assert response.status_code == 422
    assert "code" not in response.json()
    assert response.json()["detail"] == OUTSIDE_TEXT
    assert not sibling.parent.exists()
    assert admin.get(URL).json() == {"items": []}


def test_data_folder_itself_cannot_be_created(admin):
    data = admin.app.state.settings.data_dir
    assert not data.exists()

    response = admin.post(URL, json={"path": str(data), "create": True})

    assert response.status_code == 422
    assert "code" not in response.json()
    assert not data.exists()
    assert admin.get(URL).json() == {"items": []}


def test_existing_data_folder_cannot_be_created_as_a_root(admin):
    data = data_dir(admin)

    response = admin.post(URL, json={"path": str(data), "create": True})

    assert response.status_code == 422
    assert "code" not in response.json()
    assert data.is_dir()
    assert admin.get(URL).json() == {"items": []}


def test_failed_create_is_a_422_never_a_500(admin):
    data = data_dir(admin)
    blocker = data / "blocker"
    blocker.write_bytes(b"x")
    path = blocker / "movies"

    response = admin.post(URL, json={"path": str(path), "create": True})

    assert response.status_code == 422
    assert "code" not in response.json()
    assert isinstance(response.json()["detail"], str)
    assert response.json()["detail"]
    assert admin.get(URL).json() == {"items": []}


@pytest.mark.parametrize("create", [False, True])
def test_null_byte_path_is_a_422_never_a_500(admin, create):
    data = data_dir(admin)
    path = str(data / "null\x00byte")

    response = admin.post(URL, json={"path": path, "create": create})

    assert response.status_code == 422
    body = response.json()
    assert "code" not in body
    assert body["detail"] == OUTSIDE_TEXT
    assert admin.get(URL).json() == {"items": []}


@pytest.mark.parametrize("create", [False, True])
def test_far_too_long_path_is_a_422_never_a_500(admin, create):
    data = data_dir(admin)
    path = data / ("x" * 5000)

    response = admin.post(URL, json={"path": str(path), "create": create})

    assert response.status_code == 422
    body = response.json()
    assert isinstance(body["detail"], str)
    assert body["detail"]
    assert admin.get(URL).json() == {"items": []}


def test_two_creates_at_once_make_one_folder_and_one_conflict(admin):
    path = data_dir(admin) / "media" / "movies"

    def post_once(_):
        return admin.post(URL, json={"path": str(path), "create": True})

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(post_once, range(2)))

    assert sorted(r.status_code for r in responses) == [201, 409]
    assert path.is_dir()
    assert [item["path"] for item in admin.get(URL).json()["items"]] == [str(path)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_create_in_a_read_only_parent_is_a_422(admin):
    data = data_dir(admin)
    data.chmod(0o555)
    path = data / "movies"
    try:
        response = admin.post(URL, json={"path": str(path), "create": True})
    finally:
        data.chmod(0o755)

    assert response.status_code == 422
    assert not path.exists()
    assert admin.get(URL).json() == {"items": []}


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
def test_read_only_folder_is_rejected(admin, folder):
    folder.chmod(0o555)
    try:
        response = add(admin, folder)
    finally:
        folder.chmod(0o755)

    assert response.status_code == 422


@pytest.mark.parametrize("body", [{}, {"path": ""}, {"path": 5}])
def test_bad_body_is_rejected(admin, body):
    response = admin.post(URL, json=body)

    assert response.status_code == 422


def test_rejected_folder_is_not_stored(admin, tmp_path):
    add(admin, tmp_path / "nope")

    assert admin.get(URL).json() == {"items": []}


def test_same_folder_twice_is_a_conflict(admin, folder):
    add(admin, folder)

    response = admin.post(URL, json={"path": str(folder) + "/"})

    assert response.status_code == 409
    assert len(admin.get(URL).json()["items"]) == 1


def test_delete_removes_the_folder(admin, folder):
    folder_id = add(admin, folder).json()["id"]

    response = admin.delete(f"{URL}/{folder_id}")

    assert response.status_code == 204
    assert admin.get(URL).json() == {"items": []}
    assert folder.is_dir()


def test_delete_works_when_folder_is_gone_from_disk(admin, folder):
    folder_id = add(admin, folder).json()["id"]
    folder.rmdir()

    assert admin.delete(f"{URL}/{folder_id}").status_code == 204


def test_delete_unknown_folder_is_not_found(admin):
    assert admin.delete(f"{URL}/999").status_code == 404


def test_folder_in_use_by_a_title_cannot_be_deleted(admin, folder):
    folder_id = add(admin, folder).json()["id"]
    with admin.app.state.session_factory() as session:
        session.add(
            Title(type=TitleType.MOVIE, tmdb_id=1, name="Dune", root_folder_id=folder_id)
        )
        session.commit()

    response = admin.delete(f"{URL}/{folder_id}")

    assert response.status_code == 409
    assert len(admin.get(URL).json()["items"]) == 1


def test_titles_in_other_folders_do_not_block_delete(admin, tmp_path):
    used = tmp_path / "used"
    unused = tmp_path / "unused"
    used.mkdir()
    unused.mkdir()
    used_id = add(admin, used).json()["id"]
    unused_id = add(admin, unused).json()["id"]
    with admin.app.state.session_factory() as session:
        session.add(Title(type=TitleType.MOVIE, tmdb_id=1, name="Dune", root_folder_id=used_id))
        session.commit()

    assert admin.delete(f"{URL}/{unused_id}").status_code == 204


def test_signed_out_users_are_refused(client, folder):
    assert client.get(URL).status_code == 401
    assert add(client, folder).status_code == 401
    assert client.delete(f"{URL}/1").status_code == 401


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER, Role.VIEWER])
def test_only_admins_can_manage_root_folders(client, folder, role):
    login_as(client, role, "Someone")

    assert client.get(URL).status_code == 403
    assert add(client, folder).status_code == 403
    assert client.delete(f"{URL}/1").status_code == 403
