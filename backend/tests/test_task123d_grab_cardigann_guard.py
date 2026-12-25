"""Task 123d: grab_release cardigann guard — tests.

Calls grab_release() directly with fake clients and a fake fetcher.
No HTTP. No route layer.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.auto import auto_search_title
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.grab import GrabConflict, ReleaseUnavailable, grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "indexer-key-abcde-12345"


# ---------------------------------------------------------------------------
# Fixtures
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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_cardigann_download_url_raises_conflict(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    """Cardigann release with a download URL and no magnet raises GrabConflict."""
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt("https://t.test/download?pass=***"),
        magnet_url=None,
    )

    fetcher_calls = []

    def fake_fetcher(url):
        fetcher_calls.append(url)
        return FetchedRelease(magnet="magnet:?fake")

    client_holder = []

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(client_holder),
            fetcher=fake_fetcher,
        )

    assert str(exc_info.value) == (
        f"Indexer {cardigann_indexer.name} can't download .torrent files yet; pick a magnet release"
    )
    assert isinstance(exc_info.value, ReleaseUnavailable)
    assert fetcher_calls == [], "fetcher must not be called for cardigann .torrent releases"
    assert db_session.query(Download).count() == 0


def test_cardigann_magnet_succeeds(
    db_session, title_session, cardigann_indexer, client_config, secret_box, user,
):
    """Cardigann release with a magnet URL grabs successfully."""
    release = make_release(
        db_session, title_session, cardigann_indexer, secret_box,
        download_url_encrypted=None,
        magnet_url="magnet:?xt=urn:btih:cardigann-magnet",
    )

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
    )

    assert isinstance(download, Download)
    assert fetcher_calls == [], "fetcher must not be called for magnet releases"
    assert len(client_holder) == 1
    assert len(client_holder[0].added) == 1
    assert client_holder[0].added[0].magnet == "magnet:?xt=urn:btih:cardigann-magnet"


def test_torznab_download_url_goes_through_fetcher(
    db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """Torznab release with a download URL still goes through the fetcher (one call)."""
    clean_url = "https://indexer.example.com/download?pass=***&auth=xyz"
    release = make_release(
        db_session, title_session, torznab_indexer, secret_box,
        download_url_encrypted=secret_box.encrypt(clean_url),
        magnet_url=None,
    )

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
    )

    assert isinstance(download, Download)
    assert len(fetcher_calls) == 1
    assert API_KEY in fetcher_calls[0]


# ---------------------------------------------------------------------------
# Task 123d fix round 1: ReleaseUnavailable falls through to the next candidate
# ---------------------------------------------------------------------------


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


def test_auto_search_cardigann_conflict_falls_through_to_next_candidate(
    db_session, cardigann_indexer, torznab_indexer, client_config, secret_box,
):
    """A cardigann release that can't fetch falls through to the lower candidate."""
    title = _approved_movie(db_session, 9998, "Auto Cardigann Movie")

    # Higher-scored cardigann candidate with only a download URL.
    make_release(
        db_session, title, cardigann_indexer, secret_box,
        guid="http://example.com/cardigann-guid",
        name="Auto.Cardigann.Movie.2024.2160p.WEB-DL.x264",
        score=200,
        download_url_encrypted=secret_box.encrypt("https://t.test/download?pass=***"),
        magnet_url=None,
    )
    # Lower-scored torznab candidate with a magnet.
    magnet_release = make_release(
        db_session, title, torznab_indexer, secret_box,
        guid="http://example.com/torznab-guid",
        name="Auto.Cardigann.Movie.2024.1080p.WEB-DL.x264",
        score=100,
        download_url_encrypted=None,
        magnet_url="magnet:?xt=urn:btih:lower-candidate",
    )

    client_holder = []

    def torznab_factory(base_url, api_key):
        raise AssertionError("search must not run with recheck=True")

    outcome = auto_search_title(
        db_session,
        title.id,
        secret_box=secret_box,
        torznab_factory=torznab_factory,
        client_factory=fake_client_factory(client_holder),
        recheck=True,
    )

    assert outcome == "grabbed"
    download = db_session.query(Download).one()
    assert download.release_guid == magnet_release.guid
    assert download.title_id == title.id
    added = [req for c in client_holder for req in c.added]
    assert len(added) == 1
    assert added[0].magnet == "magnet:?xt=urn:btih:lower-candidate"


def test_auto_search_title_with_active_download_returns_skipped(
    db_session, torznab_indexer, client_config, secret_box,
):
    """A title-level active download still short-circuits to 'skipped'."""
    title = _approved_movie(db_session, 9997, "Active Download Movie")

    db_session.add(Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag="at-1",
        release_name="old",
        release_guid="g-old",
        indexer_id=torznab_indexer.id,
        indexer_name=torznab_indexer.name,
        size_bytes=1,
        state=DownloadState.QUEUED,
    ))
    db_session.commit()

    outcome = auto_search_title(
        db_session,
        title.id,
        secret_box=secret_box,
        torznab_factory=lambda base_url, api_key: None,
        client_factory=fake_client_factory([]),
        recheck=True,
    )

    assert outcome == "skipped"


def test_title_active_download_conflict_is_not_release_unavailable(
    db_session, torznab_indexer, client_config, secret_box, user,
):
    """The title-level active-download conflict stays a plain GrabConflict."""
    title = _approved_movie(db_session, 9996, "Conflicted Movie")

    db_session.add(Download(
        title_id=title.id,
        client_kind="qbittorrent",
        client_tag="at-1",
        release_name="old",
        release_guid="g-old",
        indexer_id=torznab_indexer.id,
        indexer_name=torznab_indexer.name,
        size_bytes=1,
        state=DownloadState.QUEUED,
    ))
    db_session.commit()

    release = make_release(
        db_session, title, torznab_indexer, secret_box,
        magnet_url="magnet:?xt=urn:btih:new",
    )

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory([]),
            fetcher=lambda url: FetchedRelease(magnet="magnet:?fake"),
        )

    assert str(exc_info.value) == "Title already has an active download"
    assert not isinstance(exc_info.value, ReleaseUnavailable)
