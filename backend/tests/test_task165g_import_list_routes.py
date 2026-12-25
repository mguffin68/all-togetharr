"""Task 165g — import list API routes (Gitea #79)."""

import pytest
from sqlalchemy import select

import all_togetharr.models  # noqa: F401
from all_togetharr.catalog.models import RootFolder, Title, TitleType
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.import_lists.models import ImportList
from all_togetharr.import_lists.routes import get_jellyfin_factory, get_tmdb_factory
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import TitleDetails, TmdbError, TmdbErrorKind
from all_togetharr.platform.auth.models import Role, User
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


def _login(client, role=Role.ADMIN, name="admin"):
    with client.app.state.session_factory() as s:
        if s.scalar(select(User.id).where(User.name_key == name.casefold())) is None:
            create_user(s, name, role, password=PASSWORD)
        s.commit()
    assert (
        client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD}).status_code
        == 200
    )


class FakeTmdb:
    """Context-manager fake TMDB client with list_items and details."""

    def __init__(self, items=None):
        self.items = list(items) if items is not None else []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def list_items(self, list_id):
        return list(self.items)

    def details(self, tmdb_id, title_type):
        return TitleDetails(
            tmdb_id=tmdb_id,
            type=title_type,
            name=f"Title {tmdb_id}",
            year=2020,
            overview="",
            poster_path=None,
            imdb_id=None,
            tvdb_id=None,
            runtime_minutes=None,
            seasons=[],
            release_dates=None,
        )


class FakeJellyfin:
    """Context-manager fake Jellyfin client; class attrs drive behaviour."""

    users = [{"id": "user-1", "name": "Mike"}]
    error = None

    def __init__(self, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def list_users(self):
        if FakeJellyfin.error is not None:
            raise JellyfinError(FakeJellyfin.error)
        return list(FakeJellyfin.users)


@pytest.fixture()
def fake_jellyfin():
    FakeJellyfin.users = [{"id": "user-1", "name": "Mike"}]
    FakeJellyfin.error = None
    yield FakeJellyfin
    FakeJellyfin.users = [{"id": "user-1", "name": "Mike"}]
    FakeJellyfin.error = None


def _tmdb_override(client, fake):
    client.app.dependency_overrides[get_tmdb_factory] = lambda: (lambda: fake)


def _jellyfin_override(client, factory):
    client.app.dependency_overrides[get_jellyfin_factory] = lambda: factory


def _create(client, **overrides):
    body = {"name": "Watchlist", "kind": "tmdb_list", "source": "8227"}
    body.update(overrides)
    return client.post("/api/v1/import-lists", json=body)


def test_create_tmdb_list_from_url_and_get_lists_it(client):
    _login(client)
    resp = _create(client, source="https://www.themoviedb.org/list/8227-my-list")
    assert resp.status_code == 201
    data = resp.json()
    assert data["source"] == "8227"
    assert data["enabled"] is True
    assert data["monitor"] == "all"
    assert data["minimum_availability"] == "released"
    assert data["search_on_add"] is False
    assert data["sync_interval_hours"] == 12
    assert data["last_synced_at"] is None
    listing = client.get("/api/v1/import-lists")
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["items"]] == [data["id"]]


@pytest.mark.parametrize(
    "body",
    [
        {"name": "  ", "kind": "tmdb_list", "source": "8227"},
        {"name": "Watchlist", "kind": "trakt", "source": "8227"},
        {"name": "Watchlist", "kind": "tmdb_list", "source": "abc"},
        {"name": "Watchlist", "kind": "jellyfin_favorites", "source": "../x"},
        {"name": "Watchlist", "kind": "tmdb_list", "source": "8227", "movie_root_folder_id": 999},
        {"name": "Watchlist", "kind": "tmdb_list", "source": "8227", "monitor": "bogus"},
        {"name": "Watchlist", "kind": "tmdb_list", "source": "8227", "sync_interval_hours": 0},
        {"name": "Watchlist", "kind": "tmdb_list", "source": "8227", "sync_interval_hours": 169},
    ],
)
def test_create_validation(client, body):
    _login(client)
    assert client.post("/api/v1/import-lists", json=body).status_code == 422


def test_duplicate_name_conflict(client):
    _login(client)
    assert _create(client).status_code == 201
    resp = _create(client, name="Watchlist")
    assert resp.status_code == 409
    assert resp.json()["detail"] == "An import list with that name already exists"


def test_jellyfin_source_stored_lowercased(client):
    _login(client)
    resp = _create(
        client,
        name="Favorites",
        kind="jellyfin_favorites",
        source="A1B2C3D4-E5F6-7890-ABCD-EF1234567890",
    )
    assert resp.status_code == 201
    assert resp.json()["source"] == "a1b2c3d4-e5f6-7890-abcd-ef1234567890"


