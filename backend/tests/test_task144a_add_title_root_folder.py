"""Task 144a: adding a title with no root folder picks one or says why not.

When no root_folder_id is sent and more than one root folder exists, the
route picks the per-type default from the request settings, or answers 422
when that default is missing or does not point at a real folder.
"""

import httpx
import pytest
from sqlalchemy import func, select

from all_togetharr.catalog.models import RootFolder, Title
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.settings_store import SettingsStore
from tests.test_task13_add_title import MOVIE, SERIES, TITLES_URL, FakeTmdb, login_as

PASSWORD = "correct horse battery"


@pytest.fixture
def fake():
    return FakeTmdb()


@pytest.fixture
def tmdb(fake):
    with TmdbClient("key", transport=httpx.MockTransport(fake)) as tmdb_client:
        yield tmdb_client


@pytest.fixture
def api(client, tmdb):
    """App client with TMDB replaced by the fake."""
    client.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
    yield client
    client.app.dependency_overrides.clear()


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def make_folder(session, tmp_path, name):
    folder = RootFolder(path=str(tmp_path / name))
    session.add(folder)
    session.commit()
    return folder


def set_default(session, api, key, folder_id):
    store = SettingsStore(session, api.app.state.secret_box)
    store.set(key, folder_id)
    session.commit()


def stored_folder_id(session, tmdb_id):
    session.expire_all()
    return session.scalar(select(Title).where(Title.tmdb_id == tmdb_id)).root_folder_id


def test_two_folders_no_default_movie_is_422(api, session, tmp_path, fake):
    login_as(api)
    make_folder(session, tmp_path, "movies")
    make_folder(session, tmp_path, "tv")

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 422
    assert response.json()["detail"] == "Choose a root folder: more than one exists"
    assert session.scalar(select(func.count()).select_from(Title)) == 0
    assert fake.requests == []


def test_two_folders_uses_movie_default(api, session, tmp_path):
    login_as(api)
    movies = make_folder(session, tmp_path, "movies")
    make_folder(session, tmp_path, "tv")
    set_default(session, api, "requests.movie_root_folder_id", movies.id)

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 201
    assert stored_folder_id(session, 603) == movies.id


def test_two_folders_uses_series_default(api, session, tmp_path):
    login_as(api)
    movies = make_folder(session, tmp_path, "movies")
    tv = make_folder(session, tmp_path, "tv")
    set_default(session, api, "requests.movie_root_folder_id", movies.id)
    set_default(session, api, "requests.series_root_folder_id", tv.id)

    response = api.post(TITLES_URL, json=SERIES)

    assert response.status_code == 201
    assert stored_folder_id(session, 1396) == tv.id


def test_series_default_unset_is_422_even_if_movie_default_set(api, session, tmp_path):
    login_as(api)
    movies = make_folder(session, tmp_path, "movies")
    make_folder(session, tmp_path, "tv")
    set_default(session, api, "requests.movie_root_folder_id", movies.id)

    response = api.post(TITLES_URL, json=SERIES)

    assert response.status_code == 422
    assert response.json()["detail"] == "Choose a root folder: more than one exists"
    assert session.scalar(select(func.count()).select_from(Title)) == 0


def test_default_pointing_at_missing_folder_is_422(api, session, tmp_path):
    login_as(api)
    make_folder(session, tmp_path, "movies")
    make_folder(session, tmp_path, "tv")
    set_default(session, api, "requests.movie_root_folder_id", 99999)

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 422
    assert response.json()["detail"] == "Choose a root folder: more than one exists"
    assert session.scalar(select(func.count()).select_from(Title)) == 0


def test_explicit_root_folder_wins_over_default(api, session, tmp_path):
    login_as(api)
    movies = make_folder(session, tmp_path, "movies")
    tv = make_folder(session, tmp_path, "tv")
    set_default(session, api, "requests.movie_root_folder_id", movies.id)

    response = api.post(TITLES_URL, json={**MOVIE, "root_folder_id": tv.id})

    assert response.status_code == 201
    assert stored_folder_id(session, 603) == tv.id


def test_single_folder_still_auto_picked(api, session, tmp_path):
    login_as(api)
    only = make_folder(session, tmp_path, "movies")

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 201
    assert stored_folder_id(session, 603) == only.id


def test_no_folders_still_allowed(api, session, tmp_path):
    login_as(api)

    response = api.post(TITLES_URL, json=MOVIE)

    assert response.status_code == 201
    assert stored_folder_id(session, 603) is None