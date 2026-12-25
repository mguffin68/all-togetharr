"""Tests for download actions: client.action(), EmbeddedEngineClient.action(), and
the POST /api/v1/downloads/{id}/actions route.

Covers:
- qBittorrentClient.action via MockTransport (all 9 actions, 404-only fallback,
  409 queueing disabled, 403 re-login retry, 5xx mapping, unknown action)
- EmbeddedEngineClient.action via MockTransport (path, body, auth, 404, 422, 500)
- Route: 204 with the client call recorded, 404, 409 (state, no client, wrong
  kind, unresolvable hash), hash backfill by tag, 422, 403, 502 with error_kind,
  token never leaked
"""

import json
from typing import Any

import httpx
import pytest

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import Release
from all_togetharr.downloads import service as download_service
from all_togetharr.downloads.client import (
    DOWNLOAD_ACTIONS,
    AddRequest,
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadStatus,
)
from all_togetharr.downloads.embedded import EmbeddedEngineClient
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.downloads.routes import (
    ActionBody,
    get_download_client_factory,
    get_embedded_factory,
    get_qbittorrent_factory,
)
from all_togetharr.indexers.models import Indexer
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
    _login_as(client, Role.ADMIN, name="AdminE2")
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

    def torrent_paths(self) -> list[str]:
        return [path for path in self.paths() if "/torrents/" in path]

    def bodies(self) -> list[str]:
        return [request.content.decode("utf-8") for request in self.requests]

    def last_json(self) -> Any:
        return json.loads(self.requests[-1].content.decode("utf-8"))


class _RecordingClient:
    """A DownloadClient stand-in that records the calls the route makes."""

    def __init__(
        self,
        *,
        by_tag: DownloadStatus | None = None,
        error: DownloadClientError | None = None,
        by_tag_error: DownloadClientError | None = None,
    ) -> None:
        self.actions: list[tuple[str, str]] = []
        self.tag_lookups: list[str] = []
        self.added: list[AddRequest] = []
        self.closed = False
        self._by_tag = by_tag
        self._error = error
        self._by_tag_error = by_tag_error

    def __enter__(self) -> "_RecordingClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self.closed = True

    def add(self, request: AddRequest) -> None:
        self.added.append(request)

    def get_by_tag(self, tag: str) -> DownloadStatus | None:
        self.tag_lookups.append(tag)
        if self._by_tag_error is not None:
            raise self._by_tag_error
        return self._by_tag

    def remove(self, hash: str, *, delete_files: bool = False) -> None:
        raise NotImplementedError

    def action(self, hash: str, action: str) -> None:
        if self._error is not None:
            raise self._error
        self.actions.append((hash, action))

    def version(self) -> str:
        return "1.0"

    def ensure_category(self, name: str) -> None:
        return None


def _status(hash: str) -> DownloadStatus:
    return DownloadStatus(
        hash=hash,
        name="test.release",
        state="downloading",
        raw_state="downloading",
        progress=0.5,
        size_bytes=1024,
        downloaded_bytes=512,
        eta_seconds=60,
        save_path="/downloads",
        content_path="/downloads/test.release",
        category="all-togetharr",
    )


def _make_download(
    db,
    *,
    download_id: int = 1,
    state: str = "downloading",
    client_hash: str | None = "abcd1234",
    client_kind: str = QB,
    client_tag: str | None = None,
    imported_at=None,
):
    """Create a minimal Download row (and its Title) in the DB."""
    title = db.get(Title, download_id)
    if title is None:
        title = Title(
            id=download_id,
            name=f"Test Movie {download_id}",
            year=2024,
            type="movie",
            status="downloading",
            tmdb_id=10000 + download_id,
        )
        db.add(title)
        db.flush()
    download = Download(
        id=download_id,
        title_id=download_id,
        client_kind=client_kind,
        client_tag=client_tag or f"at-test-{download_id}",
        client_hash=client_hash,
        release_name=f"test.release.{download_id}",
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
        imported_at=imported_at,
    )
    db.add(download)
    db.commit()
    db.refresh(download)
    return download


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


