"""Task 26: Download client interface and qBittorrent adapter. Pure client code."""

import logging
from dataclasses import FrozenInstanceError
from pathlib import Path

import httpx
import pytest

from all_togetharr.downloads.client import (
    AddRequest,
    DownloadClient,
    DownloadClientError,
    DownloadClientErrorKind,
    DownloadState,
    DownloadStatus,
    new_grab_tag,
)
from all_togetharr.downloads.qbittorrent import QBittorrentClient

FIXTURES = Path(__file__).parent / "fixtures" / "qbittorrent"
BASE_URL = "https://qb.example.com"
USERNAME = "admin"
PASSWORD = "secretpass"


def fixture(name):
    return (FIXTURES / name).read_bytes()


def make_client(handler):
    return QBittorrentClient(
        BASE_URL, USERNAME, PASSWORD,
        transport=httpx.MockTransport(handler),
    )


def login_then(handler):
    """Return a handler that returns login_ok on auth/login and delegates after."""
    request_count = 0

    def inner(request):
        nonlocal request_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        request_count += 1
        return handler(request)

    return inner


# ---------------------------------------------------------------------------
# new_grab_tag
# ---------------------------------------------------------------------------

def test_new_grab_tag_prefix():
    tag = new_grab_tag()
    assert tag.startswith("at-")


def test_new_grab_tag_is_uuid_hex():
    tag = new_grab_tag()
    hex_part = tag[3:]
    int(hex_part, 16)


def test_new_grab_tag_unique():
    tags = {new_grab_tag() for _ in range(100)}
    assert len(tags) == 100


# ---------------------------------------------------------------------------
# AddRequest validation
# ---------------------------------------------------------------------------

def test_add_request_url_only():
    req = AddRequest(url="http://example.com/torrent.torrent", category="movies", tag="test")
    assert req.url == "http://example.com/torrent.torrent"
    assert req.magnet is None
    assert req.torrent_bytes is None


def test_add_request_magnet_only():
    req = AddRequest(magnet="magnet:?xt=abc", category="movies", tag="test")
    assert req.magnet == "magnet:?xt=abc"
    assert req.url is None
    assert req.torrent_bytes is None


def test_add_request_torrent_bytes_only():
    req = AddRequest(torrent_bytes=b"torrent data", category="movies", tag="test")
    assert req.torrent_bytes == b"torrent data"
    assert req.url is None
    assert req.magnet is None


def test_add_request_url_and_magnet_raises():
    with pytest.raises(ValueError):
        AddRequest(url="http://x.com/t.t", magnet="magnet:?xt=abc", category="movies", tag="test")


def test_add_request_all_none_raises():
    with pytest.raises(ValueError):
        AddRequest(url=None, magnet=None, torrent_bytes=None, category="movies", tag="test")


def test_add_request_url_and_torrent_bytes_raises():
    with pytest.raises(ValueError):
        AddRequest(url="http://x.com/t.t", torrent_bytes=b"data", category="movies", tag="test")


# ---------------------------------------------------------------------------
# DownloadClientError
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", [
    DownloadClientErrorKind.UNAUTHORIZED,
    DownloadClientErrorKind.UNREACHABLE,
    DownloadClientErrorKind.REJECTED,
    DownloadClientErrorKind.BAD_RESPONSE,
])
def test_error_has_fixed_message(kind):
    exc = DownloadClientError(kind)
    assert str(exc) != ""


def test_error_message_never_contains_sensitive_data():
    exc = DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED)
    assert "secretpass" not in str(exc)
    assert "admin" not in str(exc)


# ---------------------------------------------------------------------------
# DownloadState enum
# ---------------------------------------------------------------------------

def test_download_state_values():
    assert DownloadState.QUEUED.value == "queued"
    assert DownloadState.DOWNLOADING.value == "downloading"
    assert DownloadState.COMPLETED.value == "completed"
    assert DownloadState.PAUSED.value == "paused"
    assert DownloadState.STALLED.value == "stalled"
    assert DownloadState.ERROR.value == "error"


# ---------------------------------------------------------------------------
# DownloadStatus frozen dataclass
# ---------------------------------------------------------------------------

def test_download_status_is_frozen():
    status = DownloadStatus(
        hash="abc123", name="Test", state=DownloadState.DOWNLOADING,
        raw_state="downloading", progress=0.5, size_bytes=1000,
        downloaded_bytes=500, eta_seconds=60, save_path="/downloads",
        content_path="/downloads/test.mkv", category="movies",
    )
    assert status.hash == "abc123"
    with pytest.raises(FrozenInstanceError):
        status.hash = "new"


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

