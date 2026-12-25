"""Task 122a: indexer settings definitions."""

import pytest
from sqlalchemy.orm import sessionmaker

from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox, load_or_create_key
from all_togetharr.platform.settings_store import DEFINITIONS, Setting, SettingsStore


@pytest.fixture
def box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


@pytest.fixture
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture
def session(engine):
    with sessionmaker(bind=engine)() as db_session:
        yield db_session


@pytest.fixture
def store(session, box):
    return SettingsStore(session, box)


def test_defaults_on_empty_store(store):
    assert store.get("indexers.flaresolverr_url") is None
    assert store.get("indexers.definitions_branch") == "master"
    assert store.get("indexers.definitions_version") == "11"
    assert store.get("indexers.definitions_update_hours") == 24
    assert store.get("indexers.proxy_url") is None


def test_definitions_update_hours_round_trip_and_type_check(store):
    store.set("indexers.definitions_update_hours", 6)
    assert store.get("indexers.definitions_update_hours") == 6

    with pytest.raises(ValueError):
        store.set("indexers.definitions_update_hours", "6")


def test_proxy_url_is_encrypted_at_rest(store, session):
    store.set("indexers.proxy_url", "socks5://u:pw@p.test:1080")

    assert store.get("indexers.proxy_url") == "socks5://u:pw@p.test:1080"

    raw = session.get(Setting, "indexers.proxy_url").value
    assert "pw@p.test" not in raw


def test_flaresolverr_url_round_trip_and_raw_value_visible(store, session):
    store.set("indexers.flaresolverr_url", "http://fs.test:8191")

    assert store.get("indexers.flaresolverr_url") == "http://fs.test:8191"

    raw = session.get(Setting, "indexers.flaresolverr_url").value
    assert "fs.test" in raw


def test_definitions_metadata(store):
    assert DEFINITIONS["indexers.proxy_url"].secret is True

    for key in (
        "indexers.flaresolverr_url",
        "indexers.definitions_branch",
        "indexers.definitions_version",
        "indexers.definitions_update_hours",
        "indexers.proxy_url",
    ):
        assert DEFINITIONS[key].internal is False
