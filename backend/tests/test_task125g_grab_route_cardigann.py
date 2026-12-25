"""Task 125g: grab route cardigann path — tests.

HTTP-level tests of POST /api/v1/releases/{id}/grab with a cardigann indexer.
"""

import pytest

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.fetch import FetchedRelease, ReleaseFetchError
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.factory import get_cardigann_factory
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"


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


# ---------------------------------------------------------------------------
# Helpers – seed data
# ---------------------------------------------------------------------------


def seed_title(client, name="Test Movie", year=2024):
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=9999,
            name=name,
            year=year,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        return t


def seed_cardigann_indexer(client):
    with client.app.state.session_factory() as db_session:
        secret_box = client.app.state.secret_box
        idx = Indexer(
            name="CardigannIndexer",
            kind="cardigann",
            definition_file="x",
            url="https://t.test/",
            settings_encrypted=secret_box.encrypt("{}"),
            base_url=None,
            api_key_encrypted=None,
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        return idx


def seed_client_config(client):
    with client.app.state.session_factory() as db_session:
        secret_box = client.app.state.secret_box
        c = DownloadClientModel(
            kind="qbittorrent",
            base_url="https://qb.example.com",
            username="qbuser",
            password_encrypted=secret_box.encrypt("qbpass"),
            category="movies",
            enabled=True,
        )
        db_session.add(c)
        db_session.commit()


def seed_release(client, title_id, indexer_id, download_url_encrypted, **kwargs):
    with client.app.state.session_factory() as db_session:
        r = Release(
            title_id=title_id,
            indexer_id=indexer_id,
            indexer_name="CardigannIndexer",
            guid="http://example.com/guid",
            name="Movie.Name.2024.1080p.WEB-DL.x264",
            size_bytes=2_000_000_000,
            seeders=10,
            quality="Web-DL-1080p",
            accepted=True,
            rejections=[],
            flags=["freeleech"],
            download_url_encrypted=download_url_encrypted,
            magnet_url=None,
            **kwargs,
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        return r


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeAdapter:
    def __init__(self, factory):
        self.factory = factory

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def download(self, url):
        self.factory.urls.append(url)
        if self.factory.error is not None:
            raise self.factory.error
        return self.factory.result


class FakeCardigannFactory:
    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.urls = []

    def __call__(self, indexer):
        return FakeAdapter(self)


class MockClient:
    def __init__(self):
        self.added = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def ensure_category(self, name):
        pass

    def add(self, request):
        self.added.append(request)


def install_overrides(admin, fake, client):
    from all_togetharr.downloads.routes import get_download_client_factory

    def cf(u, k, p):
        return client

    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: fake


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_cardigann_download_url_grabs_torrent_bytes(admin):
    title = seed_title(admin)
    indexer = seed_cardigann_indexer(admin)
    seed_client_config(admin)
    secret_box = admin.app.state.secret_box
    release = seed_release(
        admin, title.id, indexer.id,
        download_url_encrypted=secret_box.encrypt(
            "https://t.test/download.php?id=7&passkey=PK123456"
        ),
    )

    fake = FakeCardigannFactory(result=FetchedRelease(torrent_bytes=b"d4:infode"))
    client = MockClient()
    install_overrides(admin, fake, client)

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 201
    assert fake.urls == ["https://t.test/download.php?id=7&passkey=PK123456"]
    assert len(client.added) == 1
    assert client.added[0].torrent_bytes == b"d4:infode"


def test_cardigann_download_url_fetch_error_returns_502(admin):
    title = seed_title(admin)
    indexer = seed_cardigann_indexer(admin)
    seed_client_config(admin)
    secret_box = admin.app.state.secret_box
    release = seed_release(
        admin, title.id, indexer.id,
        download_url_encrypted=secret_box.encrypt(
            "https://t.test/download.php?id=7&passkey=PK123456"
        ),
    )

    fake = FakeCardigannFactory(error=ReleaseFetchError("unauthorized"))
    client = MockClient()
    install_overrides(admin, fake, client)

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 502
    assert response.json()["error_kind"] == "indexer_unauthorized"
    assert "PK123456" not in response.text


def test_cardigann_no_factory_returns_409(admin):
    title = seed_title(admin)
    indexer = seed_cardigann_indexer(admin)
    seed_client_config(admin)
    secret_box = admin.app.state.secret_box
    release = seed_release(
        admin, title.id, indexer.id,
        download_url_encrypted=secret_box.encrypt(
            "https://t.test/download.php?id=7&passkey=PK123456"
        ),
    )

    client = MockClient()
    from all_togetharr.downloads.routes import get_download_client_factory

    def cf(u, k, p):
        return client

    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_cardigann_factory] = lambda: None

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    admin.app.dependency_overrides.clear()

    assert response.status_code == 409
    assert "pick a magnet release" in response.json()["detail"]
