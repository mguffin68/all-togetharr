"""Task 38a: configurable TMDB base URL so an e2e stack can point at a fake server."""

from contextlib import contextmanager

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from all_togetharr.catalog.models import TitleType
from all_togetharr.catalog.routes import get_tmdb_client
from all_togetharr.metadata.tmdb import client_from_settings
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings import Settings
from all_togetharr.platform.settings_store import SettingsStore


@pytest.fixture
def store(settings, tmp_path):
    engine = create_db_engine(settings)
    run_migrations(engine)
    with sessionmaker(bind=engine)() as session:
        yield SettingsStore(session, SecretBox(load_or_create_key(tmp_path / "keys")))
    engine.dispose()


def test_settings_default_tmdb_base_url():
    assert Settings().tmdb_base_url == "https://api.themoviedb.org/3"


def test_settings_tmdb_base_url_from_env_strips_trailing_slash(monkeypatch):
    monkeypatch.setenv("TMDB_BASE_URL", "http://fakes:8000/3/")

    assert Settings().tmdb_base_url == "http://fakes:8000/3"


def test_client_from_settings_uses_the_given_base_url(store):
    store.set("tmdb.api_key", "stored-key")

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": []})

    with client_from_settings(
        store,
        transport=httpx.MockTransport(handler),
        base_url="http://fakes:8000/3",
    ) as tmdb:
        tmdb.search("matrix", TitleType.MOVIE)

    assert len(seen) == 1
    assert seen[0].url.host == "fakes"
    assert seen[0].url.port == 8000
    assert seen[0].url.path.startswith("/3/")


def test_client_from_settings_defaults_to_tmdb_without_base_url(store):
    store.set("tmdb.api_key", "stored-key")

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": []})

    with client_from_settings(store, transport=httpx.MockTransport(handler)) as tmdb:
        tmdb.search("matrix", TitleType.MOVIE)

    assert seen[0].url.host == "api.themoviedb.org"
    assert seen[0].url.path.startswith("/3/")


@contextmanager
def open_tmdb_client(request: Request, session):
    gen = get_tmdb_client(request, session)
    try:
        yield next(gen)
    finally:
        gen.close()


def test_get_tmdb_client_uses_the_app_settings_base_url(settings, tmp_path):
    engine = create_db_engine(settings)
    run_migrations(engine)
    box = SecretBox(load_or_create_key(tmp_path / "keys"))
    with sessionmaker(bind=engine)() as session:
        SettingsStore(session, box).set("tmdb.api_key", "stored-key")

        app = FastAPI()
        app.state.settings = Settings(tmdb_base_url="http://fakes:8000/3/")
        app.state.secret_box = box

        request = Request({"type": "http", "method": "GET", "path": "/", "app": app})

        with open_tmdb_client(request, session) as tmdb:
            base = tmdb._client.base_url

    engine.dispose()

    assert base.host == "fakes"
    assert base.port == 8000
    assert base.path.rstrip("/") == "/3"
