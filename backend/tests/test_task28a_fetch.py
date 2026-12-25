"""Task 28a: ensure_category and release fetch."""

import json

import httpx
import pytest

from all_togetharr.downloads.client import (
    DownloadClientError,
    DownloadClientErrorKind,
)
from all_togetharr.downloads.fetch import (
    FetchedRelease,
    ReleaseFetchError,
    ReleaseFetchErrorKind,
    fetch_release,
)
from all_togetharr.downloads.qbittorrent import QBittorrentClient
from all_togetharr.platform.auth.models import Role

# ---------------------------------------------------------------------------
# Helpers – seed data (needed by ensure_category tests)
# ---------------------------------------------------------------------------


def login_as(client, role, name="Admin"):
    from all_togetharr.platform.auth.users import create_user

    PASSWORD = "correct horse battery"
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


@pytest.fixture
def admin(client):
    login_as(client, Role.ADMIN)
    return client


def seed_client_config(client):
    from all_togetharr.downloads.models import DownloadClient as DownloadClientModel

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


# ---------------------------------------------------------------------------
# ensure_category tests
# ---------------------------------------------------------------------------


def test_ensure_category_exists(admin):
    """When the category already exists, ensure_category does nothing."""
    import all_togetharr.downloads.qbittorrent as qb_mod
    original = qb_mod.QBittorrentClient

    called = []

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def version(self):
            return "4.6.0"
        def close(self):
            pass
        def ensure_category(self, name):
            called.append(name)
        def add(self, request):
            pass

    qb_mod.QBittorrentClient = MockClient  # type: ignore

    seed_client_config(admin)

    def handler(request):
        url = str(request.url)
        if url.endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="Ok.")
        if url.endswith("/api/v2/torrents/categories"):
            return httpx.Response(200, content=json.dumps({"movies": {}, "default": {}}).encode())
        return httpx.Response(200, text="Ok.")

    with MockClient("https://qb.example.com", "qbuser", "qbpass") as client:
        client.ensure_category("movies")

    qb_mod.QBittorrentClient = original

    assert called == ["movies"]


def test_ensure_category_created(admin):
    """When the category is missing, ensure_category creates it."""
    import all_togetharr.downloads.routes as routes_mod
    original = routes_mod.QBittorrentClient
    called = []

    class MockClient:
        def __init__(self, *a, **kw):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def ensure_category(self, name):
            called.append(name)
        def add(self, request):
            pass
        def close(self):
            pass

    routes_mod.QBittorrentClient = MockClient  # type: ignore

    seed_client_config(admin)

    def handler(request):
        url = str(request.url)
        if url.endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="Ok.")
        path = request.url.path
        if path == "/api/v2/torrents/categories":
            return httpx.Response(200, content=json.dumps({"default": {}}).encode())
        called.append(request.url.path)
        return httpx.Response(200, text="Ok.")

    with QBittorrentClient("https://qb.example.com", "qbuser", "qbpass",
                           transport=httpx.MockTransport(handler)) as client:
        client.ensure_category("movies")

    routes_mod.QBittorrentClient = original

    assert "/api/v2/torrents/createCategory" in called


def test_ensure_category_409(admin):
    """409 from createCategory raises rejected."""
    def handler(request):
        url = str(request.url)
        if url.endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="Ok.")
        path = request.url.path
        if path == "/api/v2/torrents/categories":
            return httpx.Response(200, content=json.dumps({"default": {}}).encode())
        return httpx.Response(409, text="Conflict")

    with QBittorrentClient("https://qb.example.com", "qbuser", "qbpass",
                           transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DownloadClientError) as exc_info:
            client.ensure_category("movies")
        assert exc_info.value.kind == DownloadClientErrorKind.REJECTED


def test_ensure_category_not_an_object(admin):
    """Non-JSON response from categories endpoint raises bad_response."""
    def handler(request):
        return httpx.Response(200, text="not json")

    with QBittorrentClient("https://qb.example.com", "qbuser", "qbpass",
                           transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DownloadClientError) as exc_info:
            client.ensure_category("movies")
        assert exc_info.value.kind == DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# fetch_release tests
# ---------------------------------------------------------------------------


