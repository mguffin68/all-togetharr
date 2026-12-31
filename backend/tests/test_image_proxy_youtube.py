"""Image proxy tests for YouTube trailer thumbnails."""

import httpx
import pytest

import all_togetharr.platform.image_proxy as image_proxy
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user

PASSWORD = "correct horse battery"

TMDB_POSTER = "https://image.tmdb.org/t/p/w342/poster.jpg"
YOUTUBE_THUMB = "https://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg"

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def login_as(client, role=Role.VIEWER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post(
        "/api/v1/auth/login",
        json={"name": name, "password": PASSWORD},
    )
    assert response.status_code == 200


def mock_upstream(monkeypatch, handler):
    """Route the image proxy's upstream fetch through an httpx.MockTransport."""
    mock_transport = httpx.MockTransport(handler)
    real_fetch = image_proxy.fetch_image

    def wrapper(final, *, transport=None):
        return real_fetch(final, transport=mock_transport)

    monkeypatch.setattr(image_proxy, "fetch_image", wrapper)


def image_handler(content=JPEG_BYTES, content_type="image/jpeg", status=200):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            status, content=content, headers={"content-type": content_type}
        )

    handler.calls = calls
    return handler


def get_images(client, src, size="preview", **kwargs):
    return client.get("/api/v1/images", params={"src": src, "size": size}, **kwargs)


def cache_entries(settings):
    cache_dir = settings.config_dir / "image-cache"
    if not cache_dir.exists():
        return []
    return list(cache_dir.iterdir())


# --- allowed YouTube thumbnail ---


def test_youtube_thumbnail_served_without_cache_file(client, settings, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, YOUTUBE_THUMB, "preview")

    assert response.status_code == 200
    assert response.content == JPEG_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert handler.calls == [YOUTUBE_THUMB]
    assert cache_entries(settings) == []


def test_youtube_thumbnail_not_served_from_disk_on_second_call(
    client, settings, monkeypatch
):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    assert get_images(client, YOUTUBE_THUMB, "preview").status_code == 200
    assert get_images(client, YOUTUBE_THUMB, "preview").status_code == 200

    assert handler.calls == [YOUTUBE_THUMB, YOUTUBE_THUMB]
    assert cache_entries(settings) == []


# --- refused variations ---


@pytest.mark.parametrize(
    "src",
    [
        "http://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg",
        "https://I.YTIMG.COM/vi/abc_EFG-123/mqdefault.jpg",
        "https://i.ytimg.com:443/vi/abc_EFG-123/mqdefault.jpg",
        "https://user@i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg",
        "https://i.ytimg.com.evil.example/vi/abc_EFG-123/mqdefault.jpg",
        "https://www.youtube.com/watch?v=abc_EFG-123",
        "https://i.ytimg.com/vi/abc_EFG-123/hqdefault.jpg",
        "https://i.ytimg.com/vi/abc_EFG-12/mqdefault.jpg",
        "https://i.ytimg.com/vi/abc_EFG-1234/mqdefault.jpg",
        "https://i.ytimg.com/vi/abc_EFG-123/../x/mqdefault.jpg",
        "https://i.ytimg.com/vi/abc%2FEFG-1/mqdefault.jpg",
        "https://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg?x=1",
        "https://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg#x",
        "https://i.ytimg.com/vi/abc_EFG-123/mqdefault.jpg\n",
    ],
)
def test_youtube_thumbnail_variations_refused(client, monkeypatch, src):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, src, "preview")

    assert response.status_code == 400
    assert response.json()["detail"] == "Image source not allowed."
    assert handler.calls == []


def test_youtube_host_not_in_general_allowed_hosts():
    assert "i.ytimg.com" not in image_proxy._ALLOWED_HOSTS


# --- upstream failures ---


def test_youtube_redirect_is_502(client, monkeypatch):
    def handler(request):
        return httpx.Response(
            302, headers={"location": "https://evil.example.com/x.jpg"}
        )

    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, YOUTUBE_THUMB, "preview")
    assert response.status_code == 502
    assert response.json()["detail"] == "Image source redirected."


def test_youtube_404_is_502(client, monkeypatch):
    handler = image_handler(status=404)
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, YOUTUBE_THUMB, "preview")
    assert response.status_code == 502
    assert response.json()["detail"] == "Image fetch failed."


def test_youtube_html_is_502(client, monkeypatch):
    handler = image_handler(content=b"<html>no</html>", content_type="text/html")
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, YOUTUBE_THUMB, "preview")
    assert response.status_code == 502
    assert (
        response.json()["detail"]
        == "Image source returned an unsupported content type."
    )


def test_youtube_timeout_is_502(client, monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, YOUTUBE_THUMB, "preview")
    assert response.status_code == 502
    assert response.json()["detail"] == "Image fetch failed."


# --- TMDB images still cached ---


def test_tmdb_poster_still_written_to_disk_and_served_from_cache(
    client, settings, monkeypatch
):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    first = get_images(client, TMDB_POSTER, "preview")
    assert first.status_code == 200
    assert handler.calls == [TMDB_POSTER]
    files = cache_entries(settings)
    assert any(f.suffix == ".jpg" for f in files)
    assert any(f.suffix == ".json" for f in files)

    second = get_images(client, TMDB_POSTER, "preview")
    assert second.status_code == 200
    assert second.content == JPEG_BYTES
    assert handler.calls == [TMDB_POSTER]


# --- auth ---


def test_youtube_thumbnail_signed_out_is_401(client, settings, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)

    response = get_images(client, YOUTUBE_THUMB, "preview")
    assert response.status_code == 401
    assert handler.calls == []
    assert cache_entries(settings) == []