def test_login_success_stores_cookie():
    handler = login_then(lambda r: httpx.Response(200, text="OK"))
    with make_client(handler) as client:
        client.version()
    # No exception means login succeeded


def test_login_failure_raises_unauthorized():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_fail.txt"))
        return httpx.Response(200, text="OK")

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNAUTHORIZED


def test_login_403_raises_unauthorized():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(403)
        return httpx.Response(200, text="OK")

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNAUTHORIZED


def test_lazy_login_on_first_call():
    login_called = False

    def handler(request):
        nonlocal login_called
        if str(request.url).endswith("/api/v2/auth/login"):
            login_called = True
            return httpx.Response(200, content=fixture("login_ok.txt"))
        return httpx.Response(200, content=fixture("version.txt"))

    client = make_client(handler)
    assert login_called is False
    client.version()
    assert login_called is True


def test_context_manager_closes():
    def handler(request):
        return httpx.Response(200, content=fixture("login_ok.txt"))

    client = make_client(handler)
    with client:
        pass


# ---------------------------------------------------------------------------
# Re-login on 403
# ---------------------------------------------------------------------------

def test_403_triggers_one_retry_and_succeeds():
    call_count = 0

    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            call_count += 1
            return httpx.Response(200, content=fixture("login_ok.txt"))
        if call_count == 1 and str(request.url).endswith("/api/v2/app/version"):
            return httpx.Response(403)
        return httpx.Response(200, content=fixture("version.txt"))

    with make_client(handler) as client:
        result = client.version()
    assert result == "qBittorrent/5.0.0"
    assert call_count == 2