def test_fetch_release_torrent_bytes(admin):
    """A 200 response starting with 'd' is accepted as torrent bytes."""
    torrent_data = b"d8:announce35:http://example.com/announce8:info" + b"d" + b"x" * 100

    def handler(request):
        return httpx.Response(200, content=torrent_data)

    result = fetch_release("https://tracker.example.com/torrent",
                           transport=httpx.MockTransport(handler))

    assert result.torrent_bytes == torrent_data
    assert result.magnet is None


def test_fetch_release_magnet_redirect(admin):
    """A Location header starting with magnet: returns that magnet."""
    def handler(request):
        return httpx.Response(302, headers={"Location": "magnet:?xt=urn:btih:abc"})

    result = fetch_release("https://example.com/redirect",
                           transport=httpx.MockTransport(handler))

    assert result.magnet == "magnet:?xt=urn:btih:abc"
    assert result.torrent_bytes is None


def test_fetch_release_normal_redirect(admin):
    """A normal HTTP redirect follows the Location header."""
    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "https://example.com/target"})
        return httpx.Response(200, content=b"d8:info" + b"d" + b"x" * 50)

    result = fetch_release("https://example.com/redirect",
                           transport=httpx.MockTransport(handler))

    assert result.torrent_bytes is not None


def test_fetch_release_too_many_redirects(admin):
    """More than 5 redirects raises bad_response."""
    count = [0]

    def handler(request):
        count[0] += 1
        return httpx.Response(302, headers={"Location": f"https://example.com/r{count[0]}"})

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/start",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.BAD_RESPONSE


def test_fetch_release_not_bencoded(admin):
    """A 200 response not starting with 'd' raises bad_response."""
    def handler(request):
        return httpx.Response(200, text="This is HTML")

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/file",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.BAD_RESPONSE


def test_fetch_release_too_large(admin):
    """A torrent larger than 10 MB raises too_large."""
    big_data = b"d" + b"x" * (10 * 1024 * 1024 + 1)

    def handler(request):
        return httpx.Response(200, content=big_data)

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/big",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.TOO_LARGE


def test_fetch_release_5xx(admin):
    """A 5xx response raises unreachable."""
    def handler(request):
        return httpx.Response(502, text="Bad Gateway")

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/broken",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.UNREACHABLE


def test_fetch_release_network_error(admin):
    """A network error raises unreachable."""
    def handler(request):
        raise httpx.ConnectError("Connection refused")

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/offline",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.UNREACHABLE


# ---------------------------------------------------------------------------
# New tests for 28a improvements
# ---------------------------------------------------------------------------


def test_fetch_release_relative_redirect(admin):
    """A relative Location is resolved against the current URL."""
    def handler(request):
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "../target"})
        return httpx.Response(200, content=b"d8:info" + b"d" + b"x" * 50)

    result = fetch_release("https://example.com/a/redirect",
                           transport=httpx.MockTransport(handler))

    assert result.torrent_bytes is not None


def test_fetch_release_missing_location(admin):
    """A 3xx response without a Location header raises bad_response."""
    def handler(request):
        return httpx.Response(302)

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/redirect",
                      transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.BAD_RESPONSE


def test_fetch_release_streamed_body_exceeds_limit(admin):
    """A streamed body that goes over the limit stops early."""
    chunk_size = 1024 * 1024  # 1 MB
    max_chunks = 50
    pulled = [0]

    def gen():
        for _ in range(max_chunks):
            pulled[0] += 1
            yield b"d" + b"x" * chunk_size

    def handler(request):
        return httpx.Response(200, content=gen())

    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release("https://example.com/big",
                       transport=httpx.MockTransport(handler))
    assert exc_info.value.kind == ReleaseFetchErrorKind.TOO_LARGE
    assert pulled[0] < 15


def test_fetched_release_one_of_rule():
    """FetchedRelease raises ValueError unless exactly one of magnet/torrent_bytes is set."""
    with pytest.raises(ValueError):
        FetchedRelease()

    with pytest.raises(ValueError):
        FetchedRelease(magnet="x", torrent_bytes=b"y")

    FetchedRelease(magnet="x")
    FetchedRelease(torrent_bytes=b"y")


def test_fetch_release_error_not_in_error_string(admin):
    """Error strings never contain the URL."""
    def handler(request):
        raise httpx.ConnectError("Connection refused")

    url = "https://tracker.example.com/secret?apikey=abc123"
    with pytest.raises(ReleaseFetchError) as exc_info:
        fetch_release(url, transport=httpx.MockTransport(handler))
    assert url not in str(exc_info.value)
