"""Task 100b: per-title artwork (fanart.tv + TMDB), cached, with poster/background overrides."""

import json
import logging
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from sqlalchemy import inspect

import all_togetharr.catalog.artwork as artwork_module
from all_togetharr.catalog.artwork import (
    effective_backdrop_url,
    effective_poster_url,
    get_artwork,
    tmdb_image_url,
)
from all_togetharr.catalog.models import Title, TitleType
from all_togetharr.catalog.series_refresh import refresh_series
from all_togetharr.catalog.service import add_title
from all_togetharr.metadata.artwork_types import ArtworkImage
from all_togetharr.metadata.fanart import FanartArtwork, FanartError, FanartErrorKind
from all_togetharr.metadata.tmdb import (
    TitleDetails,
    TmdbError,
    TmdbErrorKind,
    TmdbImages,
)
from all_togetharr.platform.auth.models import Role
from all_togetharr.platform.auth.users import create_user
from all_togetharr.platform.image_proxy import proxy_image_url
from all_togetharr.platform.migrations import alembic_config
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import SettingsStore

PASSWORD = "correct horse battery"
SECRET = "super-secret-fanart-key-123"
CLIENT_SECRET = "super-secret-fanart-client-key-456"


def img(source, url, likes=0, lang="en", width=None, height=None):
    return ArtworkImage(source, url, url, lang, likes, width, height)


def fanart_img(url, likes=0, lang="en"):
    return img("fanart", url, likes, lang, 200, 300)


def tmdb_img(url, likes=0, lang="en"):
    return img("tmdb", url, likes, lang, 342, 513)


class FakeFanart:
    """Records calls; raises when configured."""

    def __init__(self, posters=None, backgrounds=None, error=None):
        self.posters = posters or []
        self.backgrounds = backgrounds or []
        self.error = error
        self.calls = []

    def movie_artwork(self, tmdb_id, imdb_id=None):
        self.calls.append(("movie", tmdb_id, imdb_id))
        if self.error is not None:
            raise self.error
        return FanartArtwork(self.posters, self.backgrounds, [])

    def tv_artwork(self, tvdb_id):
        self.calls.append(("tv", tvdb_id))
        if self.error is not None:
            raise self.error
        return FanartArtwork(self.posters, self.backgrounds, [])

    def close(self):
        pass


class FakeTmdb:
    """Records images() calls; raises when configured."""

    def __init__(self, posters=None, backdrops=None, error=None):
        self.posters = posters or []
        self.backdrops = backdrops or []
        self.error = error
        self.calls = []

    def images(self, tmdb_id, title_type):
        self.calls.append((tmdb_id, title_type))
        if self.error is not None:
            raise self.error
        return TmdbImages(self.posters, self.backdrops)

    def close(self):
        pass


class FakeDetailsTmdb:
    """Returns a fixed TitleDetails for add_title / refresh_series."""

    def __init__(self, details):
        self._details = details

    def details(self, tmdb_id, title_type):
        return self._details


def make_store(session, config_dir):
    return SettingsStore(session, SecretBox(load_or_create_key(config_dir)))


def store_title(session, tmdb_id=603, title_type=TitleType.MOVIE, **kwargs):
    title = Title(type=title_type, tmdb_id=tmdb_id, name="Stored", **kwargs)
    session.add(title)
    session.commit()
    return title


def login_as(client, role=Role.MANAGER, name="Mike"):
    with client.app.state.session_factory() as db_session:
        create_user(db_session, name, role, password=PASSWORD)
        db_session.commit()
    response = client.post("/api/v1/auth/login", json={"name": name, "password": PASSWORD})
    assert response.status_code == 200


def set_fanart(session, config_dir, enabled=True, api_key=SECRET, client_key=None):
    store = make_store(session, config_dir)
    store.set("fanart.enabled", enabled)
    if api_key is not None:
        store.set("fanart.api_key", api_key)
    if client_key is not None:
        store.set("fanart.client_key", client_key)
    session.commit()


def movie_details(tmdb_id=603, backdrop_path="/backdrop.jpg", poster_path="/poster.jpg"):
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.MOVIE,
        name="The Matrix",
        year=1999,
        overview="An overview",
        poster_path=poster_path,
        imdb_id="tt0133093",
        tvdb_id=None,
        runtime_minutes=90,
        seasons=[],
        release_dates=None,
        backdrop_path=backdrop_path,
    )