def test_second_403_after_retry_raises_unauthorized():
    call_count = 0

    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            call_count += 1
            return httpx.Response(200, content=fixture("login_ok.txt"))
        if str(request.url).endswith("/api/v2/app/version"):
            call_count += 1
            return httpx.Response(403)
        return httpx.Response(200, content=fixture("version.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNAUTHORIZED


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------

def test_version_returns_stripped_text():
    handler = login_then(lambda r: httpx.Response(200, content=fixture("version.txt")))
    with make_client(handler) as client:
        result = client.version()
    assert "qBittorrent" in result
    assert result.strip() == "qBittorrent/5.0.0"


# ---------------------------------------------------------------------------
# add with URL
# ---------------------------------------------------------------------------

def test_add_with_url_sends_correct_multipart():
    captured = {}

    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        captured["url"] = str(request.url)
        captured["content_type"] = request.headers.get("content-type", "")
        captured["body"] = request.content
        return httpx.Response(200, content=fixture("add_ok.txt"))

    with make_client(handler) as client:
        client.add(
            AddRequest(url="http://example.com/torrent.torrent", tag="at-test", category="movies")
        )

    assert "torrents/add" in captured["url"]
    body_text = captured["body"].decode()
    assert "http%3A%2F%2Fexample.com%2Ftorrent.torrent" in body_text
    assert "paused=false" in body_text


def test_add_with_magnet_sends_correct_multipart():
    captured = {}

    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        captured["body"] = request.content
        return httpx.Response(200, content=fixture("add_ok.txt"))

    with make_client(handler) as client:
        client.add(AddRequest(magnet="magnet:?xt=abc123", tag="at-test", category="movies"))

    body_text = captured["body"].decode()
    assert "magnet%3A%3Fxt%3Dabc123" in body_text


def test_add_with_torrent_bytes_sends_file():
    captured = {}

    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        captured["body"] = request.content
        return httpx.Response(200, content=fixture("add_ok.txt"))

    with make_client(handler) as client:
        client.add(AddRequest(torrent_bytes=b"fake torrent data", tag="at-test", category="movies"))

    body_text = captured["body"].decode()
    assert "release.torrent" in body_text
    assert "fake torrent data" in body_text


def test_add_fails_body_raises_rejected():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        return httpx.Response(200, content=fixture("add_fail.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.add(AddRequest(url="http://example.com/t.t", category="movies", tag="at-test"))
    assert caught.value.kind is DownloadClientErrorKind.REJECTED


def test_add_415_raises_rejected():
    call_count = 0
    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        call_count += 1
        if call_count == 1:
            return httpx.Response(415)
        return httpx.Response(200, content=fixture("add_ok.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.add(AddRequest(url="http://example.com/t.t", category="movies", tag="at-test"))
    assert caught.value.kind is DownloadClientErrorKind.REJECTED


# ---------------------------------------------------------------------------
# get_by_tag
# ---------------------------------------------------------------------------

def test_get_by_tag_found():
    handler = login_then(lambda r: httpx.Response(200, content=fixture("torrent_info.json")))

    with make_client(handler) as client:
        status = client.get_by_tag("at-abc123")

    assert status is not None
    assert status.hash == "abc123def456789"
    assert status.name == "The.Matrix.2024.1080p.WEB-DL.x264"
    assert status.state == DownloadState.DOWNLOADING
    assert status.raw_state == "downloading"
    assert status.progress == 0.5
    assert status.size_bytes == 3500000000
    assert status.downloaded_bytes == 1750000000
    assert status.eta_seconds == 3600
    assert status.save_path == "/downloads/The Matrix 2024"
    assert status.content_path == "/downloads/The Matrix 2024/The.Matrix.2024.1080p.WEB-DL.x264.mkv"
    assert status.category == "movies"


def test_get_by_tag_empty_list_returns_none():
    handler = login_then(lambda r: httpx.Response(200, content=fixture("torrent_info_empty.json")))

    with make_client(handler) as client:
        status = client.get_by_tag("at-nonexistent")
    assert status is None


def test_get_by_tag_invalid_json_raises_bad_response():
    call_count = 0
    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        call_count += 1
        if call_count == 1:
            return httpx.Response(200, content=fixture("torrent_info_invalid.json"))
        return httpx.Response(200, content=fixture("torrent_info.json"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.get_by_tag("at-bad")
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_get_by_tag_missing_hash_raises_bad_response():
    call_count = 0
    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        call_count += 1
        if call_count == 1:
            return httpx.Response(200, content=fixture("torrent_info_no_hash.json"))
        return httpx.Response(200, content=fixture("torrent_info.json"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.get_by_tag("at-bad")
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_get_by_tag_missing_state_raises_bad_response():
    call_count = 0
    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        call_count += 1
        if call_count == 1:
            return httpx.Response(200, content=fixture("torrent_info_no_state.json"))
        return httpx.Response(200, content=fixture("torrent_info.json"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.get_by_tag("at-bad")
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# State mapping
# ---------------------------------------------------------------------------

def _build_torrent(name, state, **overrides):
    base = {
        "name": name,
        "hash": "abc123",
        "fingerprint": "abc123",
        "peers": 0,
        "seeds": 0,
        "size": 1000000,
        "size_left": 500000,
        "progress": 0.5,
        "eta": -1,
        "dl_speed": 0,
        "up_speed": 0,
        "downloaded": 500000,
        "uploaded": 100000,
        "uploaded_once": 0,
        "downloaded_session": 0,
        "uploaded_session": 0,
        "ratio": 1.0,
        "link_count": 1,
        "content_path": "/downloads/test.mkv",
        "save_path": "/downloads",
        "state": state,
        "super_seeding": False,
        "sequence_name": name,
        "category": "",
        "tags": "",
        "num_complete": 0,
        "num_incomplete": 0,
        "num_leechs": 0,
        "num_seeds": 0,
        "dlspeed": 0,
        "upspeed": 0,
        "priority": 0,
        "avg_time": 0,
        "time_elapsed": 0,
        "completion_on": 0,
        "last_seen": 0,
        "trackers": [],
        "tracker_list": [],
        "num_downloaded": 0,
    }
    base.update(overrides)
    import json
    return json.dumps([base]).encode()


@pytest.mark.parametrize(
    "state,expected",
    [
        ("error", DownloadState.ERROR),
        ("missingFiles", DownloadState.ERROR),
        ("uploading", DownloadState.COMPLETED),
        ("stalledUP", DownloadState.COMPLETED),
        ("queuedUP", DownloadState.COMPLETED),
        ("forcedUP", DownloadState.COMPLETED),
        ("pausedUP", DownloadState.COMPLETED),
        ("stoppedUP", DownloadState.COMPLETED),
        ("checkingUP", DownloadState.COMPLETED),
        ("downloading", DownloadState.DOWNLOADING),
        ("forcedDL", DownloadState.DOWNLOADING),
        ("metaDL", DownloadState.DOWNLOADING),
        ("forcedMetaDL", DownloadState.DOWNLOADING),
        ("allocating", DownloadState.DOWNLOADING),
        ("checkingDL", DownloadState.DOWNLOADING),
        ("checkingResumeData", DownloadState.DOWNLOADING),
        ("moving", DownloadState.DOWNLOADING),
        ("queuedDL", DownloadState.QUEUED),
        ("pausedDL", DownloadState.PAUSED),
        ("stoppedDL", DownloadState.PAUSED),
        ("stalledDL", DownloadState.STALLED),
    ],
)
def test_state_mapping(state, expected):
    handler = login_then(
        lambda r: httpx.Response(200, content=_build_torrent("test", state))
    )

    with make_client(handler) as client:
        status = client.get_by_tag("at-test")
    assert status.state == expected
    assert status.raw_state == state


def test_unknown_state_maps_to_error():
    handler = login_then(
        lambda r: httpx.Response(200, content=_build_torrent("test", "weirdState"))
    )

    with make_client(handler) as client:
        status = client.get_by_tag("at-test")
    assert status.state == DownloadState.ERROR
    assert status.raw_state == "weirdState"


# ---------------------------------------------------------------------------
# eta handling
# ---------------------------------------------------------------------------

def test_eta_8640000_maps_to_none():
    handler = login_then(
        lambda r: httpx.Response(200, content=fixture("torrent_info_eta_max.json"))
    )

    with make_client(handler) as client:
        status = client.get_by_tag("at-test")
    assert status.eta_seconds is None


def test_eta_negative_maps_to_none():
    handler = login_then(
        lambda r: httpx.Response(200, content=fixture("torrent_info_eta_negative.json"))
    )

    with make_client(handler) as client:
        status = client.get_by_tag("at-test")
    assert status.eta_seconds is None


# ---------------------------------------------------------------------------
# remove
# ---------------------------------------------------------------------------

def test_remove_sends_correct_form():
    captured = {}

    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        captured["url"] = str(request.url)
        captured["body"] = request.content
        return httpx.Response(200, content=b"Ok.")

    with make_client(handler) as client:
        client.remove("abc123", delete_files=True)

    assert "torrents/delete" in captured["url"]
    body_text = captured["body"].decode()
    assert "deleteFiles=true" in body_text
    assert "abc123" in body_text


def test_remove_without_deleting_files():
    captured = {}

    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        captured["body"] = request.content
        return httpx.Response(200, content=b"Ok.")

    with make_client(handler) as client:
        client.remove("abc123", delete_files=False)

    body_text = captured["body"].decode()
    assert "deleteFiles=false" in body_text


# ---------------------------------------------------------------------------
# Error kinds
# ---------------------------------------------------------------------------

def test_network_error_maps_to_unreachable():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNREACHABLE


def test_5xx_maps_to_unreachable():
    def handler(request):
        return httpx.Response(500)

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNREACHABLE


def test_other_non_200_maps_to_bad_response():
    def handler(request):
        return httpx.Response(302)

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# Password never logged
# ---------------------------------------------------------------------------

def test_password_never_logged_on_unauthorized(caplog):
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(403)
        return httpx.Response(200, text="OK")

    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with pytest.raises(DownloadClientError):
        with make_client(handler) as client:
            client.version()

    assert PASSWORD not in caplog.text
    assert PASSWORD not in str(DownloadClientError(DownloadClientErrorKind.UNAUTHORIZED))


def test_password_never_logged_on_error(caplog):
    def handler(request):
        raise httpx.ConnectError(f"connection to {PASSWORD} refused")

    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with pytest.raises(DownloadClientError):
        with make_client(handler) as client:
            client.version()

    assert PASSWORD not in caplog.text


def test_password_never_logged_on_network_error_in_add(caplog):
    def handler(request):
        raise httpx.ReadTimeout("timeout reading")

    caplog.set_level(logging.DEBUG, logger="all_togetharr")

    with pytest.raises(DownloadClientError):
        with make_client(handler) as client:
            client.add(AddRequest(url="http://example.com/t.t", category="movies", tag="at-test"))

    assert PASSWORD not in caplog.text


# ---------------------------------------------------------------------------
# 10 second timeout
# ---------------------------------------------------------------------------

def test_client_has_10_second_timeout():
    client = QBittorrentClient(BASE_URL, USERNAME, PASSWORD)
    assert client._client.timeout.connect == 10.0
    client.close()


# ---------------------------------------------------------------------------
# Protocol conformance
# ---------------------------------------------------------------------------

def test_qbittorrent_client_implements_protocol():
    client = QBittorrentClient(BASE_URL, USERNAME, PASSWORD)
    assert isinstance(client, DownloadClient)
    client.close()


# ---------------------------------------------------------------------------
# Fix 1: Login error mapping
# ---------------------------------------------------------------------------

def test_login_500_maps_to_unreachable():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(500)
        return httpx.Response(200, content=fixture("version.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNREACHABLE


def test_login_404_maps_to_bad_response():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(404)
        return httpx.Response(200, content=fixture("version.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


def test_login_200_with_unknown_body_maps_to_bad_response():
    def handler(request):
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, text="unexpected body")
        return httpx.Response(200, content=fixture("version.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# Fix 2: Retry response is status-checked
# ---------------------------------------------------------------------------

def test_retry_on_403_that_returns_500_raises_unreachable():
    call_count = 0

    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            call_count += 1
            return httpx.Response(200, content=fixture("login_ok.txt"))
        if str(request.url).endswith("/api/v2/app/version"):
            call_count += 1
            if call_count == 1:
                return httpx.Response(403)
            return httpx.Response(500)
        return httpx.Response(200, content=fixture("version.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.version()
    assert caught.value.kind is DownloadClientErrorKind.UNREACHABLE


def test_retry_on_403_that_returns_415_raises_rejected():
    call_count = 0

    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            call_count += 1
            return httpx.Response(200, content=fixture("login_ok.txt"))
        if str(request.url).endswith("/api/v2/torrents/add"):
            call_count += 1
            if call_count == 1:
                return httpx.Response(403)
            return httpx.Response(415)
        return httpx.Response(200, content=fixture("add_ok.txt"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.add(AddRequest(url="http://example.com/t.t", category="movies", tag="at-test"))
    assert caught.value.kind is DownloadClientErrorKind.REJECTED


# ---------------------------------------------------------------------------
# Fix 3: ETA 0 stays 0
# ---------------------------------------------------------------------------

def test_eta_zero_stays_zero():
    handler = login_then(
        lambda r: httpx.Response(200, content=fixture("torrent_info_eta_zero.json"))
    )

    with make_client(handler) as client:
        status = client.get_by_tag("at-test")
    assert status.eta_seconds == 0


# ---------------------------------------------------------------------------
# Fix 4: Non-list JSON in get_by_tag
# ---------------------------------------------------------------------------

def test_get_by_tag_dict_json_raises_bad_response():
    call_count = 0
    def handler(request):
        nonlocal call_count
        if str(request.url).endswith("/api/v2/auth/login"):
            return httpx.Response(200, content=fixture("login_ok.txt"))
        call_count += 1
        if call_count == 1:
            return httpx.Response(200, content=b'{"hash":"abc","name":"x"}')
        return httpx.Response(200, content=fixture("torrent_info.json"))

    with pytest.raises(DownloadClientError) as caught:
        with make_client(handler) as client:
            client.get_by_tag("at-bad")
    assert caught.value.kind is DownloadClientErrorKind.BAD_RESPONSE


# ---------------------------------------------------------------------------
# Fix 5: AddRequest category and tag required
# ---------------------------------------------------------------------------

def test_add_request_requires_category():
    with pytest.raises(TypeError):
        AddRequest(url="http://x.com/t.t")


def test_add_request_requires_tag():
    with pytest.raises(TypeError):
        AddRequest(url="http://x.com/t.t", category="movies")


# ---------------------------------------------------------------------------
# Fix 6: DownloadState UPPERCASE members
# ---------------------------------------------------------------------------

def test_download_state_has_uppercase_members():
    assert hasattr(DownloadState, "QUEUED")
    assert hasattr(DownloadState, "DOWNLOADING")
    assert hasattr(DownloadState, "COMPLETED")
    assert hasattr(DownloadState, "PAUSED")
    assert hasattr(DownloadState, "STALLED")
    assert hasattr(DownloadState, "ERROR")


def test_download_state_uppercase_values():
    assert DownloadState.QUEUED == "queued"
    assert DownloadState.DOWNLOADING == "downloading"
    assert DownloadState.COMPLETED == "completed"
    assert DownloadState.PAUSED == "paused"
    assert DownloadState.STALLED == "stalled"
    assert DownloadState.ERROR == "error"