def _login_ok(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/auth/login"):
        return httpx.Response(200, text="Ok.")
    return httpx.Response(200, text="Ok.")


# ===========================================================================
# 1. qBittorrentClient.action — via MockTransport
# ===========================================================================

class TestQBittorrentActions:
    """Each action posts to the right endpoint with hashes=."""

    def _make_client(self, transport) -> QBittorrentClient:
        return QBittorrentClient(
            "http://qb.example.com", "admin", "pass", transport=transport,
        )

    def _run(self, action: str) -> _RecordingTransport:
        transport = _RecordingTransport(_login_ok)
        client = self._make_client(transport)
        try:
            client.action("abcd1234", action)
        finally:
            client.close()
        return transport

    @pytest.mark.parametrize(
        ("action", "expected_path"),
        [
            ("pause", "/api/v2/torrents/stop"),
            ("resume", "/api/v2/torrents/start"),
            ("force_start", "/api/v2/torrents/setForceStart"),
            ("recheck", "/api/v2/torrents/recheck"),
            ("reannounce", "/api/v2/torrents/reannounce"),
            ("queue_top", "/api/v2/torrents/topPrio"),
            ("queue_up", "/api/v2/torrents/increasePrio"),
            ("queue_down", "/api/v2/torrents/decreasePrio"),
            ("queue_bottom", "/api/v2/torrents/bottomPrio"),
        ],
    )
    def test_action_posts_to_endpoint_with_hashes(self, action, expected_path):
        transport = self._run(action)
        assert transport.torrent_paths() == [expected_path]
        assert "hashes=abcd1234" in transport.bodies()[-1]

    def test_force_start_sends_value_true(self):
        transport = self._run("force_start")
        assert "value=true" in transport.bodies()[-1]

    def test_unknown_action_raises_value_error_before_http(self):
        transport = _RecordingTransport()
        client = self._make_client(transport)
        with pytest.raises(ValueError, match="Unknown action"):
            client.action("abcd1234", "bogus_action")
        assert transport.requests == []
        client.close()

    def test_pause_404_falls_back_to_torrents_pause(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/torrents/stop":
                return httpx.Response(404)
            return httpx.Response(200, text="Ok.")

        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        try:
            client.action("abcd1234", "pause")
        finally:
            client.close()
        assert transport.torrent_paths() == [
            "/api/v2/torrents/stop",
            "/api/v2/torrents/pause",
        ]
        assert transport.bodies()[-1] == "hashes=abcd1234"

    def test_resume_404_falls_back_to_torrents_resume(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/torrents/start":
                return httpx.Response(404)
            return httpx.Response(200, text="Ok.")

        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        try:
            client.action("abcd1234", "resume")
        finally:
            client.close()
        assert transport.torrent_paths() == [
            "/api/v2/torrents/start",
            "/api/v2/torrents/resume",
        ]

    @pytest.mark.parametrize(
        ("status_code", "expected_kind"),
        [
            (400, DownloadClientErrorKind.BAD_RESPONSE),
            (403, DownloadClientErrorKind.UNAUTHORIZED),
        ],
    )
    def test_pause_non_404_status_does_not_fall_back(
        self, status_code, expected_kind
    ):
        """Only a 404 from torrents/stop means qBittorrent 4.x."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/torrents/stop":
                return httpx.Response(status_code, text="nope")
            return httpx.Response(200, text="Ok.")

        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        try:
            with pytest.raises(DownloadClientError) as exc_info:
                client.action("abcd1234", "pause")
            assert exc_info.value.kind == expected_kind
        finally:
            client.close()
        assert "/api/v2/torrents/pause" not in transport.paths()

    def test_queue_top_403_relogins_and_retries(self):
        attempts = {"count": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/torrents/topPrio":
                attempts["count"] += 1
                if attempts["count"] == 1:
                    return httpx.Response(403, text="Forbidden")
            return httpx.Response(200, text="Ok.")

        transport = _RecordingTransport(handler)
        client = self._make_client(transport)
        try:
            client.action("abcd1234", "queue_top")
        finally:
            client.close()

        assert transport.paths() == [
            "/api/v2/auth/login",
            "/api/v2/torrents/topPrio",
            "/api/v2/auth/login",
            "/api/v2/torrents/topPrio",
        ]

    def test_queue_409_raises_rejected(self):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/torrents/topPrio":
                return httpx.Response(409, text="Queueing is disabled")
            return httpx.Response(200, text="Ok.")

        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", "queue_top")
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    @pytest.mark.parametrize(
        "action", ["queue_top", "queue_up", "queue_down", "queue_bottom"]
    )
    def test_queue_400_maps_to_rejected(self, action):
        """A refused queue move is a rejection, not a broken response."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/auth/login":
                return httpx.Response(200, text="Ok.")
            return httpx.Response(400, text="Invalid request")

        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", action)
        client.close()

        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED

    @pytest.mark.parametrize(
        "action", ["queue_top", "queue_up", "queue_down", "queue_bottom"]
    )
    def test_queue_5xx_maps_like_remove(self, action):
        """A failing queue move must map exactly as remove() does."""

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/v2/auth/login":
                return httpx.Response(200, text="Ok.")
            return httpx.Response(500, text="boom")

        remove_client = self._make_client(httpx.MockTransport(handler))
        with pytest.raises(DownloadClientError) as remove_exc:
            remove_client.remove("abcd1234")
        remove_client.close()

        client = self._make_client(httpx.MockTransport(handler))
        with pytest.raises(DownloadClientError) as queue_exc:
            client.action("abcd1234", action)
        client.close()

        assert queue_exc.value.kind == remove_exc.value.kind
        assert queue_exc.value.kind == DownloadClientErrorKind.UNREACHABLE
        assert str(queue_exc.value) == str(remove_exc.value)


# ===========================================================================
# 2. EmbeddedEngineClient.action via MockTransport
# ===========================================================================

ENGINE_TOKEN = "super-secret-engine-token"


class TestEmbeddedActions:
    """Engine client action route: path, body, auth header, error mapping."""

    def _make_client(self, transport) -> EmbeddedEngineClient:
        return EmbeddedEngineClient(
            "http://engine:8080", "user", ENGINE_TOKEN, transport=transport,
        )

    def test_action_posts_correct_path_and_body(self):
        transport = _RecordingTransport(lambda request: httpx.Response(204))
        client = self._make_client(transport)
        client.action("abcd1234", "pause")
        assert transport.requests[-1].method == "POST"
        assert transport.paths() == ["/engine/v1/torrents/abcd1234/actions"]
        assert transport.last_json() == {"action": "pause"}
        client.close()

    def test_action_sends_auth_header(self):
        transport = _RecordingTransport(lambda request: httpx.Response(204))
        client = self._make_client(transport)
        client.action("abcd1234", "resume")
        assert transport.requests[-1].headers["authorization"] == (
            f"Bearer {ENGINE_TOKEN}"
        )
        client.close()

    def test_204_ok(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(204))
        )
        client.action("abcd1234", "recheck")
        client.close()

    @pytest.mark.parametrize("status_code", [404, 422])
    def test_404_and_422_are_rejected(self, status_code):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(status_code))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", "reannounce")
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED
        client.close()

    def test_500_bad_response(self):
        client = self._make_client(
            _RecordingTransport(lambda request: httpx.Response(500))
        )
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", "queue_top")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE
        client.close()

    def test_connection_error_unreachable(self):
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", "pause")
        assert exc_info.value.kind == DownloadClientErrorKind.UNREACHABLE
        client.close()

    def test_error_text_never_contains_the_token(self):
        """Even a transport error echoing the request must not leak the token."""

        def handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            raise httpx.ConnectError(f"failed sending {auth}")

        client = self._make_client(_RecordingTransport(handler))
        with pytest.raises(DownloadClientError) as exc_info:
            client.action("abcd1234", "pause")
        message = f"{exc_info.value} {exc_info.value.detail}"
        assert ENGINE_TOKEN not in message
        client.close()

    def test_unknown_action_raises_value_error(self):
        transport = _RecordingTransport()
        client = self._make_client(transport)
        with pytest.raises(ValueError, match="Unknown action"):
            client.action("abcd1234", "bogus")
        assert transport.requests == []
        client.close()


# ===========================================================================
# 3. Route tests
# ===========================================================================

class TestRouteActions:
    """POST /api/v1/downloads/{id}/actions."""

    def _use_client(self, test_client, factory, fake) -> None:
        test_client.app.dependency_overrides[factory] = lambda: (
            lambda u, k, p: fake
        )

    def _post(self, test_client, download_id: int = 1, action: str = "pause"):
        return test_client.post(
            f"/api/v1/downloads/{download_id}/actions",
            json={"action": action},
        )

    # -- success paths ----------------------------------------------------

    def test_204_calls_action_with_hash_and_action(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 204
        assert fake.actions == [("abcd1234", "pause")]
        assert fake.closed is True

    def test_204_for_queued_download_moves_in_queue(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="queued", client_hash="queuedhash")
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="queue_top")

        assert response.status_code == 204
        assert fake.actions == [("queuedhash", "queue_top")]

    def test_204_for_paused_download_resumes(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="paused", client_hash="pausedhash")
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="resume")

        assert response.status_code == 204
        assert fake.actions == [("pausedhash", "resume")]

    def test_204_embedded_kind_uses_the_engine_client(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=ENGINE, client_hash="abcd1234")
        transport = _RecordingTransport(lambda request: httpx.Response(204))
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(u, k, p, transport=transport)
        )

        response = self._post(admin, action="pause")

        assert response.status_code == 204
        assert transport.paths() == ["/engine/v1/torrents/abcd1234/actions"]
        assert transport.last_json() == {"action": "pause"}
        assert transport.requests[-1].headers["authorization"] == "Bearer engine-token"

    # -- 404 / 409 / 422 / 403 ----------------------------------------------

    def test_404_for_missing_download(self, admin, session):
        response = self._post(admin, download_id=999)
        assert response.status_code == 404

    def test_409_for_disallowed_action_on_seeding_candidate(self, admin, session):
        """A seeding candidate admits only pause/resume/reannounce; anything
        else (queue order, recheck, force start) is a conflict."""
        from datetime import UTC, datetime

        _save_client_config(admin, QB)
        _make_download(
            session,
            state="completed",
            client_hash="oldhash",
            imported_at=datetime.now(UTC),
        )
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        for action in ("queue_top", "queue_up", "queue_down", "queue_bottom",
                       "recheck", "force_start"):
            response = self._post(admin, action=action)
            assert response.status_code == 409, action
            assert response.json()["detail"] == (
                "This download is seeding and only supports pause, "
                "resume and reannounce"
            ), action
            assert fake.actions == [], action

    # -- seeding candidates (state completed, imported, not done) ------------

    def _make_seeding_candidate(self, test_client, session, *, paused=False,
                                seeding_done=None):
        from datetime import UTC, datetime

        _save_client_config(test_client, QB)
        download = _make_download(
            session,
            state="completed",
            client_hash="seedhash",
            imported_at=datetime.now(UTC),
        )
        if seeding_done is not None:
            download.seeding_done_at = seeding_done
            session.commit()
        if paused:
            download.paused = True
            session.commit()
        return download

    def test_204_pause_on_seeding_candidate(self, admin, session):
        self._make_seeding_candidate(admin, session)
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 204
        assert fake.actions == [("seedhash", "pause")]
        session.expire_all()
        download = session.get(Download, 1)
        assert download.paused is True
        # A manual pause must not stamp seeding_done_at: the row stays a
        # seeding candidate.
        assert download.seeding_done_at is None
        assert download.state == "completed"
        assert download.imported_at is not None

    def test_204_resume_on_seeding_candidate(self, admin, session):
        self._make_seeding_candidate(admin, session, paused=True)
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="resume")

        assert response.status_code == 204
        assert fake.actions == [("seedhash", "resume")]
        session.expire_all()
        download = session.get(Download, 1)
        assert download.paused is False
        # Resume must never clear (or set) seeding_done_at: there is no
        # un-done concept.
        assert download.seeding_done_at is None

    def test_204_reannounce_on_seeding_candidate(self, admin, session):
        self._make_seeding_candidate(admin, session)
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="reannounce")

        assert response.status_code == 204
        assert fake.actions == [("seedhash", "reannounce")]
        session.expire_all()
        download = session.get(Download, 1)
        # Reannounce is not a pause/resume, so it leaves the paused flag and
        # the done stamp untouched.
        assert download.paused is False
        assert download.seeding_done_at is None

    def test_409_for_completed_not_imported(self, admin, session):
        """A completed row with no imported_at is not a seeding candidate."""
        _save_client_config(admin, QB)
        _make_download(session, state="completed", client_hash="seedhash")
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 409
        assert "no longer in the download client" in response.json()["detail"]
        assert fake.actions == []

    def test_409_for_already_done_seeding(self, admin, session):
        """A row whose seeding is done is no longer a candidate."""
        from datetime import UTC, datetime

        self._make_seeding_candidate(admin, session, seeding_done=datetime.now(UTC))
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="resume")

        assert response.status_code == 409
        assert "no longer in the download client" in response.json()["detail"]
        assert fake.actions == []

    def test_409_for_error_state_download(self, admin, session):
        """Errored downloads are terminal for the monitor, so no actions."""
        _save_client_config(admin, QB)
        _make_download(session, state="error", client_hash="errorhash")
        fake = _RecordingClient()
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="recheck")

        assert response.status_code == 409
        assert fake.actions == []

    def test_422_for_unknown_action(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        response = self._post(admin, action="bogus_action")
        assert response.status_code == 422

    def test_403_for_requester(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        _login_as(admin, Role.REQUESTER, name="ReqE2")
        response = self._post(admin, action="pause")
        assert response.status_code == 403

    def test_409_when_no_client_is_configured(self, admin, session):
        _make_download(session, state="downloading")
        response = self._post(admin, action="pause")
        assert response.status_code == 409
        assert response.json()["detail"] == "No download client is configured"

    def test_409_when_client_is_disabled(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        config = session.query(DownloadClientModel).first()
        config.enabled = False
        session.commit()

        response = self._post(admin, action="pause")

        assert response.status_code == 409
        assert response.json()["detail"] == "No download client is configured"

    def test_409_when_download_belongs_to_other_client_kind(
        self, admin, session
    ):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=QB, client_hash="abcd1234")
        fake = _RecordingClient()
        self._use_client(admin, get_embedded_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 409
        assert response.json()["detail"] == (
            "This download belongs to a different download client"
        )
        assert fake.actions == []
        assert fake.closed is False

    # -- hash backfill (live bug) ------------------------------------------

    def test_empty_hash_resolved_by_tag_and_stored(self, admin, session):
        _save_client_config(admin, QB)
        download = _make_download(
            session, state="downloading", client_hash="", client_tag="at-grab-1"
        )
        fake = _RecordingClient(by_tag=_status("resolvedhash"))
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 204
        assert fake.tag_lookups == ["at-grab-1"]
        assert fake.actions == [("resolvedhash", "pause")]
        session.refresh(download)
        assert download.client_hash == "resolvedhash"

    def test_empty_hash_not_in_client_stays_409(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="stalled", client_hash="")
        fake = _RecordingClient(by_tag=None)
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="resume")

        assert response.status_code == 409
        assert "no longer in the download client" in response.json()["detail"]
        assert fake.actions == []

    def test_empty_hash_lookup_failure_is_502(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading", client_hash="")
        fake = _RecordingClient(
            by_tag_error=DownloadClientError(
                DownloadClientErrorKind.BAD_RESPONSE, "bad info reply"
            )
        )
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 502
        assert response.json()["error_kind"] == "bad_response"
        assert response.json()["detail"] == "bad info reply"

    # -- 502 paths ---------------------------------------------------------

    def test_502_when_action_raises(self, admin, session):
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        fake = _RecordingClient(
            error=DownloadClientError(
                DownloadClientErrorKind.REJECTED, "queueing is off"
            )
        )
        self._use_client(admin, get_qbittorrent_factory, fake)

        response = self._post(admin, action="pause")

        assert response.status_code == 502
        assert response.json() == {
            "detail": "queueing is off",
            "error_kind": "rejected",
        }

    def test_502_when_engine_says_torrent_is_gone(self, admin, session):
        _save_client_config(admin, ENGINE)
        _make_download(session, client_kind=ENGINE, client_hash="abcd1234")
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(
                u, k, p,
                transport=_RecordingTransport(lambda request: httpx.Response(404)),
            )
        )

        response = self._post(admin, action="pause")

        assert response.status_code == 502
        assert response.json()["error_kind"] == "rejected"

    def test_502_build_failure_reports_error_kind(self, admin, session):
        """A secret that will not decrypt is UNAUTHORIZED, not 'could not connect'."""
        _save_client_config(admin, QB)
        _make_download(session, state="downloading")
        config = session.query(DownloadClientModel).first()
        config.password_encrypted = "not-a-fernet-token"
        session.commit()

        response = self._post(admin, action="pause")

        assert response.status_code == 502
        body = response.json()
        assert body["error_kind"] == "unauthorized"
        assert "Could not connect" not in body["detail"]
        assert body["detail"] == "Download client authentication failed"

    def test_engine_token_never_appears_in_the_502_body(self, admin, session):
        token = _save_client_config(admin, ENGINE, password=ENGINE_TOKEN)
        _make_download(session, client_kind=ENGINE, client_hash="abcd1234")

        def handler(request: httpx.Request) -> httpx.Response:
            auth = request.headers.get("authorization", "")
            raise httpx.ConnectError(f"failed sending {auth}")

        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(
                u, k, p, transport=_RecordingTransport(handler)
            )
        )

        response = self._post(admin, action="pause")

        assert response.status_code == 502
        assert response.json()["error_kind"] == "unreachable"
        assert token not in response.text

    # -- body model --------------------------------------------------------

    def test_route_body_model_accepts_exactly_the_download_actions(self):
        for action in DOWNLOAD_ACTIONS:
            assert ActionBody.model_validate({"action": action}).action == action
        assert len(ActionBody.model_fields["action"].annotation.__args__) == len(
            DOWNLOAD_ACTIONS
        )
        with pytest.raises(ValueError):
            ActionBody.model_validate({"action": "bogus_action"})


# ===========================================================================
# 4. A grab stores the configured client's kind
# ===========================================================================

GRABBED_HASH = "0123456789abcdef0123456789abcdef01234567"


def _engine_transport() -> _RecordingTransport:
    """A fake engine that accepts a category, an add, tag lookups and actions."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "PUT" and path.startswith("/engine/v1/categories/"):
            return httpx.Response(204)
        if request.method == "POST" and path == "/engine/v1/torrents":
            return httpx.Response(201, json={})
        if request.method == "GET" and path == "/engine/v1/torrents":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "hash": GRABBED_HASH,
                            "name": "grabbed.release",
                            "state": "downloading",
                            "raw_state": "downloading",
                            "progress": 0.1,
                        }
                    ]
                },
            )
        if request.method == "POST" and path.endswith("/actions"):
            return httpx.Response(204)
        return httpx.Response(404)

    return _RecordingTransport(handler)


def _seed_indexer(db, name="TestIndexer"):
    indexer = Indexer(
        name=name,
        base_url="https://indexer.example.com",
        api_key_encrypted="unused-in-this-test",
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db.add(indexer)
    db.commit()
    db.refresh(indexer)
    return indexer


def _seed_grab_release(db, *, indexer_id, name):
    """A SEARCHING movie and an accepted magnet release, ready to grab."""
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=7777,
        name="Grab Movie",
        year=2024,
        status=TitleStatus.SEARCHING,
    )
    db.add(title)
    db.commit()
    db.refresh(title)
    release = Release(
        title_id=title.id,
        indexer_id=indexer_id,
        indexer_name="TestIndexer",
        guid=f"http://example.com/{name}",
        name=name,
        size_bytes=2_000_000_000,
        seeders=10,
        peers=2,
        magnet_url="magnet:?xt=urn:btih:0123456789abcdef",
        quality="Web-DL-1080p",
        accepted=True,
        rejections=[],
    )
    db.add(release)
    db.commit()
    db.refresh(release)
    return release


class TestGrabRecordsClientKind:
    """grab_release must store the kind it actually handed the release to."""

    def test_embedded_grab_then_action_returns_204(
        self, admin, session, monkeypatch
    ):
        token = _save_client_config(admin, ENGINE, password=ENGINE_TOKEN)
        indexer = _seed_indexer(session)
        release = _seed_grab_release(
            session, indexer_id=indexer.id, name="Embedded.Grab.2024.1080p"
        )
        transport = _engine_transport()
        monkeypatch.setattr(
            download_service,
            "EmbeddedEngineClient",
            lambda u, k, p: EmbeddedEngineClient(u, k, p, transport=transport),
        )
        # The action route resolves its client through this dependency.
        admin.app.dependency_overrides[get_embedded_factory] = lambda: (
            lambda u, k, p: EmbeddedEngineClient(u, k, p, transport=transport)
        )

        grab = admin.post(f"/api/v1/releases/{release.id}/grab")

        assert grab.status_code == 201
        session.rollback()
        download = session.get(Download, grab.json()["id"])
        assert download is not None
        assert download.client_kind == ENGINE
        assert download.client_hash in (None, "")

        action = admin.post(
            f"/api/v1/downloads/{download.id}/actions",
            json={"action": "pause"},
        )

        assert action.status_code == 204
        assert action.content == b""
        action_requests = [
            request
            for request in transport.requests
            if request.url.path.endswith("/actions")
        ]
        assert len(action_requests) == 1
        assert action_requests[0].url.path == (
            f"/engine/v1/torrents/{GRABBED_HASH}/actions"
        )
        assert json.loads(action_requests[0].content) == {"action": "pause"}
        assert action_requests[0].headers["authorization"] == f"Bearer {token}"

        session.expire_all()
        refreshed = session.get(Download, download.id)
        assert refreshed.client_hash == GRABBED_HASH

    def test_qbittorrent_grab_stores_qbittorrent(self, admin, session):
        _save_client_config(admin, QB)
        indexer = _seed_indexer(session, name="QBIndexer")
        release = _seed_grab_release(
            session, indexer_id=indexer.id, name="Qbittorrent.Grab.2024.1080p"
        )
        fake = _RecordingClient()
        admin.app.dependency_overrides[get_download_client_factory] = lambda: (
            lambda u, k, p: fake
        )

        grab = admin.post(f"/api/v1/releases/{release.id}/grab")

        assert grab.status_code == 201
        assert len(fake.added) == 1
        session.rollback()
        download = session.get(Download, grab.json()["id"])
        assert download is not None
        assert download.client_kind == QB
        assert download.client_tag == fake.added[0].tag
