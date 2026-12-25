"""Task 28b: grab service fixes — direct grab_release() tests.

Calls grab_release() directly with fake clients and a fake fetcher.
No HTTP. No route layer.
"""

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.grab import GrabConflict, grab_release
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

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
def indexer_encrypted(db_session, secret_box):
    """Indexer with encrypted API key, committed and refreshed."""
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
    """Title in SEARCHING status, committed and refreshed. Returns (title, session)."""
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


@pytest.fixture()
def accepted_release(db_session, title_session, indexer_encrypted):
    """Accepted release, committed and refreshed. Returns (release, session)."""
    r = Release(
        title_id=title_session.id,
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        guid="http://example.com/release",
        name="Movie.Name.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=10,
        peers=2,
        download_url_encrypted=None,
        magnet_url="magnet:?xt=urn:btih:default",
        quality="Web-DL-1080p",
        accepted=True,
        rejections=[],
        flags=["freeleech"],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)
    return r


@pytest.fixture()
def encrypted_release(db_session, title_session, indexer_encrypted, secret_box):
    """Release with encrypted download URL (apikey replaced by ***), committed and refreshed."""
    clean_url = "https://indexer.example.com/download?pass=***&auth=xyz"
    encrypted = secret_box.encrypt(clean_url)
    r = Release(
        title_id=title_session.id,
        indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        guid="http://example.com/guid",
        name="Movie.KeyRestore.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000,
        seeders=10,
        quality="Web-DL-1080p",
        accepted=True,
        download_url_encrypted=encrypted,
        magnet_url=None,
        rejections=[],
        flags=["freeleech"],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)
    return r


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_magnet_path_skips_fetcher(
    db_session, title_session, accepted_release, indexer_encrypted,
    client_config, secret_box, user,
):
    """When release has a magnet URL, the fetcher is not called."""
    fetcher_calls = []

    def fake_fetcher(url):
        fetcher_calls.append(url)
        return FetchedRelease(magnet="magnet:?fake")

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    grab_release(
        db_session, accepted_release, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
        fetcher=fake_fetcher,
    )

    assert fetcher_calls == [], "fetcher must not be called for magnet releases"


def test_download_id_set(download_id_set, user):
    """The history payload has download_id set and user_id correct."""
    session, event, download = download_id_set
    assert event.payload["download_id"] == download.id
    assert event.payload["manual_override"] is False
    assert event.payload["user_id"] == user.id


def test_manual_override_set(manual_override_set):
    """A rejected release grabbed with override=True has manual_override=True, accepted=False."""
    session, event, download = manual_override_set
    assert event.payload["manual_override"] is True
    assert event.payload["accepted"] is False


def test_user_id_set(user_id_set, user):
    """user_id in the payload equals the user's id and Download.grabbed_by_user_id equals it too."""
    session, event, download = user_id_set
    assert event.payload["user_id"] == user.id
    assert download.grabbed_by_user_id == user.id


def test_client_closed_after_add_error(db_session, title_session, accepted_release,
                                        indexer_encrypted, client_config, secret_box, user):
    """When add raises, the client is closed via __exit__."""
    closed = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            closed.append(True)
        def ensure_category(self, name):
            pass
        def add(self, request):
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    with pytest.raises(DownloadClientError):
        grab_release(
            db_session, accepted_release, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: FakeClient(),
        )

    assert closed, "client.__exit__ must be called (client closed after add error)"


def test_decrypt_failure(db_session, title_session, encrypted_release,
                         client_config, secret_box, user):
    """A SecretDecryptError on the download URL raises GrabConflict."""
    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    # Re-encrypt the release URL with the real box so build_client works,
    # but grab_release's BadBox will fail on the URL decryption.
    clean_url = "https://indexer.example.com/download?pass=***&auth=xyz"
    encrypted = secret_box.encrypt(clean_url)
    encrypted_release.download_url_encrypted = encrypted

    class BadBox:
        """Succeeds on the client password, fails on the release URL."""
        def decrypt(self, token):
            if token == encrypted_release.download_url_encrypted:
                raise SecretDecryptError("cannot decrypt")
            # Delegate client password decryption to the real box
            return secret_box.decrypt(token)

    with pytest.raises(GrabConflict) as exc_info:
        grab_release(
            db_session, encrypted_release, user=user,
            secret_box=BadBox(),
            client_factory=lambda u, k, p: FakeClient(),
        )

    assert "can't be read" in str(exc_info.value)


def test_apikey_restored_in_fetcher_not_in_history(db_session, title_session,
                                                    encrypted_release, indexer_encrypted,
                                                    client_config, secret_box, user):
    """The fetcher receives the real key; the history payload does not contain it."""
    received_urls = []

    def fake_fetcher(url):
        received_urls.append(url)
        return FetchedRelease(magnet="magnet:?fake")

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    download = grab_release(
        db_session, encrypted_release, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
        fetcher=fake_fetcher,
    )

    db_session.commit()

    # Fetcher received the URL with the real API key restored
    assert any(API_KEY in url for url in received_urls)

    # History payload does not contain the API key
    event = db_session.query(HistoryEvent).one()
    payload_text = str(event.payload)
    assert API_KEY not in payload_text

    # Download row does not contain the API key
    download_text = str(download.release_name) + str(download.release_guid)
    assert API_KEY not in download_text


