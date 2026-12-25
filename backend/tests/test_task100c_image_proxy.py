"""Task 100c: image proxy — validated, cached, size-rewritten image URLs."""

import json

import httpx
import pytest

import all_togetharr.platform.image_proxy as image_proxy
from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.image_proxy import proxy_image_url
from all_togetharr.requests.models import MediaRequest, RequestStatus

PASSWORD = "correct horse battery"

TMDB_POSTER = "https://image.tmdb.org/t/p/w342/poster.jpg"
FANART_POSTER = "https://fanart.tv/fanart/movies/603/movieposter/1/p.jpg"

JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def login_as(client, role=Role.VIEWER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def store_title(session, tmdb_id=603, title_type=TitleType.MOVIE, **kwargs):
    title = Title(type=title_type, tmdb_id=tmdb_id, name="Stored", **kwargs)
    session.add(title)
    session.commit()
    return title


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
        return httpx.Response(status, content=content, headers={"content-type": content_type})

    handler.calls = calls
    return handler


def get_images(client, src, size="preview", **kwargs):
    return client.get("/api/v1/images", params={"src": src, "size": size}, **kwargs)


# --- allowed sources: fetch, cache, re-serve ---


def test_allowed_tmdb_url_fetched_and_cached(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 200
    assert response.content == JPEG_BYTES
    assert response.headers["content-type"] == "image/jpeg"
    assert handler.calls == [TMDB_POSTER]

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 200
    assert response.content == JPEG_BYTES
    # The second request is served from cache — no second upstream call.
    assert handler.calls == [TMDB_POSTER]


def test_allowed_fanart_url_fetched_and_cached(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, FANART_POSTER, "preview")

    assert response.status_code == 200
    assert response.content == JPEG_BYTES
    assert handler.calls == [FANART_POSTER]

    response = get_images(client, FANART_POSTER, "preview")

    assert response.status_code == 200
    assert handler.calls == [FANART_POSTER]


def test_cache_files_written_atomically(client, settings, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    get_images(client, TMDB_POSTER, "preview")

    cache_dir = settings.config_dir / "image-cache"
    files = list(cache_dir.iterdir())
    assert any(f.suffix == ".jpg" for f in files)
    assert any(f.suffix == ".json" for f in files)
    # No leftover temp files.
    assert not [f for f in files if f.name.startswith(".tmp-")]

    sidecar = next(f for f in files if f.suffix == ".json")
    assert json.loads(sidecar.read_text()) == {"content_type": "image/jpeg"}


# --- size rewriting ---


def test_preview_rewrites_tmdb_to_w342(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, "https://image.tmdb.org/t/p/original/poster.jpg", "preview")

    assert response.status_code == 200
    assert handler.calls == ["https://image.tmdb.org/t/p/w342/poster.jpg"]


def test_full_rewrites_tmdb_to_w1280(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, "https://image.tmdb.org/t/p/original/backdrop.jpg", "full")

    assert response.status_code == 200
    assert handler.calls == ["https://image.tmdb.org/t/p/w1280/backdrop.jpg"]


def test_fanart_url_passes_through_unchanged(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    get_images(client, FANART_POSTER, "preview")
    assert handler.calls == [FANART_POSTER]

    # preview and full share the same final URL for fanart, so the second
    # request is served from cache without another upstream call.
    get_images(client, FANART_POSTER, "full")
    assert handler.calls == [FANART_POSTER]


# --- SSRF / invalid sources: 400 without any upstream call ---


@pytest.mark.parametrize(
    "src",
    [
        "http://image.tmdb.org/t/p/w342/poster.jpg",  # not https
        "https://127.0.0.1/t/p/w342/poster.jpg",  # loopback
        "https://localhost/t/p/w342/poster.jpg",  # localhost
        "https://evil.example.com/t/p/w342/poster.jpg",  # other host
        "https://image.tmdb.org.evil.com/t/p/w342/poster.jpg",  # subdomain trick
        "https://user:pass@image.tmdb.org/t/p/w342/poster.jpg",  # userinfo
        "https://evil.com@image.tmdb.org/t/p/w342/poster.jpg",  # @-trick
        "https://image.tmdb.org:443/t/p/w342/poster.jpg",  # port
        "https://image.tmdb.org/t/p/w342/../secret.jpg",  # path traversal
        "https://image.tmdb.org/t/p/w342/%2e%2e/secret.jpg",  # encoded path traversal
        "https://image.tmdb.org/not-a-tmdb-path/poster.jpg",  # bad TMDB path
        "https://image.tmdb.org/t/p/w342/",  # empty file segment
        "not-a-url",
    ],
)
def test_invalid_sources_rejected_without_upstream_call(client, monkeypatch, src):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, src, "preview")

    assert response.status_code == 400
    assert response.json()["detail"] == "Image source not allowed."
    assert handler.calls == []


def test_empty_src_rejected(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = client.get("/api/v1/images", params={"size": "preview"})

    assert response.status_code == 422
    assert handler.calls == []


# --- redirects and bad responses ---


def test_redirect_response_returns_502_and_not_cached(client, settings, monkeypatch):
    def handler(request):
        return httpx.Response(302, headers={"location": "https://evil.example.com/x.jpg"})

    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 502
    assert response.json()["detail"] == "Image source redirected."
    assert not list((settings.config_dir / "image-cache").glob("*.jpg"))


def test_non_200_response_returns_502_and_not_cached(client, settings, monkeypatch):
    handler = image_handler(status=500)
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 502
    assert not list((settings.config_dir / "image-cache").glob("*.jpg"))


def test_non_image_content_type_returns_502_and_not_cached(client, settings, monkeypatch):
    handler = image_handler(content=b"<html>not an image</html>", content_type="text/html")
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 502
    assert response.json()["detail"] == "Image source returned an unsupported content type."
    assert not list((settings.config_dir / "image-cache").glob("*.jpg"))


def test_oversized_image_returns_502_and_not_cached(client, settings, monkeypatch):
    big = b"\xff\xd8\xff\xe0" + b"\x00" * (10 * 1024 * 1024)
    handler = image_handler(content=big)
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 502
    assert response.json()["detail"] == "Image is too large."
    assert not list((settings.config_dir / "image-cache").glob("*.jpg"))


def test_network_error_returns_502(client, monkeypatch):
    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 502
    assert response.json()["detail"] == "Image fetch failed."


# --- headers, ETag, 304 ---


def test_cache_control_header_on_200(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"


def test_etag_and_304_on_match(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 200
    etag = response.headers["ETag"]
    assert etag.startswith('"') and etag.endswith('"')

    response = get_images(client, TMDB_POSTER, "preview", headers={"If-None-Match": etag})

    assert response.status_code == 304
    # Served from cache, no second upstream call.
    assert handler.calls == [TMDB_POSTER]


def test_304_for_unquoted_etag(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    response = get_images(client, TMDB_POSTER, "preview")
    etag = response.headers["ETag"].strip('"')

    response = get_images(client, TMDB_POSTER, "preview", headers={"If-None-Match": etag})

    assert response.status_code == 304


def test_anonymous_gets_401(client, monkeypatch):
    handler = image_handler()
    mock_upstream(monkeypatch, handler)

    response = get_images(client, TMDB_POSTER, "preview")

    assert response.status_code == 401
    assert handler.calls == []


# --- title payloads use proxy URLs ---


def test_title_payload_uses_proxy_urls(client, session):
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    login_as(client)

    response = client.get("/api/v1/titles")

    assert response.status_code == 200
    item = next(i for i in response.json()["items"] if i["id"] == title.id)
    assert item["poster_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/poster.jpg", "preview"
    )
    assert item["backdrop_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )
    assert item["poster_path"] == "/poster.jpg"


def test_title_payload_override_uses_proxy_url(client, session):
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
        poster_override_url=FANART_POSTER,
    )
    login_as(client)

    response = client.get(f"/api/v1/titles/{title.id}")

    assert response.status_code == 200
    body = response.json()
    assert body["poster_url"] == proxy_image_url(FANART_POSTER, "preview")
    assert body["backdrop_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )


# --- artwork list items carry proxy_* fields ---


def test_artwork_items_carry_proxy_fields(client, session, settings, monkeypatch):
    import all_togetharr.catalog.artwork as artwork_module
    from all_togetharr.metadata.artwork_types import ArtworkImage
    from all_togetharr.metadata.tmdb import TmdbImages

    title = store_title(session, 603, TitleType.MOVIE, poster_path="/poster.jpg")
    login_as(client)

    def fanart_factory(api_key, client_key=None, **kwargs):
        return None

    def tmdb_factory(store, base_url=None, **kwargs):
        class FakeTmdb:
            def images(self, tmdb_id, title_type):
                return TmdbImages(
                    [
                        ArtworkImage(
                            "tmdb",
                            "https://image.tmdb.org/t/p/original/t1.jpg",
                            "https://image.tmdb.org/t/p/w342/t1.jpg",
                            "en",
                            1,
                            342,
                            513,
                        )
                    ],
                    [],
                )

            def close(self):
                pass

        return FakeTmdb()

    monkeypatch.setattr(artwork_module, "FanartClient", fanart_factory)
    monkeypatch.setattr(artwork_module, "client_from_settings", tmdb_factory)

    response = client.get(f"/api/v1/titles/{title.id}/artwork")

    assert response.status_code == 200
    item = response.json()["posters"][0]
    assert item["url"] == "https://image.tmdb.org/t/p/original/t1.jpg"
    assert item["thumb_url"] == "https://image.tmdb.org/t/p/w342/t1.jpg"
    assert item["proxy_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/original/t1.jpg", "full"
    )
    assert item["proxy_thumb_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/t1.jpg", "preview"
    )


# --- requests API items carry the effective poster proxy URL ---


def test_requests_items_carry_poster_proxy_url(client, session):
    from all_togetharr.platform.auth.models import User

    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
    )
    login_as(client, Role.REQUESTER, "Alice")
    with client.app.state.session_factory() as db_session:
        user = db_session.query(User).filter_by(name_key="alice").first()
        row = MediaRequest(
            user_id=user.id,
            title_id=title.id,
            seasons=None,
            status=RequestStatus.requested,
        )
        db_session.add(row)
        db_session.commit()

    response = client.get("/api/v1/requests")

    assert response.status_code == 200
    item = next(i for i in response.json()["items"] if i["title_id"] == title.id)
    assert item["poster_path"] == "/poster.jpg"
    assert item["poster_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/poster.jpg", "preview"
    )


# --- fanart http URLs are upgraded at parse time and accepted here ---


def test_parsed_http_fanart_url_is_accepted_by_the_proxy(client, monkeypatch):
    """End-to-end: an http fanart URL from the API is upgraded by 100a's
    parsing so the proxy (https-only) accepts it and serves the image."""
    from all_togetharr.metadata.fanart import FanartClient

    body = {
        "movieposter": [
            {
                "id": 1,
                "url": "http://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg",
                "lang": "en",
                "likes": "3",
            },
        ],
    }

    def fanart_handler(request):
        return httpx.Response(200, json=body)

    with FanartClient("key", transport=httpx.MockTransport(fanart_handler)) as fa_client:
        poster = fa_client.movie_artwork(603).posters[0]

    assert poster.url == "https://assets.fanart.tv/fanart/movies/603/movieposter/x.jpg"

    # The parsed URL passes proxy validation directly...
    assert image_proxy.validate_src(poster.url) == poster.url

    # ...and the full proxy round trip works through the built proxy URL.
    handler = image_handler()
    mock_upstream(monkeypatch, handler)
    login_as(client)

    proxy_url = proxy_image_url(poster.url, "preview")
    response = client.get(proxy_url)

    assert response.status_code == 200
    assert response.content == JPEG_BYTES
    assert handler.calls == [poster.url]
