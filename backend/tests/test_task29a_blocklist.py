"""Task 29a: Blocklist – model, service, search integration, grab enforcement."""

import uuid

import pytest
from alembic import command
from sqlalchemy import inspect as sa_inspect

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.blocklist import (
    add_to_blocklist,
    is_blocklisted,
    list_for_title,
)
from all_togetharr.downloads.models import BlocklistEntry, Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.migrations import alembic_config

PASSWORD = "correct horse battery"
API_KEY = "indexer-key-abcde-12345"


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
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session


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


def seed_indexer(client):
    with client.app.state.session_factory() as db_session:
        secret_box = client.app.state.secret_box
        idx = Indexer(
            name="TestIndexer",
            base_url="https://indexer.example.com",
            api_key_encrypted=secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        return idx


def seed_blocklist_entry(
    session, title_id, indexer_id, guid=None, name="Test Release", reason="client_error",
):
    entry = BlocklistEntry(
        title_id=title_id,
        indexer_id=indexer_id,
        release_guid=guid,
        release_name=name,
        reason=reason,
        download_id=None,
    )
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return entry


# ---------------------------------------------------------------------------
# Matching – is_blocklisted
# ---------------------------------------------------------------------------


def test_guid_match(session, client):
    """A matching guid on the same indexer returns True."""
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=1111,
            name="Match Movie",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        title_id = t.id

        idx = Indexer(
            name="Idx",
            base_url="https://idx.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        indexer_id = idx.id

        session.add(BlocklistEntry(
            title_id=title_id,
            indexer_id=indexer_id,
            release_guid="http://example.com/guid-abc",
            release_name="Match Release",
            reason="client_error",
        ))
        session.commit()

    entries = list_for_title(session, title_id)
    assert is_blocklisted(
        entries, indexer_id=indexer_id,
        guid="http://example.com/guid-abc", name="Match Release",
    ) is True


def test_name_match_when_guid_null(session, client):
    """Name match works when the stored guid is null."""
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=2222,
            name="Name Match Movie",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        title_id = t.id

        idx = Indexer(
            name="Idx",
            base_url="https://idx.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        indexer_id = idx.id

        session.add(BlocklistEntry(
            title_id=title_id,
            indexer_id=indexer_id,
            release_guid=None,
            release_name="Name Match Release",
            reason="client_error",
        ))
        session.commit()

    entries = list_for_title(session, title_id)
    assert is_blocklisted(
        entries, indexer_id=indexer_id, guid=None,
        name="Name Match Release",
    ) is True


def test_name_match_when_search_guid_null(session, client):
    """Name match works when the searching guid is null."""
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=3333,
            name="Null Guid Movie",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        title_id = t.id

        idx = Indexer(
            name="Idx",
            base_url="https://idx.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)
        indexer_id = idx.id

        session.add(BlocklistEntry(
            title_id=title_id,
            indexer_id=indexer_id,
            release_guid="http://example.com/guid-xyz",
            release_name="Null Guid Release",
            reason="client_error",
        ))
        session.commit()

    entries = list_for_title(session, title_id)
    assert is_blocklisted(
        entries, indexer_id=indexer_id, guid=None,
        name="Null Guid Release",
    ) is True


def test_different_indexer_does_not_match(session, client):
    """A blocklisted entry from a different indexer does not match."""
    with client.app.state.session_factory() as db_session:
        t = Title(
            type=TitleType.MOVIE,
            tmdb_id=4444,
            name="Diff Indexer Movie",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t)
        db_session.commit()
        db_session.refresh(t)
        title_id = t.id

        idx1 = Indexer(
            name="Idx1",
            base_url="https://idx1.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx1)
        db_session.commit()
        db_session.refresh(idx1)

        idx2 = Indexer(
            name="Idx2",
            base_url="https://idx2.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx2)
        db_session.commit()
        db_session.refresh(idx2)

        session.add(BlocklistEntry(
            title_id=title_id,
            indexer_id=idx1.id,
            release_guid="http://example.com/guid-diff",
            release_name="Diff Indexer Release",
            reason="client_error",
        ))
        session.commit()

    entries = list_for_title(session, title_id)
    assert is_blocklisted(
        entries, indexer_id=idx2.id,
        guid="http://example.com/guid-diff",
        name="Diff Indexer Release",
    ) is False


def test_different_title_does_not_match(session, client):
    """A blocklisted entry from a different title does not match."""
    with client.app.state.session_factory() as db_session:
        t1 = Title(
            type=TitleType.MOVIE,
            tmdb_id=5555,
            name="Title A",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t1)
        db_session.commit()
        db_session.refresh(t1)
        t1_id = t1.id

        t2 = Title(
            type=TitleType.MOVIE,
            tmdb_id=6666,
            name="Title B",
            year=2024,
            status=TitleStatus.SEARCHING,
        )
        db_session.add(t2)
        db_session.commit()
        db_session.refresh(t2)
        t2_id = t2.id

        idx = Indexer(
            name="Idx",
            base_url="https://idx.example.com",
            api_key_encrypted=client.app.state.secret_box.encrypt(API_KEY),
            categories=[2000],
            priority=25,
            enabled=True,
        )
        db_session.add(idx)
        db_session.commit()
        db_session.refresh(idx)

        session.add(BlocklistEntry(
            title_id=t1_id,
            indexer_id=idx.id,
            release_guid="http://example.com/guid-other",
            release_name="Other Title Release",
            reason="client_error",
        ))
        session.commit()
        idx_id = idx.id

    entries = list_for_title(session, t2_id)
    assert is_blocklisted(
        entries, indexer_id=idx_id,
        guid="http://example.com/guid-other",
        name="Other Title Release",
    ) is False


# ---------------------------------------------------------------------------
# Search marks blocklisted release rejected
# ---------------------------------------------------------------------------


def test_search_marks_blocklisted_release_rejected(admin, session, monkeypatch):
    """A blocklisted release is rejected with the blocklisted code."""
    title = seed_title(admin, name="Blocklist Movie")
    idx = seed_indexer(admin)
    session.commit()

    # Add a blocklist entry
    session.add(BlocklistEntry(
        title_id=title.id,
        indexer_id=idx.id,
        release_guid="http://example.com/blocklisted-guid",
        release_name="Blocklist Movie 2024 1080p WEB-DL x264",
        reason="client_error",
    ))
    session.commit()

    import all_togetharr.indexers.routes as routes_mod

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def caps(self):
            from all_togetharr.indexers.torznab import Caps
            return Caps(movie_search_params=frozenset(["q"]), categories=[2000])
        def search_movie(self, *a, **kw):
            from all_togetharr.indexers.torznab import TorznabRelease
            return [
                TorznabRelease(
                    guid="http://example.com/blocklisted-guid",
                    title="Blocklist Movie 2024 1080p WEB-DL x264",
                    size_bytes=1073741824,
                    seeders=10,
                    peers=5,
                    download_url="http://example.com/dl",
                    magnet_url="magnet:...",
                    published_at=None,
                    info_url="http://example.com/info",
                    flags=frozenset(),
                ),
                TorznabRelease(
                    guid="http://example.com/other-guid",
                    title="Blocklist Movie 2024 720p WEB-DL x264",
                    size_bytes=536870912,
                    seeders=5,
                    peers=2,
                    download_url="http://example.com/dl2",
                    magnet_url="magnet:...",
                    published_at=None,
                    info_url="http://example.com/info2",
                    flags=frozenset(),
                ),
            ]

    monkeypatch.setattr(routes_mod, "TorznabClient", MockClient)  # type: ignore

    response = admin.get(f"/api/v1/titles/{title.id}/releases")

    assert response.status_code == 200
    body = response.json()
    releases = body["releases"]
    assert len(releases) == 2

    # The blocklisted one should be rejected
    blocklisted_rel = next(r for r in releases if r["guid"] == "http://example.com/blocklisted-guid")
    assert blocklisted_rel["accepted"] is False
    assert blocklisted_rel["score"] == 0
    assert any(r["code"] == "blocklisted" for r in blocklisted_rel["rejections"])

    # The other release should still be evaluated normally
    other_rel = next(r for r in releases if r["guid"] == "http://example.com/other-guid")
    # 720p might be rejected for quality reasons depending on profile, but NOT for blocklisted
    assert all(r["code"] != "blocklisted" for r in other_rel["rejections"])


# ---------------------------------------------------------------------------
# Grab of blocklisted release: 409 without override, 201 with it
# ---------------------------------------------------------------------------


def test_grab_blocklisted_release_returns_409(admin, session):
    """Grabbing a blocklisted release returns 409 without override."""
    title = seed_title(admin, name="Grab Blocklist Movie")
    seed_indexer(admin)
    seed_client_config(admin)
    session.commit()

    # Add a blocklist entry
    session.add(BlocklistEntry(
        title_id=title.id,
        indexer_id=1,
        release_guid="http://example.com/grab-blocklisted",
        release_name="Grab Blocklist Movie 2024 1080p WEB-DL x264",
        reason="client_error",
    ))
    session.commit()

    # Create a release that matches the blocklist (accepted=False due to blocklist)
    with admin.app.state.session_factory() as db_session:
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/grab-blocklisted",
            name="Grab Blocklist Movie 2024 1080p WEB-DL x264",
            size_bytes=2_000_000_000,
            seeders=10,
            peers=2,
            quality="Web-DL-1080p",
            accepted=False,
            rejections=[{"code": "blocklisted", "message": "Release is blocklisted"}],
            magnet_url="magnet:?xt=urn:btih:default",
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        release = r

    response = admin.post(f"/api/v1/releases/{release.id}/grab")

    assert response.status_code == 409


def test_grab_blocklisted_release_returns_201_with_override(admin, session):
    """Grabbing a blocklisted release with override returns 201."""
    title = seed_title(admin, name="Override Blocklist Movie")
    seed_indexer(admin)
    seed_client_config(admin)
    session.commit()

    # Add a blocklist entry
    session.add(BlocklistEntry(
        title_id=title.id,
        indexer_id=1,
        release_guid="http://example.com/override-blocklisted",
        release_name="Override Blocklist Movie 2024 1080p WEB-DL x264",
        reason="client_error",
    ))
    session.commit()

    # Create a release that matches the blocklist (accepted=False due to blocklist)
    with admin.app.state.session_factory() as db_session:
        r = Release(
            title_id=title.id,
            indexer_id=1,
            indexer_name="TestIndexer",
            guid="http://example.com/override-blocklisted",
            name="Override Blocklist Movie 2024 1080p WEB-DL x264",
            size_bytes=2_000_000_000,
            seeders=10,
            peers=2,
            quality="Web-DL-1080p",
            accepted=False,
            rejections=[{"code": "blocklisted", "message": "Release is blocklisted"}],
            magnet_url="magnet:?xt=urn:btih:default",
        )
        db_session.add(r)
        db_session.commit()
        db_session.refresh(r)
        release = r

    def mock_fetcher(url):
        from all_togetharr.downloads.fetch import FetchedRelease
        return FetchedRelease(magnet="magnet:?xt=urn:btih:test")

    from all_togetharr.downloads.routes import get_download_client_factory, get_release_fetcher

    class MockClient:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def ensure_category(self, name): pass
        def add(self, request): pass

    def cf(u, k, p):
        return MockClient()
    admin.app.dependency_overrides[get_download_client_factory] = lambda: cf
    admin.app.dependency_overrides[get_release_fetcher] = lambda: mock_fetcher

    response = admin.post(f"/api/v1/releases/{release.id}/grab", json={"override": True})

    admin.app.dependency_overrides.clear()

    assert response.status_code == 201


# ---------------------------------------------------------------------------
# add_to_blocklist helper
# ---------------------------------------------------------------------------


def test_add_to_blocklist_copies_fields_and_flushes(admin, session, client):
    """add_to_blocklist copies title_id, indexer_id, release_guid,
    release_name and id from the download, then flushes."""
    title = seed_title(admin, name="Add Blocklist Movie")
    idx = seed_indexer(admin)
    session.commit()

    with admin.app.state.session_factory() as db_session:
        download = Download(
            title_id=title.id,
            client_kind="qbittorrent",
            client_tag=f"at-{uuid.uuid4().hex}",
            release_name="Add Blocklist Release",
            release_guid="http://example.com/add-guid",
            indexer_id=idx.id,
            indexer_name="TestIndexer",
            size_bytes=1_000_000_000,
            state="failed",
            error_kind="client_error",
        )
        db_session.add(download)
        db_session.flush()
        db_session.refresh(download)
        download_id = download.id

    entry = add_to_blocklist(db_session, download, "client_error")
    # flush was called, so the entry should have an id
    assert entry.id is not None
    assert entry.title_id == title.id
    assert entry.indexer_id == idx.id
    assert entry.release_guid == "http://example.com/add-guid"
    assert entry.release_name == "Add Blocklist Release"
    assert entry.reason == "client_error"
    assert entry.download_id == download_id

    # Verify the entry is queryable
    entries = list_for_title(db_session, title.id)
    assert len(entries) == 1


# ---------------------------------------------------------------------------
# Download.stalled_since column exists
# ---------------------------------------------------------------------------


def test_download_has_stalled_since_column(session):
    """The Download model has a stalled_since column that is nullable."""
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=7777,
        name="Stalled Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
    )
    session.add(title)
    session.commit()
    session.refresh(title)

    d = Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag=f"at-{uuid.uuid4().hex}",
        release_name="Stalled Release",
        indexer_id=1,
        indexer_name="Idx",
        size_bytes=1_000_000_000,
        state="stalled",
    )
    session.add(d)
    session.flush()
    session.refresh(d)
    assert d.stalled_since is None


# ---------------------------------------------------------------------------
# Migration upgrade/downgrade round trip
# ---------------------------------------------------------------------------


def test_migration_0017_upgrade_downgrade(settings, tmp_path, monkeypatch):
    from all_togetharr.platform.db import create_db_engine
    from all_togetharr.platform.migrations import run_migrations

    engine = create_db_engine(settings)
    run_migrations(engine)

    insp = sa_inspect(engine)
    assert "blocklist" in insp.get_table_names()

    cols = {c["name"] for c in insp.get_columns("blocklist")}
    assert "id" in cols
    assert "title_id" in cols
    assert "indexer_id" in cols
    assert "release_guid" in cols
    assert "release_name" in cols
    assert "reason" in cols
    assert "download_id" in cols
    assert "created_at" in cols

    # stalled_since should be on downloads
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "stalled_since" in download_cols

    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0016_downloads")

    insp = sa_inspect(engine)
    assert "blocklist" not in insp.get_table_names()
    download_cols = {c["name"] for c in insp.get_columns("downloads")}
    assert "stalled_since" not in download_cols

    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")

    insp = sa_inspect(engine)
    assert "blocklist" in insp.get_table_names()

    engine.dispose()


# ---------------------------------------------------------------------------
# Fixture setup
# ---------------------------------------------------------------------------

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