def series_details(tmdb_id=1396, backdrop_path="/backdrop.jpg", tvdb_id=1396):
    return TitleDetails(
        tmdb_id=tmdb_id,
        type=TitleType.SERIES,
        name="Stored",
        year=2008,
        overview="An overview",
        poster_path="/poster.jpg",
        imdb_id="tt1396",
        tvdb_id=tvdb_id,
        runtime_minutes=None,
        seasons=[],
        release_dates=None,
        backdrop_path=backdrop_path,
    )


# --- migration ---


def test_migration_0041_upgrade_and_downgrade(client, settings, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", settings.database_url)
    config = alembic_config()
    engine = client.app.state.engine

    command.downgrade(config, "0040_downloads_seeding_done_at")
    cols = {item["name"] for item in inspect(engine).get_columns("titles")}
    assert "backdrop_path" not in cols
    assert "poster_override_url" not in cols
    assert "backdrop_override_url" not in cols

    command.upgrade(config, "head")
    cols = {item["name"] for item in inspect(engine).get_columns("titles")}
    assert "backdrop_path" in cols
    assert "poster_override_url" in cols
    assert "backdrop_override_url" in cols


# --- refresh / add store backdrop_path; overrides survive ---


def test_add_title_stores_backdrop_path(session):
    title = add_title(session, FakeDetailsTmdb(movie_details()), 603, TitleType.MOVIE)
    assert title.backdrop_path == "/backdrop.jpg"
    assert title.poster_path == "/poster.jpg"


def test_series_refresh_stores_backdrop_path_and_keeps_overrides(session):
    title = store_title(
        session,
        1396,
        TitleType.SERIES,
        poster_override_url="https://fanart.tv/override-poster.jpg",
        backdrop_override_url="https://fanart.tv/override-backdrop.jpg",
    )
    result = refresh_series(session, FakeDetailsTmdb(series_details()))
    session.refresh(title)

    assert result["failed"] == 0
    assert title.backdrop_path == "/backdrop.jpg"
    assert title.poster_override_url == "https://fanart.tv/override-poster.jpg"
    assert title.backdrop_override_url == "https://fanart.tv/override-backdrop.jpg"


# --- URL helpers ---


def test_tmdb_image_url_helper():
    assert tmdb_image_url("/poster.jpg", "w342") == "https://image.tmdb.org/t/p/w342/poster.jpg"
    assert tmdb_image_url(None, "w342") is None
    assert tmdb_image_url("", "w342") is None


def test_effective_urls_prefer_overrides():
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        name="Stored",
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
        poster_override_url="https://fanart.tv/override-poster.jpg",
        backdrop_override_url=None,
    )
    assert effective_poster_url(title) == proxy_image_url(
        "https://fanart.tv/override-poster.jpg", "preview"
    )
    assert effective_backdrop_url(title) == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )


def test_effective_urls_fall_back_to_tmdb_paths():
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=603,
        name="Stored",
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    assert effective_poster_url(title) == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/poster.jpg", "preview"
    )
    assert effective_backdrop_url(title) == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )


# --- combined list order / dedupe ---


