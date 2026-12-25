# ruff: noqa: E501  (long request bodies read better on one line)
"""Task 20: quality definitions, quality profiles, and profile/folder on new titles."""

import json
from pathlib import Path

import httpx
import pytest
from alembic import command
from sqlalchemy import inspect

from all_togetharr.catalog.models import RootFolder, Title
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.decisions.models import QualityDefinition, QualityProfile
from all_togetharr.decisions.parser import QUALITY_NAMES
from all_togetharr.metadata.tmdb import TmdbClient
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

FIXTURES = Path(__file__).parent / "fixtures" / "tmdb"
PASSWORD = "correct horse battery"
QUALITIES_URL = "/api/v1/qualities"
PROFILES_URL = "/api/v1/quality-profiles"
TITLES_URL = "/api/v1/titles"
SEEDED = list(QUALITY_NAMES[QUALITY_NAMES.index("SDTV"):])
HD = ["Bluray-1080p", "WEBDL-1080p", "WEBRip-1080p"]


def login_as(client, role, name="Mike"):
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
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


def new_profile(api, name="HD", qualities=None, cutoff="Bluray-1080p"):
    body = {"name": name, "qualities": HD if qualities is None else qualities, "cutoff": cutoff}
    return api.post(PROFILES_URL, json=body)


# --- Quality definitions -----------------------------------------------------


def test_migration_seeds_qualities_sdtv_to_remux_2160p_in_order(session):
    rows = session.query(QualityDefinition).order_by(QualityDefinition.rank).all()

    assert [row.name for row in rows] == SEEDED
    assert SEEDED[0] == "SDTV"
    assert SEEDED[-1] == "Remux-2160p"


def test_seeded_sizes_are_sensible(session):
    for row in session.query(QualityDefinition).all():
        assert row.min_mb_per_min >= 0, row.name
        assert row.max_mb_per_min is None or row.max_mb_per_min > row.min_mb_per_min, row.name


def test_quality_list_api(admin):
    response = admin.get(QUALITIES_URL)

    assert response.status_code == 200
    items = response.json()["items"]
    assert [item["name"] for item in items] == SEEDED
    assert set(items[0]) == {"name", "min_mb_per_min", "max_mb_per_min"}


# --- Default profile -----------------------------------------------------------


def test_migration_seeds_one_default_profile(session):
    profiles = session.query(QualityProfile).all()

    assert len(profiles) == 1
    profile = profiles[0]
    assert profile.is_default is True
    assert profile.name
    assert profile.qualities
    assert set(profile.qualities) <= set(SEEDED)
    assert profile.cutoff in profile.qualities


def test_list_profiles(admin):
    response = admin.get(PROFILES_URL)

    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    assert set(items[0]) == {
        "id", "name", "qualities", "cutoff", "is_default",
        "format_scores", "min_format_score", "cutoff_format_score",
    }
    assert items[0]["is_default"] is True


# --- Create and edit profiles ----------------------------------------------------


def test_create_profile_keeps_the_given_order(admin):
    response = new_profile(admin)

    assert response.status_code == 201
    body = response.json()
    assert isinstance(body["id"], int)
    assert body["name"] == "HD"
    assert body["qualities"] == HD
    assert body["cutoff"] == "Bluray-1080p"
    assert body["is_default"] is False
    assert [item["name"] for item in admin.get(PROFILES_URL).json()["items"]][-1] == "HD"


