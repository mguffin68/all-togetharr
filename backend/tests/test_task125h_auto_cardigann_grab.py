"""Task 125h: auto-search passes cardigann_factory through to grab_release.

Calls auto_search_title() with a fake cardigann factory and a fake client.
No HTTP. No route layer.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.auto import auto_search_title
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

URL = "https://t.test/download.php?id=7&passkey=PK123456"


# ---------------------------------------------------------------------------
# Fixtures (copied from test_task123d_grab_cardigann_guard.py)
# ---------------------------------------------------------------------------


@pytest.fixture()
def db_session(tmp_path):
    """In-memory SQLite DB with all migrations applied."""
    db_file = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_file}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def cardigann_indexer(db_session, secret_box):
    """Cardigann indexer row, committed and refreshed."""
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


@pytest.fixture()
def client_config(db_session, secret_box):
    """Download client config, committed and refreshed."""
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
    db_session.refresh(c)
    return c


def make_release(db_session, title, indexer, secret_box, **overrides):
    """Build a Release row for the given title/indexer, committed and refreshed."""
    kwargs = dict(
        title_id=title.id,
        indexer_id=indexer.id,
        indexer_name=indexer.name,
        guid="http://example.com/guid",
        name="Movie.Name.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=10,
        quality="Web-DL-1080p",
        accepted=True,
        rejections=[],
        flags=["freeleech"],
    )
    kwargs.update(overrides)
    r = Release(**kwargs)
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)
    return r


class FakeClient:
    """Records add() requests; never touches the network."""

    def __init__(self, *a, **kw):
        self.added = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def ensure_category(self, name):
        pass

    def add(self, request):
        self.added.append(request)


def fake_client_factory(client_holder):
    def factory(u, k, p):
        client = FakeClient()
        client_holder.append(client)
        return client
    return factory


def make_cardigann_factory(calls, fetched):
    """A fake cardigann factory: records (indexer.id, url), yields an adapter."""

    def factory(indexer):
        class Adapter:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return None

            def download(self, url):
                calls.append((indexer.id, url))
                return fetched

        return Adapter()

    return factory


def _approved_movie(db_session, tmdb_id, name):
    """An eligible, monitored APPROVED movie, committed and refreshed."""
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=2024,
        status=TitleStatus.APPROVED,
        monitored=True,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_auto_search_cardigann_release_grabbed_via_factory(
    db_session, cardigann_indexer, client_config, secret_box,
):
    """A cardigann .torrent release is grabbed through cardigann_factory."""
    title = _approved_movie(db_session, 9995, "Auto Cardigann Grab Movie")

    release = make_release(
        db_session, title, cardigann_indexer, secret_box,
        guid="http://example.com/cardigann-guid",
        name="Auto.Cardigann.Grab.Movie.2024.2160p.WEB-DL.x264",
        score=200,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    calls = []
    client_holder = []

    def torznab_factory(base_url, api_key):
        raise AssertionError("search must not run with recheck=True")

    outcome = auto_search_title(
        db_session,
        title.id,
        secret_box=secret_box,
        torznab_factory=torznab_factory,
        cardigann_factory=make_cardigann_factory(
            calls, fetched=FetchedRelease(torrent_bytes=b"d4:infode")
        ),
        client_factory=fake_client_factory(client_holder),
        recheck=True,
    )

    assert outcome == "grabbed"
    download = db_session.query(Download).one()
    assert download.release_guid == release.guid
    assert download.title_id == title.id
    assert calls == [(cardigann_indexer.id, URL)]
    added = [req for c in client_holder for req in c.added]
    assert len(added) == 1
    assert added[0].torrent_bytes == b"d4:infode"