def test_combined_list_order_and_dedupe(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    fanart = FakeFanart(
        posters=[
            fanart_img("https://fanart.tv/p1.jpg", 20),
            fanart_img("https://fanart.tv/p2.jpg", 10),
        ],
        backgrounds=[fanart_img("https://fanart.tv/bg1.jpg", 5)],
    )
    tmdb = FakeTmdb(
        posters=[
            tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg", 1),
            tmdb_img("https://fanart.tv/p2.jpg", 3),
        ],
        backdrops=[tmdb_img("https://image.tmdb.org/t/p/w780/bg1.jpg", 1)],
    )
    data = get_artwork(
        session, title, settings,
        store=make_store(session, settings.config_dir),
        tmdb=tmdb, fanart=fanart,
    )

    assert [p["url"] for p in data["posters"]] == [
        "https://fanart.tv/p1.jpg",
        "https://fanart.tv/p2.jpg",
        "https://image.tmdb.org/t/p/w342/t1.jpg",
    ]
    assert [p["source"] for p in data["posters"]] == ["fanart", "fanart", "tmdb"]
    assert [b["url"] for b in data["backgrounds"]] == [
        "https://fanart.tv/bg1.jpg",
        "https://image.tmdb.org/t/p/w780/bg1.jpg",
    ]
    assert [b["source"] for b in data["backgrounds"]] == ["fanart", "tmdb"]


def test_items_have_expected_shape(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    fanart = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg", 7, lang="fr")])
    data = get_artwork(
        session, title, settings,
        store=make_store(session, settings.config_dir),
        tmdb=FakeTmdb(), fanart=fanart,
    )

    item = data["posters"][0]
    assert item == {
        "source": "fanart",
        "url": "https://fanart.tv/p1.jpg",
        "thumb_url": "https://fanart.tv/p1.jpg",
        "proxy_thumb_url": proxy_image_url("https://fanart.tv/p1.jpg", "preview"),
        "proxy_url": proxy_image_url("https://fanart.tv/p1.jpg", "full"),
        "lang": "fr",
        "likes": 7,
        "width": 200,
        "height": 300,
    }


# --- fanart gating ---


def test_fanart_disabled_tmdb_only(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    # fanart.enabled defaults to False
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb)

    assert [p["source"] for p in data["posters"]] == ["tmdb"]
    assert tmdb.calls == [(603, TitleType.MOVIE)]


def test_fanart_enabled_without_key_tmdb_only(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    store.set("fanart.enabled", True)
    session.commit()
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb)

    assert [p["source"] for p in data["posters"]] == ["tmdb"]


def test_series_without_tvdb_id_skips_fanart(session, settings):
    title = store_title(session, 1396, TitleType.SERIES, tvdb_id=None)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg")])
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert fanart.calls == []
    assert [p["source"] for p in data["posters"]] == ["tmdb"]


def test_movie_uses_tmdb_id_and_imdb_fallback(session, settings):
    title = store_title(session, 603, TitleType.MOVIE, imdb_id="tt0133093")
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg")])
    tmdb = FakeTmdb()
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert fanart.calls == [("movie", 603, "tt0133093")]
    assert [p["source"] for p in data["posters"]] == ["fanart"]


def test_series_uses_tvdb_id(session, settings):
    title = store_title(session, 1396, TitleType.SERIES, tvdb_id=1396)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg")])
    tmdb = FakeTmdb()
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert fanart.calls == [("tv", 1396)]
    assert [p["source"] for p in data["posters"]] == ["fanart"]


# --- error handling ---


def test_fanart_error_falls_back_to_tmdb_only(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(error=FanartError(FanartErrorKind.UNREACHABLE))
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert [p["source"] for p in data["posters"]] == ["tmdb"]


def test_tmdb_error_falls_back_to_fanart_only(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg")])
    tmdb = FakeTmdb(error=TmdbError(TmdbErrorKind.NOT_CONFIGURED))
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert [p["source"] for p in data["posters"]] == ["fanart"]


def test_both_fail_returns_empty_lists(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(error=FanartError(FanartErrorKind.UNREACHABLE))
    tmdb = FakeTmdb(error=TmdbError(TmdbErrorKind.NOT_CONFIGURED))
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert data == {"posters": [], "backgrounds": []}


def test_both_fail_returns_stale_cache_when_present(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    config_dir = settings.config_dir
    cache_path = config_dir / "artwork" / f"{title.id}.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    stale_posters = [{
        "source": "fanart", "url": "https://fanart.tv/stale.jpg",
        "thumb_url": "https://fanart.tv/stale.jpg", "lang": "en",
        "likes": 1, "width": 200, "height": 300,
    }]
    cache_path.write_text(json.dumps({
        "fetched_at": (datetime.now(UTC) - timedelta(days=8)).isoformat(),
        "posters": stale_posters,
        "backgrounds": [],
    }))

    store = make_store(session, config_dir)
    set_fanart(session, config_dir)
    fanart = FakeFanart(error=FanartError(FanartErrorKind.UNREACHABLE))
    tmdb = FakeTmdb(error=TmdbError(TmdbErrorKind.NOT_CONFIGURED))
    data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert data["posters"] == stale_posters


# --- cache ---


def test_cache_reused_within_7_days(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    data1 = get_artwork(session, title, settings, store=store, tmdb=tmdb)
    data2 = get_artwork(session, title, settings, store=store, tmdb=tmdb)

    assert data1 == data2
    assert tmdb.calls == [(603, TitleType.MOVIE)]


def test_cache_refreshed_after_7_days(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    get_artwork(session, title, settings, store=store, tmdb=tmdb)
    cache_path = settings.config_dir / "artwork" / f"{title.id}.json"
    payload = json.loads(cache_path.read_text())
    payload["fetched_at"] = (datetime.now(UTC) - timedelta(days=8)).isoformat()
    cache_path.write_text(json.dumps(payload))

    get_artwork(session, title, settings, store=store, tmdb=tmdb)
    assert tmdb.calls == [(603, TitleType.MOVIE), (603, TitleType.MOVIE)]


def test_refresh_true_bypasses_cache(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    get_artwork(session, title, settings, store=store, tmdb=tmdb)
    get_artwork(session, title, settings, store=store, tmdb=tmdb, refresh=True)

    assert tmdb.calls == [(603, TitleType.MOVIE), (603, TitleType.MOVIE)]


def test_cache_written_atomically_with_fetched_at(session, settings):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    get_artwork(session, title, settings, store=store, tmdb=tmdb)

    cache_path = settings.config_dir / "artwork" / f"{title.id}.json"
    payload = json.loads(cache_path.read_text())
    assert payload["fetched_at"]
    assert payload["posters"][0]["url"] == "https://image.tmdb.org/t/p/w342/t1.jpg"
    assert not list((settings.config_dir / "artwork").glob(".tmp-*"))


# --- logs never contain keys ---


def test_fanart_key_never_in_logs(session, settings, caplog):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    set_fanart(session, settings.config_dir)
    fanart = FakeFanart(error=FanartError(FanartErrorKind.UNREACHABLE, detail=f"boom {SECRET}"))
    tmdb = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    with caplog.at_level(logging.WARNING):
        data = get_artwork(session, title, settings, store=store, tmdb=tmdb, fanart=fanart)

    assert SECRET not in caplog.text
    assert CLIENT_SECRET not in caplog.text
    assert [p["source"] for p in data["posters"]] == ["tmdb"]


def test_tmdb_error_never_logs_key(session, settings, caplog):
    title = store_title(session, 603, TitleType.MOVIE)
    store = make_store(session, settings.config_dir)
    store.set("tmdb.api_key", SECRET)
    session.commit()
    tmdb = FakeTmdb(error=TmdbError(TmdbErrorKind.NOT_CONFIGURED))

    with caplog.at_level(logging.WARNING):
        get_artwork(session, title, settings, store=store, tmdb=tmdb)

    assert SECRET not in caplog.text


# --- routes ---


@pytest.fixture
def fake_clients(monkeypatch):
    state = {}

    def fanart_factory(api_key, client_key=None, **kwargs):
        return state["fanart"]

    def tmdb_factory(store, base_url=None, **kwargs):
        return state["tmdb"]

    monkeypatch.setattr(artwork_module, "FanartClient", fanart_factory)
    monkeypatch.setattr(artwork_module, "client_from_settings", tmdb_factory)
    return state


def test_get_artwork_route_returns_combined_and_current(client, session, settings, fake_clients):
    login_as(client, Role.VIEWER)
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(
        posters=[fanart_img("https://fanart.tv/p1.jpg", 20)],
        backgrounds=[fanart_img("https://fanart.tv/bg1.jpg", 5)],
    )
    fake_clients["tmdb"] = FakeTmdb(
        posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg", 1)],
        backdrops=[tmdb_img("https://image.tmdb.org/t/p/w780/bg1.jpg", 1)],
    )

    response = client.get(f"/api/v1/titles/{title.id}/artwork")

    assert response.status_code == 200
    body = response.json()
    assert [p["url"] for p in body["posters"]] == [
        "https://fanart.tv/p1.jpg",
        "https://image.tmdb.org/t/p/w342/t1.jpg",
    ]
    assert [b["url"] for b in body["backgrounds"]] == [
        "https://fanart.tv/bg1.jpg",
        "https://image.tmdb.org/t/p/w780/bg1.jpg",
    ]
    assert body["current"] == {
        "poster_url": proxy_image_url("https://image.tmdb.org/t/p/w342/poster.jpg", "preview"),
        "backdrop_url": proxy_image_url("https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"),
        "poster_overridden": False,
        "backdrop_overridden": False,
    }


def test_get_artwork_route_404_for_missing_title(client):
    login_as(client, Role.VIEWER)
    response = client.get("/api/v1/titles/999999/artwork")
    assert response.status_code == 404


def test_get_artwork_route_refresh_query_bypasses_cache(client, session, settings, fake_clients):
    login_as(client, Role.VIEWER)
    title = store_title(session, 603, TitleType.MOVIE)
    fake_clients["fanart"] = FakeFanart()
    fake_clients["tmdb"] = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    client.get(f"/api/v1/titles/{title.id}/artwork")
    client.get(f"/api/v1/titles/{title.id}/artwork")
    assert fake_clients["tmdb"].calls == [(603, TitleType.MOVIE)]

    client.get(f"/api/v1/titles/{title.id}/artwork", params={"refresh": "true"})
    assert fake_clients["tmdb"].calls == [(603, TitleType.MOVIE), (603, TitleType.MOVIE)]


def test_get_artwork_route_401_anonymous(client):
    response = client.get("/api/v1/titles/1/artwork")
    assert response.status_code == 401


def test_put_artwork_sets_and_clears_overrides(client, session, settings, fake_clients):
    login_as(client, Role.MANAGER)
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(
        posters=[fanart_img("https://fanart.tv/p1.jpg", 20)],
        backgrounds=[fanart_img("https://fanart.tv/bg1.jpg", 5)],
    )
    fake_clients["tmdb"] = FakeTmdb(
        posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg", 1)],
        backdrops=[tmdb_img("https://image.tmdb.org/t/p/w780/bg1.jpg", 1)],
    )

    response = client.put(
        f"/api/v1/titles/{title.id}/artwork",
        json={"poster_url": "https://fanart.tv/p1.jpg", "backdrop_url": "https://fanart.tv/bg1.jpg"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["current"]["poster_url"] == proxy_image_url("https://fanart.tv/p1.jpg", "preview")
    assert body["current"]["backdrop_url"] == proxy_image_url("https://fanart.tv/bg1.jpg", "full")
    assert body["current"]["poster_overridden"] is True
    assert body["current"]["backdrop_overridden"] is True
    session.refresh(title)
    assert title.poster_override_url == "https://fanart.tv/p1.jpg"
    assert title.backdrop_override_url == "https://fanart.tv/bg1.jpg"

    response = client.put(
        f"/api/v1/titles/{title.id}/artwork",
        json={"poster_url": None, "backdrop_url": None},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["current"]["poster_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/poster.jpg", "preview"
    )
    assert body["current"]["backdrop_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )
    assert body["current"]["poster_overridden"] is False
    assert body["current"]["backdrop_overridden"] is False
    session.refresh(title)
    assert title.poster_override_url is None
    assert title.backdrop_override_url is None


def test_put_artwork_absent_key_leaves_override_unchanged(client, session, settings, fake_clients):
    login_as(client, Role.MANAGER)
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_override_url="https://fanart.tv/p1.jpg",
        backdrop_override_url="https://fanart.tv/bg1.jpg",
    )
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(
        posters=[fanart_img("https://fanart.tv/p1.jpg", 20)],
        backgrounds=[fanart_img("https://fanart.tv/bg1.jpg", 5)],
    )
    fake_clients["tmdb"] = FakeTmdb()

    response = client.put(
        f"/api/v1/titles/{title.id}/artwork",
        json={"backdrop_url": "https://fanart.tv/bg1.jpg"},
    )

    assert response.status_code == 200
    session.refresh(title)
    assert title.poster_override_url == "https://fanart.tv/p1.jpg"
    assert title.backdrop_override_url == "https://fanart.tv/bg1.jpg"


def test_put_artwork_rejects_url_not_in_list(client, session, settings, fake_clients):
    login_as(client, Role.MANAGER)
    title = store_title(session, 603, TitleType.MOVIE)
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(posters=[fanart_img("https://fanart.tv/p1.jpg", 20)])
    fake_clients["tmdb"] = FakeTmdb()

    response = client.put(
        f"/api/v1/titles/{title.id}/artwork",
        json={"poster_url": "https://evil.example.com/not-in-the-list.jpg"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "That image is not in this title's artwork list."
    session.refresh(title)
    assert title.poster_override_url is None


def test_put_artwork_rejects_backdrop_url_not_in_list(client, session, settings, fake_clients):
    login_as(client, Role.MANAGER)
    title = store_title(session, 603, TitleType.MOVIE)
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(backgrounds=[fanart_img("https://fanart.tv/bg1.jpg", 5)])
    fake_clients["tmdb"] = FakeTmdb()

    response = client.put(
        f"/api/v1/titles/{title.id}/artwork",
        json={"backdrop_url": "https://evil.example.com/not-in-the-list.jpg"},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "That image is not in this title's artwork list."


def test_put_artwork_forbidden_for_requester_and_viewer(client, session):
    title = store_title(session, 603, TitleType.MOVIE)
    login_as(client, Role.REQUESTER, name="Req")
    response = client.put(f"/api/v1/titles/{title.id}/artwork", json={"poster_url": None})
    assert response.status_code == 403

    client.post("/api/v1/auth/logout")
    login_as(client, Role.VIEWER, name="Viewer")
    response = client.put(f"/api/v1/titles/{title.id}/artwork", json={"poster_url": None})
    assert response.status_code == 403


def test_put_artwork_401_anonymous(client, session):
    title = store_title(session, 603, TitleType.MOVIE)
    response = client.put(f"/api/v1/titles/{title.id}/artwork", json={"poster_url": None})
    assert response.status_code == 401


def test_put_artwork_404_for_missing_title(client):
    login_as(client, Role.MANAGER)
    response = client.put("/api/v1/titles/999999/artwork", json={"poster_url": None})
    assert response.status_code == 404


def test_title_list_exposes_effective_urls_and_override_wins(client, session):
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    login_as(client, Role.VIEWER)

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

    title.poster_override_url = "https://fanart.tv/override-poster.jpg"
    title.backdrop_override_url = "https://fanart.tv/override-backdrop.jpg"
    session.commit()

    response = client.get("/api/v1/titles")
    item = next(i for i in response.json()["items"] if i["id"] == title.id)
    assert item["poster_url"] == proxy_image_url(
        "https://fanart.tv/override-poster.jpg", "preview"
    )
    assert item["backdrop_url"] == proxy_image_url(
        "https://fanart.tv/override-backdrop.jpg", "full"
    )


def test_title_detail_exposes_effective_urls_and_override_wins(client, session):
    title = store_title(
        session,
        603,
        TitleType.MOVIE,
        poster_path="/poster.jpg",
        backdrop_path="/backdrop.jpg",
    )
    login_as(client, Role.VIEWER)

    response = client.get(f"/api/v1/titles/{title.id}")
    assert response.status_code == 200
    body = response.json()
    assert body["poster_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w342/poster.jpg", "preview"
    )
    assert body["backdrop_url"] == proxy_image_url(
        "https://image.tmdb.org/t/p/w1280/backdrop.jpg", "full"
    )
    assert body["poster_path"] == "/poster.jpg"

    title.poster_override_url = "https://fanart.tv/override-poster.jpg"
    title.backdrop_override_url = "https://fanart.tv/override-backdrop.jpg"
    session.commit()

    response = client.get(f"/api/v1/titles/{title.id}")
    body = response.json()
    assert body["poster_url"] == proxy_image_url(
        "https://fanart.tv/override-poster.jpg", "preview"
    )
    assert body["backdrop_url"] == proxy_image_url(
        "https://fanart.tv/override-backdrop.jpg", "full"
    )


def test_route_fanart_key_never_in_logs(client, session, settings, fake_clients, caplog):
    login_as(client, Role.VIEWER)
    title = store_title(session, 603, TitleType.MOVIE)
    set_fanart(session, settings.config_dir)
    fake_clients["fanart"] = FakeFanart(
        error=FanartError(FanartErrorKind.UNREACHABLE, detail=f"boom {SECRET}")
    )
    fake_clients["tmdb"] = FakeTmdb(posters=[tmdb_img("https://image.tmdb.org/t/p/w342/t1.jpg")])

    with caplog.at_level(logging.WARNING):
        response = client.get(f"/api/v1/titles/{title.id}/artwork")

    assert response.status_code == 200
    assert SECRET not in caplog.text
    assert CLIENT_SECRET not in caplog.text