def test_no_row_no_status_no_history_on_add_error(
    db_session, title_session, accepted_release, indexer_encrypted,
    client_config, secret_box, user,
):
    """When add raises, there is no download row, no status change, no history."""
    initial_status = db_session.get(Title, title_session.id).status

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            raise DownloadClientError(DownloadClientErrorKind.UNREACHABLE)

    with pytest.raises(DownloadClientError):
        grab_release(
            db_session, accepted_release, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: FakeClient(),
        )

    # No download row created
    assert db_session.query(Download).count() == 0

    # Title status unchanged
    title = db_session.get(Title, title_session.id)
    assert title.status == initial_status

    # No history event
    assert db_session.query(HistoryEvent).count() == 0


def test_ensure_category_rejection_raises(
    db_session, title_session, accepted_release, indexer_encrypted,
    client_config, secret_box, user,
):
    """When ensure_category raises DownloadClientError(REJECTED), grab_release raises it."""
    initial_status = db_session.get(Title, title_session.id).status
    closed = []

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            closed.append(True)
        def ensure_category(self, name):
            raise DownloadClientError(DownloadClientErrorKind.REJECTED)
        def add(self, request):
            pass

    with pytest.raises(DownloadClientError):
        grab_release(
            db_session, accepted_release, user=user,
            secret_box=secret_box,
            client_factory=lambda u, k, p: FakeClient(),
        )

    # Client was closed via __exit__
    assert closed
    # No download row created
    assert db_session.query(Download).count() == 0
    # Title status unchanged
    title = db_session.get(Title, title_session.id)
    assert title.status == initial_status
    # No history event
    assert db_session.query(HistoryEvent).count() == 0


# ---------------------------------------------------------------------------
# Indirect fixtures for history payload assertions
# ---------------------------------------------------------------------------


@pytest.fixture()
def download_id_set(db_session, indexer_encrypted, client_config, secret_box, user):
    """Successful grab — returns (session, event, download)."""
    t = Title(
        type=TitleType.MOVIE, tmdb_id=10001, name="DM Test", year=2024,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)

    r = Release(
        title_id=t.id, indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        guid="http://example.com/dm",
        name="DM.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10,
        quality="Web-DL-1080p", accepted=True,
        magnet_url="magnet:?xt=urn:btih:dm",
        rejections=[], flags=["freeleech"],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    download = grab_release(
        db_session, r, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
    )

    db_session.commit()

    event = db_session.query(HistoryEvent)\
        .order_by(HistoryEvent.id.desc()).first()
    return (db_session, event, download)


@pytest.fixture()
def manual_override_set(db_session, indexer_encrypted, client_config, secret_box, user):
    """Override grab — returns (session, event, download)."""
    t = Title(
        type=TitleType.MOVIE, tmdb_id=10002, name="MO Test", year=2024,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)

    r = Release(
        title_id=t.id, indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        guid="http://example.com/mo",
        name="MO.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10,
        quality="Web-DL-1080p", accepted=False,
        magnet_url="magnet:?xt=urn:btih:mo",
        rejections=[{"code": "quality_not_allowed", "message": "Not allowed"}],
        flags=["freeleech"],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    download = grab_release(
        db_session, r, user=user,
        override=True,
        secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
    )

    db_session.commit()

    event = db_session.query(HistoryEvent)\
        .order_by(HistoryEvent.id.desc()).first()
    return (db_session, event, download)


@pytest.fixture()
def user_id_set(db_session, indexer_encrypted, client_config, secret_box, user):
    """User ID in payload — returns (session, event, download)."""
    t = Title(
        type=TitleType.MOVIE, tmdb_id=10003, name="UI Test", year=2024,
        status=TitleStatus.SEARCHING,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)

    r = Release(
        title_id=t.id, indexer_id=indexer_encrypted.id,
        indexer_name="TestIndexer",
        guid="http://example.com/ui",
        name="UI.2024.1080p.WEB-DL.x264",
        size_bytes=2_000_000_000, seeders=10,
        quality="Web-DL-1080p", accepted=True,
        magnet_url="magnet:?xt=urn:btih:ui",
        rejections=[], flags=["freeleech"],
    )
    db_session.add(r)
    db_session.commit()
    db_session.refresh(r)

    class FakeClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            pass
        def add(self, request):
            pass

    download = grab_release(
        db_session, r, user=user,
        secret_box=secret_box,
        client_factory=lambda u, k, p: FakeClient(),
    )

    db_session.commit()

    event = db_session.query(HistoryEvent)\
        .order_by(HistoryEvent.id.desc()).first()
    return (db_session, event, download)
