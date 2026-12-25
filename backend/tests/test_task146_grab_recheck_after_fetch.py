"""Task 146: grab_release re-checks title conflicts after the slow fetch (#106).

A fetch through FlareSolverr takes ~15 s. Another grab may commit in that
window, so grab_release re-runs the title conflict checks after the fetch
and before touching the download client.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import DownloadState
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.grab import GrabConflict, grab_release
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
def engine(tmp_path):
    """Migrated SQLite DB file, exposed so tests can open rival sessions."""
    eng = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    run_migrations(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db_session(engine):
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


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


def make_torznab_release(db_session, title, indexer, secret_box):
    """A torznab release with only a download URL, so it goes through the fetcher."""
    return make_release(
        db_session, title, indexer, secret_box,
        download_url_encrypted=secret_box.encrypt("https://indexer.example.com/download?pass=***"),
        magnet_url=None,
    )


def download_count(engine):
    fresh = sessionmaker(bind=engine)()
    try:
        return fresh.query(Download).count()
    finally:
        fresh.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_rival_download_during_fetch_blocks_grab(
    engine, db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """A Download committed by a rival grab during the fetch blocks ours."""
    release = make_torznab_release(db_session, title_session, torznab_indexer, secret_box)

    def rival_fetcher(url):
        other = sessionmaker(bind=engine)()
        other.add(Download(
            title_id=title_session.id,
            client_kind="qbittorrent",
            client_tag="at-rival",
            release_name="Rival.Release",
            indexer_id=torznab_indexer.id,
            indexer_name="TorznabIndexer",
            size_bytes=1,
            state=DownloadState.QUEUED,
        ))
        other.commit()
        other.close()
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    holder = []
    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(holder),
            fetcher=rival_fetcher,
        )

    assert str(exc_info.value) == "Title already has an active download"
    assert all(c.added == [] for c in holder), "no client add may happen once the re-check fails"
    assert download_count(engine) == 1, "only the rival's Download row exists"


def test_rival_status_available_during_fetch_blocks_grab(
    engine, db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """A rival flipping the title to AVAILABLE during the fetch blocks our grab."""
    release = make_torznab_release(db_session, title_session, torznab_indexer, secret_box)

    def rival_fetcher(url):
        other = sessionmaker(bind=engine)()
        t = other.get(Title, title_session.id)
        t.status = TitleStatus.AVAILABLE
        other.commit()
        other.close()
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    holder = []
    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(holder),
            fetcher=rival_fetcher,
        )

    assert str(exc_info.value) == "Title is available; cannot grab at this time"
    assert all(c.added == [] for c in holder), "no client add may happen once the re-check fails"
    assert download_count(engine) == 0


def test_no_rival_grab_succeeds_and_fetches_once(
    engine, db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """Without a rival, the fetcher is called exactly once and the grab succeeds."""
    release = make_torznab_release(db_session, title_session, torznab_indexer, secret_box)

    fetcher_calls = []

    def plain_fetcher(url):
        fetcher_calls.append(url)
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    holder = []
    download = grab_release(
        db_session, release, user=user,
        secret_box=secret_box,
        client_factory=fake_client_factory(holder),
        fetcher=plain_fetcher,
    )

    assert isinstance(download, Download)
    assert len(fetcher_calls) == 1, "fetcher must be called exactly once"
    assert len(holder) == 1
    assert len(holder[0].added) == 1
    assert holder[0].added[0].magnet == "magnet:?xt=urn:btih:mine"
    assert db_session.query(Download).count() == 1
    assert title_session.status == TitleStatus.DOWNLOADING


def test_existing_active_download_still_blocks_before_fetch(
    engine, db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """An active Download committed before the call blocks before the fetcher runs."""
    db_session.add(Download(
        title_id=title_session.id,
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

    release = make_torznab_release(db_session, title_session, torznab_indexer, secret_box)

    fetcher_calls = []

    def recording_fetcher(url):
        fetcher_calls.append(url)
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    holder = []
    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, release, user=user,
            secret_box=secret_box,
            client_factory=fake_client_factory(holder),
            fetcher=recording_fetcher,
        )

    assert str(exc_info.value) == "Title already has an active download"
    assert fetcher_calls == [], "the early check must run before the fetch"
    assert holder == []
    assert download_count(engine) == 1


def test_completed_rival_does_not_block(
    engine, db_session, title_session, torznab_indexer, client_config, secret_box, user,
):
    """Only active states block; a COMPLETED rival Download does not."""
    release = make_torznab_release(db_session, title_session, torznab_indexer, secret_box)

    def rival_fetcher(url):
        other = sessionmaker(bind=engine)()
        other.add(Download(
            title_id=title_session.id,
            client_kind="qbittorrent",
            client_tag="at-rival",
            release_name="Rival.Release",
            indexer_id=torznab_indexer.id,
            indexer_name="TorznabIndexer",
            size_bytes=1,
            state=DownloadState.COMPLETED,
        ))
        other.commit()
        other.close()
        return FetchedRelease(magnet="magnet:?xt=urn:btih:mine")

    holder = []
    download = grab_release(
        db_session, release, user=user,
        secret_box=secret_box,
        client_factory=fake_client_factory(holder),
        fetcher=rival_fetcher,
    )

    assert isinstance(download, Download)
    assert len(holder) == 1
    assert len(holder[0].added) == 1
    assert holder[0].added[0].magnet == "magnet:?xt=urn:btih:mine"
    assert db_session.query(Download).count() == 2
    assert title_session.status == TitleStatus.DOWNLOADING