def test_edit_profile(admin):
    profile_id = new_profile(admin).json()["id"]

    response = admin.put(
        f"{PROFILES_URL}/{profile_id}",
        json={"name": "UHD", "qualities": ["Remux-2160p", "Bluray-2160p"], "cutoff": "Remux-2160p"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body == {
        "id": profile_id,
        "name": "UHD",
        "qualities": ["Remux-2160p", "Bluray-2160p"],
        "cutoff": "Remux-2160p",
        "is_default": False,
        "format_scores": {},
        "min_format_score": 0,
        "cutoff_format_score": 0,
    }
    assert admin.get(PROFILES_URL).json()["items"][-1] == body


def test_editing_the_default_profile_keeps_it_default(admin):
    default = admin.get(PROFILES_URL).json()["items"][0]

    response = admin.put(
        f"{PROFILES_URL}/{default['id']}",
        json={"name": "Renamed", "qualities": HD, "cutoff": "WEBDL-1080p"},
    )

    assert response.status_code == 200
    assert response.json()["is_default"] is True


def test_edit_unknown_profile_is_not_found(admin):
    response = admin.put(
        f"{PROFILES_URL}/999", json={"name": "X", "qualities": HD, "cutoff": "Bluray-1080p"}
    )

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("qualities", "cutoff"),
    [
        ([], "Bluray-1080p"),
        (["Bluray-1080p", "Bluray-1080p"], "Bluray-1080p"),
        (["Bluray-1080p", "Nonsense-9000p"], "Bluray-1080p"),
        (["Unknown"], "Unknown"),
        (["CAM"], "CAM"),
        (HD, "Remux-2160p"),
    ],
    ids=["empty", "duplicate", "unknown-name", "not-seeded-unknown", "not-seeded-cam", "cutoff-not-allowed"],
)
def test_bad_profiles_are_rejected(admin, qualities, cutoff):
    response = new_profile(admin, qualities=qualities, cutoff=cutoff)

    assert response.status_code == 422
    assert len(admin.get(PROFILES_URL).json()["items"]) == 1


@pytest.mark.parametrize("body", [{}, {"name": "", "qualities": HD, "cutoff": "Bluray-1080p"}, {"name": "HD", "qualities": "Bluray-1080p", "cutoff": "Bluray-1080p"}])
def test_bad_profile_bodies_are_rejected(admin, body):
    assert admin.post(PROFILES_URL, json=body).status_code == 422


def test_bad_edit_is_rejected_and_changes_nothing(admin):
    created = new_profile(admin).json()

    response = admin.put(
        f"{PROFILES_URL}/{created['id']}",
        json={"name": "HD", "qualities": HD, "cutoff": "SDTV"},
    )

    assert response.status_code == 422
    assert admin.get(PROFILES_URL).json()["items"][-1] == created


def test_duplicate_profile_name_is_a_conflict(admin):
    new_profile(admin)

    assert new_profile(admin).status_code == 409


def test_renaming_onto_another_profile_name_is_a_conflict(admin):
    default_name = admin.get(PROFILES_URL).json()["items"][0]["name"]
    profile_id = new_profile(admin).json()["id"]

    response = admin.put(
        f"{PROFILES_URL}/{profile_id}",
        json={"name": default_name, "qualities": HD, "cutoff": "Bluray-1080p"},
    )

    assert response.status_code == 409


# --- Who can do what ---------------------------------------------------------------


def test_signed_out_users_are_refused(client):
    assert client.get(QUALITIES_URL).status_code == 401
    assert client.get(PROFILES_URL).status_code == 401
    assert new_profile(client).status_code == 401


def test_managers_can_list_but_not_change(client):
    login_as(client, Role.MANAGER)
    default_id = client.get(PROFILES_URL).json()["items"][0]["id"]

    assert client.get(QUALITIES_URL).status_code == 200
    assert client.get(PROFILES_URL).status_code == 200
    assert new_profile(client).status_code == 403
    assert client.put(
        f"{PROFILES_URL}/{default_id}", json={"name": "X", "qualities": HD, "cutoff": "Bluray-1080p"}
    ).status_code == 403


@pytest.mark.parametrize("role", [Role.REQUESTER, Role.VIEWER])
def test_requesters_and_viewers_cannot_see_profiles(client, role):
    login_as(client, role)

    assert client.get(QUALITIES_URL).status_code == 403
    assert client.get(PROFILES_URL).status_code == 403


# --- Adding a title ------------------------------------------------------------------


def tmdb_reply(request):
    if request.url.path == "/3/movie/603":
        return httpx.Response(200, json=json.loads((FIXTURES / "movie_603.json").read_text()))
    return httpx.Response(404, json=json.loads((FIXTURES / "error_404.json").read_text()))


@pytest.fixture
def adder(admin):
    with TmdbClient("key", transport=httpx.MockTransport(tmdb_reply)) as tmdb:
        admin.app.dependency_overrides[get_tmdb_client] = lambda: tmdb
        yield admin
        admin.app.dependency_overrides.clear()


def add_folder(session, path):
    folder = RootFolder(path=str(path))
    session.add(folder)
    session.commit()
    return folder.id


def add_movie(api, **extra):
    return api.post(TITLES_URL, json={"tmdb_id": 603, "type": "movie", **extra})


def default_profile_id(api):
    return api.get(PROFILES_URL).json()["items"][0]["id"]


def test_new_title_gets_the_default_profile_and_the_only_folder(adder, session, tmp_path):
    folder_id = add_folder(session, tmp_path)

    response = add_movie(adder)

    assert response.status_code == 201
    body = response.json()
    assert body["quality_profile_id"] == default_profile_id(adder)
    assert body["root_folder_id"] == folder_id
    stored = session.get(Title, body["id"])
    assert (stored.quality_profile_id, stored.root_folder_id) == (body["quality_profile_id"], folder_id)


def test_new_title_has_no_folder_when_none_exist(adder):
    body = add_movie(adder).json()

    assert body["root_folder_id"] is None
    assert body["quality_profile_id"] == default_profile_id(adder)


def test_new_title_is_refused_when_several_folders_and_no_default(adder, session, tmp_path):
    add_folder(session, tmp_path / "a")
    add_folder(session, tmp_path / "b")

    response = add_movie(adder)

    assert response.status_code == 422
    assert response.json()["detail"] == "Choose a root folder: more than one exists"
    session.expire_all()
    assert session.query(Title).count() == 0


def test_new_title_uses_the_given_profile_and_folder(adder, session, tmp_path):
    add_folder(session, tmp_path / "a")
    chosen = add_folder(session, tmp_path / "b")
    profile_id = new_profile(adder).json()["id"]

    response = add_movie(adder, quality_profile_id=profile_id, root_folder_id=chosen)

    assert response.status_code == 201
    assert response.json()["quality_profile_id"] == profile_id
    assert response.json()["root_folder_id"] == chosen


@pytest.mark.parametrize("field", ["quality_profile_id", "root_folder_id"])
def test_unknown_profile_or_folder_is_rejected(adder, session, field):
    response = add_movie(adder, **{field: 999})

    assert response.status_code == 422
    assert session.query(Title).count() == 0


# --- Migration ------------------------------------------------------------------------


def test_migration_0009_downgrades_and_upgrades_cleanly(client, settings, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    command.downgrade(config, "0008_root_folders")
    tables = set(inspect(engine).get_table_names())
    assert "quality_definitions" not in tables
    assert "quality_profiles" not in tables

    command.upgrade(config, "head")
    tables = set(inspect(engine).get_table_names())
    assert {"quality_definitions", "quality_profiles"} <= tables
    with client.app.state.session_factory() as session:
        assert session.query(QualityDefinition).count() == len(SEEDED)
        assert session.query(QualityProfile).count() == 1
