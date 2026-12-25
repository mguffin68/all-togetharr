"""Task 125f: grab_release cardigann download — tests.

Calls grab_release() directly with a fake cardigann factory and a fake fetcher.
No HTTP. No route layer.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.fetch import FetchedRelease, ReleaseFetchError
from all_togetharr.downloads.grab import ReleaseUnavailable, grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer, IndexerEvent
from all_togetharr.indexers.torznab import TorznabError, TorznabErrorKind
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"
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
def user():
    class User:
        id = 42
        name = "tester"
    return User()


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
def torznab_indexer(db_session, secret_box):
    """Torznab indexer with encrypted API key, committed and refreshed."""
    idx = Indexer(
        name="TorznabIndexer",
        kind="torznab",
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


@pytest.fixture()
def title_session(db_session):
    """Title in SEARCHING status, committed and refreshed."""
    t = Title(
        type=TitleType.MOVIE,
        tmdb_id=9999,
        name="Test Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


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


def make_cardigann_factory(calls, fetched=None, error=None):
    """A fake cardigann factory: records (indexer.id, url), yields an adapter."""

    def factory(indexer):
        class Adapter:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return None

            def download(self, url):
                calls.append((indexer.id, url))
                if error is not None:
                    raise error
                return fetched

        return Adapter()

    return factory


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_cardigann_release_fetches_torrent_bytes(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    calls = []
    fetcher_calls = []

    def fake_fetcher(url):
        fetcher_calls.append(url)
        return FetchedRelease(magnet="magnet:?fake")

    client_holder = []

    download = grab_release(
        db_session, release, user=user,
        secret_box=secret_box,
        client_factory=fake_client_factory(client_holder),
        fetcher=fake_fetcher,
        cardigann_factory=make_cardigann_factory(
            calls, fetched=FetchedRelease(torrent_bytes=b"d4:infode")
        ),
    )

    assert isinstance(download, Download)
    assert calls == [(cardigann_indexer.id, URL)]
    assert fetcher_calls == [], "fetcher must not be called for cardigann releases"
    assert len(client_holder) == 1
    assert len(client_holder[0].added) == 1
    assert client_holder[0].added[0].torrent_bytes == b"d4:infode"
    events = db_session.query(IndexerEvent).filter(
        IndexerEvent.indexer_id == cardigann_indexer.id
    ).all()
    assert len(events) == 1
    assert events[0].kind == "grab"
    assert events[0].ok is True


def test_cardigann_release_fetches_magnet(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    calls = []
    client_holder = []

    download = grab_release(
        db_session, release, user=user,
        secret_box=secret_box,
        client_factory=fake_client_factory(client_holder),
        cardigann_factory=make_cardigann_factory(
            calls, fetched=FetchedRelease(magnet="magnet:?xt=urn:btih:abc")
        ),
    )

    assert isinstance(download, Download)
    assert calls == [(cardigann_indexer.id, URL)]
    assert client_holder[0].added[0].magnet == "magnet:?xt=urn:btih:abc"


def test_torznab_fetcher_magnet_goes_through_step6(
    db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """A torznab fetch that returns a magnet adds it (the 302->magnet gap)."""
    clean_url = "https://indexer.example.com/download?pass=***&auth=xyz"
    release = make_release(
        db_session, title_session, torznab_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(clean_url),
        magnet_url=None,
    )

    def fake_fetcher(url):
        return FetchedRelease(magnet="magnet:?xt=urn:btih:t")

    client_holder = []

    download = grab_release(
        db_session, release, user=user,
        secret_box=secret_box,
        client_factory=fake_client_factory(client_holder),
        fetcher=fake_fetcher,
    )

    assert isinstance(download, Download)
    assert client_holder[0].added[0].magnet == "magnet:?xt=urn:btih:t"


def test_cardigann_download_failure_records_event_and_raises(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    calls = []
    client_holder = []

    with pytest.raises(ReleaseFetchError) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(client_holder),
            cardigann_factory=make_cardigann_factory(
                calls, error=ReleaseFetchError("unauthorized")
            ),
        )

    assert exc_info.value.kind == "unauthorized"
    assert "PK123456" not in str(exc_info.value)
    events = db_session.query(IndexerEvent).filter(
        IndexerEvent.indexer_id == cardigann_indexer.id
    ).all()
    assert len(events) == 1
    assert events[0].kind == "grab"
    assert events[0].ok is False
    assert events[0].error_kind == "fetch_failed"
    assert db_session.query(Download).count() == 0


def test_cardigann_factory_torznab_error_definition_maps_to_bad_response(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    def factory(indexer):
        raise TorznabError(TorznabErrorKind.DEFINITION)

    client_holder = []

    with pytest.raises(ReleaseFetchError) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(client_holder),
            cardigann_factory=factory,
        )

    assert exc_info.value.kind == "bad_response"
    events = db_session.query(IndexerEvent).filter(
        IndexerEvent.indexer_id == cardigann_indexer.id
    ).all()
    assert len(events) == 1
    assert events[0].ok is False
    assert events[0].error_kind == "fetch_failed"
    assert db_session.query(Download).count() == 0


def test_cardigann_factory_torznab_error_unauthorized_maps_to_unauthorized(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    def factory(indexer):
        raise TorznabError(TorznabErrorKind.UNAUTHORIZED)

    client_holder = []

    with pytest.raises(ReleaseFetchError) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(client_holder),
            cardigann_factory=factory,
        )

    assert exc_info.value.kind == "unauthorized"


def test_cardigann_release_without_factory_raises_unavailable(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(URL),
        magnet_url=None,
    )

    client_holder = []

    with pytest.raises(ReleaseUnavailable) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(client_holder),
        )

    assert str(exc_info.value) == (
        f"Indexer {cardigann_indexer.name} can't download .torrent files yet; pick a magnet release"
    )
    assert db_session.query(Download).count() == 0
