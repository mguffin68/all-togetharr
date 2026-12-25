"""Task 94a: DELETE /api/v1/downloads/{id} — delete a download.

Covers:
- Admin-only access (401 anonymous, 403 manager/requester)
- 404 for unknown id
- Removes from client with delete_files true and false
- Torrent already gone in the client → 204 and row deleted
- Client error (unreachable) → 502, row still there
- Movie DOWNLOADING → APPROVED after removal; AVAILABLE movie untouched
- Series: linked episodes no longer show as downloading
- blocklist=true creates an entry; a later grab of the same guid is rejected
- History "download_removed" event written, and the history filter API
  accepts type=download_removed
- The client built by build_client is closed on success and on error
- A build_client failure returns 502 with error_kind "client_<kind>"
- The real EmbeddedEngineClient (404 on remove) and the real
  QBittorrentClient (torrent already gone) are driven through
  httpx.MockTransport and yield 204 with the row deleted
"""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest

from all_togetharr.catalog.history import HistoryEvent
from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.wanted import _active_download_ep_ids
from all_togetharr.downloads.blocklist import is_blocklisted, list_for_title
from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import (
    Download,
    DownloadEpisode,
)
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.routes import (
    get_embedded_factory,
    get_qbittorrent_factory,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

PASSWORD = "correct horse battery"

QB = "qbittorrent"
ENGINE = "embedded"


def _login_as(test_client, role, name="Admin"):
    with test_client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = test_client.post(
        "/api/v1/auth/login", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    _login_as(client, Role.ADMIN, name="Admin94")
    return client


@pytest.fixture
def session(client):
    with client.app.state.session_factory() as db_session:
        yield db_session
        db_session.rollback()


@pytest.fixture(autouse=True)
def _clear_overrides(client):
    yield
    client.app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Fake client for route tests
# ---------------------------------------------------------------------------


class _FakeClient:
    """A DownloadClient stand-in that records calls and can simulate errors."""

    def __init__(
        self,
        *,
        remove_error: DownloadClientError | None = None,
        remove_already_gone: bool = False,
    ) -> None:
        self.removes: list[tuple[str, bool]] = []
        self.closed = False
        self.exit_count = 0
        self.close_count = 0
        self._remove_error = remove_error
        self._remove_already_gone = remove_already_gone

    def __enter__(self) -> _FakeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.exit_count += 1
        self.close()

    def close(self) -> None:
        self.close_count += 1
        self.closed = True

    def add(self, request) -> None:
        pass

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        return None

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        self.removes.append((hash, delete_files))
        if self._remove_error is not None:
            raise self._remove_error
        if self._remove_already_gone:
            # Simulate "already gone" by returning silently
            return

    def action(self, hash: str, action: str) -> None:
        pass

    def version(self) -> str:
        return "1.0"

    def ensure_category(self, name: str) -> None:
        pass

    def detail(self, hash: str) -> Any:
        raise NotImplementedError

    def set_file_priority(self, hash: str, index: int, priority: int) -> None:
        pass


def _save_client_config(test_client, kind=QB, password=None):
    """Save a download client config through the admin API."""
    if password is None:
        password = "pass" if kind == QB else "engine-token"
    response = test_client.put(
        "/api/v1/download-client",
        json={
            "base_url": f"http://{kind}:8080",
            "kind": kind,
            "username": "admin" if kind == QB else "",
            "password": password,
        },
    )
    assert response.status_code == 200
    return password


def _save_client_config_via_session(db, test_client, kind=QB, password=None):
    """Save a download client config directly through the session,
    using the test client's secret_box to encrypt the password.
    This avoids needing an admin login (useful for auth tests)."""
    if password is None:
        password = "pass" if kind == QB else "engine-token"
    secret_box = test_client.app.state.secret_box
    encrypted = secret_box.encrypt(password)
    config = DownloadClientModel(
        kind=kind,
        base_url=f"http://{kind}:8080",
        username="admin" if kind == QB else "",
        password_encrypted=encrypted,
        enabled=True,
    )
    db.add(config)
    db.flush()
    return password


def _make_movie_download(
    db,
    *,
    download_id: int = 1,
    title_status: str = "downloading",
    state: str = "downloading",
    client_hash: str = "abcd1234",
    client_kind: str = QB,
    title_has_file: bool = False,
    release_guid: str | None = None,
) -> tuple[Download, Title]:
    """Create a movie download row and its title."""
    title = Title(
        id=download_id,
        name=f"Test Movie {download_id}",
        year=2024,
        type=TitleType.MOVIE,
        status=TitleStatus(title_status),
        tmdb_id=10000 + download_id,
    )
    if title_has_file:
        # Simulate a file by setting status to AVAILABLE
        title.status = TitleStatus.AVAILABLE
    db.add(title)
    db.flush()

    if release_guid is None:
        release_guid = f"guid-{download_id}"

    download = Download(
        id=download_id,
        title_id=download_id,
        client_kind=client_kind,
        client_tag=f"at-test-{download_id}",
        client_hash=client_hash,
        release_name=f"test.release.{download_id}",
        release_guid=release_guid,
        indexer_id=1,
        indexer_name="test",
        quality="1080p",
        size_bytes=1024 * 1024 * 500,
        score=0,
        format_score=0,
        accepted=True,
        rejections=[],
        manual_override=False,
        state=state,
        progress=0.5,
    )
    db.add(download)
    db.flush()
    return download, title


def _make_series_download(
    db,
    *,
    download_id: int = 1,
    episode_ids: list[int] | None = None,
    title_status: str = "downloading",
    state: str = "downloading",
    client_hash: str = "abcd1234",
) -> tuple[Download, Title, list[int]]:
    """Create a series download with episode links."""
    if episode_ids is None:
        episode_ids = [1, 2, 3]

    title = Title(
        id=download_id,
        name=f"Test Series {download_id}",
        year=2024,
        type=TitleType.SERIES,
        status=TitleStatus(title_status),
        tmdb_id=20000 + download_id,
    )
    db.add(title)
    db.flush()

    # Create season (required by Episode FK constraint)
    from all_togetharr.catalog.models import Episode, Season
    season = Season(
        title_id=download_id,
        season_number=1,
    )
    db.add(season)
    db.flush()

    # Create episodes
    for ep_id in episode_ids:
        ep = Episode(
            id=ep_id,
            title_id=download_id,
            season_number=1,
            episode_number=ep_id,
            name=f"Episode {ep_id}",
            air_date=date(2024, 1, ep_id),
        )
        db.add(ep)
    db.flush()

    download = Download(
        id=download_id,
        title_id=download_id,
        client_kind=QB,
        client_tag=f"at-test-{download_id}",
        client_hash=client_hash,
        release_name=f"test.series.{download_id}.S01",
        release_guid=f"guid-series-{download_id}",
        indexer_id=1,
        indexer_name="test",
        quality="1080p",
        size_bytes=1024 * 1024 * 500,
        score=0,
        format_score=0,
        accepted=True,
        rejections=[],
        manual_override=False,
        state=state,
        progress=0.5,
    )
    db.add(download)
    db.flush()

    # Link episodes to download
    for ep_id in episode_ids:
        de = DownloadEpisode(download_id=download_id, episode_id=ep_id)
        db.add(de)
    db.flush()

    return download, title, episode_ids


# ===========================================================================
# Auth tests
# ===========================================================================


class TestAuth:
    """Anonymous=401, manager/requester=403, admin=ok."""

    def test_401_anonymous(self, client, session):
        _save_client_config_via_session(session, client)
        _make_movie_download(session)
        session.commit()

        response = client.delete("/api/v1/downloads/1")
        assert response.status_code == 401

    def test_403_manager(self, client, session):
        _save_client_config_via_session(session, client)
        _make_movie_download(session)
        session.commit()

        _login_as(client, Role.MANAGER, name="Manager94")
        response = client.delete("/api/v1/downloads/1")
        assert response.status_code == 403

    def test_403_requester(self, client, session):
        _save_client_config_via_session(session, client)
        _make_movie_download(session)
        session.commit()

        _login_as(client, Role.REQUESTER, name="Requester94")
        response = client.delete("/api/v1/downloads/1")
        assert response.status_code == 403


# ===========================================================================
# 404 tests
# ===========================================================================


class TestNotFound:
    """Unknown download id → 404."""

    def test_404_unknown_id(self, admin):
        response = admin.delete("/api/v1/downloads/999")
        assert response.status_code == 404
        assert response.json()["detail"] == "Download not found"


# ===========================================================================
# Client removal tests
# ===========================================================================


class TestClientRemoval:
    """Removes from the client with delete_files true and false."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_remove_with_delete_files_true(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1?delete_files=1")
        assert response.status_code == 204
        assert fake.removes == [("abcd1234", True)]

    def test_remove_with_delete_files_false(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1?delete_files=0")
        assert response.status_code == 204
        assert fake.removes == [("abcd1234", False)]

    def test_remove_default_delete_files_false(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert fake.removes == [("abcd1234", False)]


# ===========================================================================
# Torrent already gone
# ===========================================================================


class TestTorrentAlreadyGone:
    """Torrent already gone in the client → 204 and row deleted."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_gone_in_client_returns_204(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient(remove_already_gone=True)
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204

    def test_gone_in_client_deletes_row(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient(remove_already_gone=True)
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        assert session.get(Download, 1) is None

    def test_gone_in_client_resets_title(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="downloading"
        )
        session.commit()

        fake = _FakeClient(remove_already_gone=True)
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.APPROVED


# ===========================================================================
# Client error
# ===========================================================================


class TestClientError:
    """Client error (e.g. unreachable) → 502, row still there."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_unreachable_returns_502(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "client_unreachable"

    def test_unreachable_row_still_exists(self, admin, session):
        _save_client_config(admin)
        download, _ = _make_movie_download(session)
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        assert session.get(Download, 1) is not None

    def test_502_no_status_change(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="downloading"
        )
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.DOWNLOADING


# ===========================================================================
# Title status reset
# ===========================================================================


class TestTitleStatusReset:
    """Movie DOWNLOADING → APPROVED; AVAILABLE untouched."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_movie_downloading_becomes_approved(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="downloading"
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.APPROVED

    def test_movie_available_untouched(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="available", title_has_file=True
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.AVAILABLE

    def test_movie_importing_no_file_becomes_approved(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="importing"
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.APPROVED

    def test_movie_importing_with_file_untouched(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, title_status="importing", title_has_file=True
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.AVAILABLE


# ===========================================================================
# Series episodes
# ===========================================================================


class TestSeriesEpisodes:
    """Series: linked episodes no longer show as downloading."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_series_episodes_no_longer_downloading(self, admin, session):
        _save_client_config(admin)
        download, title, ep_ids = _make_series_download(
            session, episode_ids=[1, 2, 3]
        )
        session.commit()

        # Verify episodes are currently "downloading"
        active = _active_download_ep_ids(session, ep_ids)
        assert set(active) == set(ep_ids)

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")

        # Episodes should no longer be in active set
        active = _active_download_ep_ids(session, ep_ids)
        assert len(active) == 0

    def test_download_episodes_cascade_deleted(self, admin, session):
        _save_client_config(admin)
        download, title, ep_ids = _make_series_download(
            session, episode_ids=[1, 2, 3]
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")

        # Download row gone
        assert session.get(Download, 1) is None
        # Episode links cascade-deleted
        eps = session.scalars(
            DownloadEpisode.__table__.select().where(
                DownloadEpisode.download_id == 1
            )
        ).all()
        assert len(eps) == 0


# ===========================================================================
# Blocklist
# ===========================================================================


class TestBlocklist:
    """blocklist=true creates an entry; a later grab of the same guid is rejected."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_blocklist_true_creates_entry(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, release_guid="block-guid-1"
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1?blocklist=1")
        assert response.status_code == 204

        entries = list_for_title(session, title.id)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.reason == "user_removed"
        assert entry.download_id == 1
        assert entry.release_guid == "block-guid-1"

    def test_blocklist_false_no_entry(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, release_guid="noguid"
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1?blocklist=0")
        assert response.status_code == 204

        entries = list_for_title(session, title.id)
        assert len(entries) == 0

    def test_later_grab_rejected_by_blocklist(self, admin, session):
        """After blocklisting, a grab of the same guid is rejected."""
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, release_guid="block-guid-2"
        )
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1?blocklist=1")

        # Now simulate a new release with the same guid being grabbed
        entries = list_for_title(session, title.id)
        assert len(entries) == 1

        # is_blocklisted should return True for the same guid
        assert is_blocklisted(
            entries,
            indexer_id=1,
            guid="block-guid-2",
            name="some other release",
        ) is True

        # And for the same name
        assert is_blocklisted(
            entries,
            indexer_id=1,
            guid=None,
            name="test.release.1",
        ) is True


# ===========================================================================
# History
# ===========================================================================


class TestHistory:
    """History "download_removed" event written."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_download_removed_event_written(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")

        events = session.query(HistoryEvent).filter(
            HistoryEvent.title_id == title.id
        ).all()
        types = [e.type for e in events]
        assert "download_removed" in types

    def test_download_removed_event_payload(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1?delete_files=1&blocklist=1")

        event = session.query(HistoryEvent).filter_by(
            title_id=title.id, type="download_removed"
        ).first()
        assert event is not None
        payload = event.payload
        assert payload["download_id"] == 1
        assert payload["release_name"] == "test.release.1"
        assert payload["delete_files"] is True
        assert payload["blocklisted"] is True
        assert payload["user_id"] is not None


# ===========================================================================
# No client configured
# ===========================================================================


class TestNoClientConfigured:
    """No client configured: DB cleanup still happens."""

    def test_db_cleanup_without_client(self, admin, session):
        """When no client is configured, the download is still deleted."""
        download, title = _make_movie_download(session)
        session.commit()

        # No client config saved — just delete
        admin.delete("/api/v1/downloads/1")

        assert session.get(Download, 1) is None
        title = session.get(Title, title.id)
        assert title.status == TitleStatus.APPROVED


# ===========================================================================
# Embedded engine
# ===========================================================================


class TestEmbeddedEngine:
    """Works with the embedded engine client too."""

    def test_remove_via_embedded_engine(self, admin, session):
        _save_client_config(admin, ENGINE)
        download, _ = _make_movie_download(
            session, client_kind=ENGINE, client_hash="enghash"
        )
        session.commit()

        transport = _RecordingTransport(
            lambda request: httpx.Response(204)
        )
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(
                u, k, p, transport=transport
            )
        )

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert transport.paths() == ["/engine/v1/torrents/enghash"]


# ===========================================================================
# Fake transport for embedded engine tests
# ===========================================================================


class _RecordingTransport(httpx.BaseTransport):
    """Transport that records every request and answers from a handler."""

    def __init__(self, handler: Any = None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self._handler is None:
            return httpx.Response(200, text="Ok.")
        return self._handler(request)

    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


# ===========================================================================
# Client lifecycle (finding 1)
# ===========================================================================


class TestClientClosed:
    """The client built by build_client is closed on success and on error."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_client_closed_on_success(self, admin, session):
        _save_client_config(admin)
        _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert fake.closed is True
        assert fake.exit_count == 1
        assert fake.close_count == 1

    def test_client_closed_on_error(self, admin, session):
        _save_client_config(admin)
        _make_movie_download(session)
        session.commit()

        fake = _FakeClient(
            remove_error=DownloadClientError(DownloadClientErrorKind.UNREACHABLE)
        )
        self._use_fake(admin, fake)

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 502
        assert fake.closed is True
        assert fake.exit_count == 1

    def test_embedded_client_closed_on_success(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_movie_download(session, client_kind=ENGINE, client_hash="enghash")
        session.commit()

        transport = _RecordingTransport(lambda request: httpx.Response(204))
        built: list[EmbeddedEngineClient] = []

        def factory(u, k, p):
            client = EmbeddedEngineClient(u, k, p, transport=transport)
            built.append(client)
            return client

        admin.app.dependency_overrides[get_embedded_factory] = lambda: factory

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert len(built) == 1
        # The httpx session inside the built client must be closed.
        assert built[0]._client.is_closed

    def test_embedded_client_closed_on_error(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_movie_download(session, client_kind=ENGINE, client_hash="enghash")
        session.commit()

        transport = _RecordingTransport(lambda request: httpx.Response(500))
        built: list[EmbeddedEngineClient] = []

        def factory(u, k, p):
            client = EmbeddedEngineClient(u, k, p, transport=transport)
            built.append(client)
            return client

        admin.app.dependency_overrides[get_embedded_factory] = lambda: factory

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 502
        assert len(built) == 1
        assert built[0]._client.is_closed


# ===========================================================================
# Build-failure error kind (finding 2)
# ===========================================================================


class TestBuildFailureErrorKind:
    """A 502 from the build_client path uses "client_<kind>"."""

    def test_build_failure_error_kind_is_prefixed(self, admin, session):
        _save_client_config(admin)
        _make_movie_download(session)
        session.commit()

        def _boom(u, k, p):
            raise DownloadClientError(
                DownloadClientErrorKind.UNAUTHORIZED, detail="Bad password"
            )

        admin.app.dependency_overrides[get_qbittorrent_factory] = lambda: _boom

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "client_unauthorized"
        # Nothing in the DB changed.
        assert session.get(Download, 1) is not None


# ===========================================================================
# History filter API (finding 3)
# ===========================================================================


class TestHistoryFilter:
    """GET /api/v1/history?type=download_removed accepts and returns the event."""

    def _use_fake(self, test_client, fake):
        test_client.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: fake
        )

    def test_history_filter_returns_download_removed(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(session)
        session.commit()

        fake = _FakeClient()
        self._use_fake(admin, fake)

        admin.delete("/api/v1/downloads/1")

        response = admin.get("/api/v1/history?type=download_removed")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] >= 1
        assert {item["type"] for item in body["items"]} == {"download_removed"}
        item = body["items"][0]
        assert item["payload"]["download_id"] == 1
        assert item["payload"]["delete_files"] is False
        assert item["title_name"] == title.name

    def test_enum_member_exists(self):
        from all_togetharr.catalog.history import HistoryEventType

        assert HistoryEventType.DOWNLOAD_REMOVED == "download_removed"


# ===========================================================================
# Real clients with MockTransport (finding 5)
# ===========================================================================


class TestRealClientAlreadyGone:
    """Drive the real clients through httpx.MockTransport: the torrent is
    already gone (embedded 404, qBittorrent 200 for an unknown hash) and the
    route still yields 204 with the row deleted."""

    def test_embedded_engine_404_on_remove_yields_204(self, admin, session):
        _save_client_config(admin, ENGINE)
        download, title = _make_movie_download(
            session, client_kind=ENGINE, client_hash="gonehash"
        )
        session.commit()

        seen: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, request.url.path))
            if (
                request.method == "DELETE"
                and request.url.path == "/engine/v1/torrents/gonehash"
            ):
                # The engine no longer knows this torrent.
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(500, json={"error": "unreachable here"})

        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(
                u, k, p, transport=httpx.MockTransport(handler)
            )
        )

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert ("DELETE", "/engine/v1/torrents/gonehash") in seen
        session.expire_all()
        assert session.get(Download, 1) is None
        assert session.get(Title, title.id).status == TitleStatus.APPROVED

    def test_qbittorrent_already_gone_yields_204(self, admin, session):
        _save_client_config(admin)
        download, title = _make_movie_download(
            session, client_hash="gone1234"
        )
        session.commit()

        seen: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, request.url.path))
            if request.url.path.endswith("/api/v2/auth/login"):
                return httpx.Response(200, text="Ok.")
            if request.url.path.endswith("/api/v2/torrents/delete"):
                # qBittorrent answers 200 even for an unknown hash; the
                # torrent is already gone.
                return httpx.Response(200, text="Ok.")
            return httpx.Response(500, text="Unexpected call")

        admin.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: QBittorrentClient(
                u, k, p, transport=httpx.MockTransport(handler)
            )
        )

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 204
        assert any(path.endswith("/api/v2/torrents/delete") for _m, path in seen)
        session.expire_all()
        assert session.get(Download, 1) is None
        assert session.get(Title, title.id).status == TitleStatus.APPROVED

    def test_qbittorrent_delete_failure_yields_502(self, admin, session):
        """A real non-200 reply from qBittorrent maps to a prefixed 502."""
        _save_client_config(admin)
        download, _ = _make_movie_download(session, client_hash="stillthere")
        session.commit()

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/api/v2/auth/login"):
                return httpx.Response(200, text="Ok.")
            return httpx.Response(403, text="Access denied.")

        admin.app.dependency_overrides[get_qbittorrent_factory] = lambda: (
            lambda u, k, p: QBittorrentClient(
                u, k, p, transport=httpx.MockTransport(handler)
            )
        )

        response = admin.delete("/api/v1/downloads/1")
        assert response.status_code == 502
        assert response.json()["error_kind"] == "client_unauthorized"
        session.expire_all()
        assert session.get(Download, 1) is not None