def test_put_updates_and_kind_immutable(client):
    _login(client)
    list_id = _create(client).json()["id"]
    resp = client.put(
        f"/api/v1/import-lists/{list_id}",
        json={"search_on_add": True, "sync_interval_hours": 24, "kind": "jellyfin_favorites"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["search_on_add"] is True
    assert data["sync_interval_hours"] == 24
    assert data["kind"] == "tmdb_list"
    assert client.put("/api/v1/import-lists/999", json={"enabled": False}).status_code == 404


def _seed_ids(client):
    """Create one quality profile and two root folders; return their ids."""
    with client.app.state.session_factory() as s:
        profile = QualityProfile(
            name="Task 165g HD",
            qualities=["WEBDL-1080p"],
            cutoff="WEBDL-1080p",
            is_default=False,
        )
        movie_folder = RootFolder(path="/media/movies")
        series_folder = RootFolder(path="/media/series")
        s.add_all([profile, movie_folder, series_folder])
        s.commit()
        return profile.id, movie_folder.id, series_folder.id


def test_put_null_resets_ids_to_default(client):
    _login(client)
    profile_id, movie_folder_id, series_folder_id = _seed_ids(client)
    resp = _create(
        client,
        quality_profile_id=profile_id,
        movie_root_folder_id=movie_folder_id,
        series_root_folder_id=series_folder_id,
    )
    assert resp.status_code == 201
    list_id = resp.json()["id"]
    resp = client.put(
        f"/api/v1/import-lists/{list_id}",
        json={
            "quality_profile_id": None,
            "movie_root_folder_id": None,
            "series_root_folder_id": None,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["quality_profile_id"] is None
    assert data["movie_root_folder_id"] is None
    assert data["series_root_folder_id"] is None
    with client.app.state.session_factory() as s:
        row = s.get(ImportList, list_id)
        assert row.quality_profile_id is None
        assert row.movie_root_folder_id is None
        assert row.series_root_folder_id is None


def test_put_other_field_leaves_ids_unchanged(client):
    _login(client)
    profile_id, movie_folder_id, series_folder_id = _seed_ids(client)
    resp = _create(
        client,
        quality_profile_id=profile_id,
        movie_root_folder_id=movie_folder_id,
        series_root_folder_id=series_folder_id,
    )
    assert resp.status_code == 201
    list_id = resp.json()["id"]
    resp = client.put(f"/api/v1/import-lists/{list_id}", json={"name": "Renamed"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Renamed"
    assert data["quality_profile_id"] == profile_id
    assert data["movie_root_folder_id"] == movie_folder_id
    assert data["series_root_folder_id"] == series_folder_id


def test_delete_removes_list_but_keeps_titles(client, fake_jellyfin):
    _login(client)
    fake = FakeTmdb([(603, TitleType.MOVIE)])
    _tmdb_override(client, fake)
    list_id = _create(client).json()["id"]
    assert client.post(f"/api/v1/import-lists/{list_id}/sync").status_code == 200
    with client.app.state.session_factory() as s:
        assert s.scalar(select(Title.id).where(Title.tmdb_id == 603)) is not None
    assert client.delete(f"/api/v1/import-lists/{list_id}").status_code == 204
    assert client.get("/api/v1/import-lists").json()["items"] == []
    with client.app.state.session_factory() as s:
        assert s.scalar(select(Title.id).where(Title.tmdb_id == 603)) is not None


def test_sync_adds_titles(client, fake_jellyfin):
    _login(client)
    fake = FakeTmdb([(603, TitleType.MOVIE)])
    _tmdb_override(client, fake)
    list_id = _create(client).json()["id"]
    resp = client.post(f"/api/v1/import-lists/{list_id}/sync")
    assert resp.status_code == 200
    assert resp.json()["last_added"] == 1
    with client.app.state.session_factory() as s:
        assert s.scalar(select(Title.id).where(Title.tmdb_id == 603)) is not None


def test_sync_tmdb_not_configured_records_error(client, fake_jellyfin):
    _login(client)

    def raising_factory():
        raise TmdbError(TmdbErrorKind.NOT_CONFIGURED)

    client.app.dependency_overrides[get_tmdb_factory] = lambda: raising_factory
    list_id = _create(client).json()["id"]
    resp = client.post(f"/api/v1/import-lists/{list_id}/sync")
    assert resp.status_code == 200
    assert resp.json()["last_error"] == "not_configured"


def test_jellyfin_users_routes(client, fake_jellyfin):
    _login(client)
    assert client.get("/api/v1/import-lists/jellyfin-users").status_code == 409
    with client.app.state.session_factory() as s:
        s.add(
            MediaServer(
                base_url="http://jellyfin.local:8096",
                api_key_encrypted=client.app.state.secret_box.encrypt("KEY"),
                enabled=True,
            )
        )
        s.commit()
    _jellyfin_override(client, FakeJellyfin)
    resp = client.get("/api/v1/import-lists/jellyfin-users")
    assert resp.status_code == 200
    assert resp.json() == {"items": [{"id": "user-1", "name": "Mike"}]}
    FakeJellyfin.error = "unreachable"
    resp = client.get("/api/v1/import-lists/jellyfin-users")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "Jellyfin: unreachable"
    assert "KEY" not in resp.text


@pytest.mark.parametrize("role", [Role.MANAGER, Role.REQUESTER])
def test_non_admin_forbidden(client, role):
    name = role.value.lower()
    _login(client, role=role, name=name)
    assert client.get("/api/v1/import-lists").status_code == 403
    assert (
        client.post(
            "/api/v1/import-lists",
            json={"name": "Watchlist", "kind": "tmdb_list", "source": "8227"},
        ).status_code
        == 403
    )