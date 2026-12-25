"""Task 122c: Indexer model matches the 0042_indexer_kind migration."""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.migrations import run_migrations


@pytest.fixture
def session(settings):
    engine = create_db_engine(settings)
    run_migrations(engine)
    with sessionmaker(bind=engine)() as db_session:
        yield db_session
    engine.dispose()


def test_torznab_indexer_round_trip(session):
    indexer = Indexer(name="t", base_url="http://t", api_key_encrypted="k", categories=[2000])
    session.add(indexer)
    session.commit()

    stored = session.query(Indexer).filter_by(name="t").one()
    assert stored.kind == "torznab"
    assert stored.protocol == "torrent"
    assert stored.supports_search is True
    assert stored.supports_rss is True
    assert stored.request_delay_seconds == 0.0


def test_cardigann_indexer_round_trip(session):
    indexer = Indexer(
        name="c",
        kind="cardigann",
        definition_file="1337x",
        definition_version="11",
        settings_encrypted="enc",
        url="https://1337x.to/",
        privacy="public",
        request_delay_seconds=2.0,
        categories=[2000],
    )
    session.add(indexer)
    session.commit()

    stored = session.query(Indexer).filter_by(name="c").one()
    assert stored.kind == "cardigann"
    assert stored.definition_file == "1337x"
    assert stored.definition_version == "11"
    assert stored.settings_encrypted == "enc"
    assert stored.url == "https://1337x.to/"
    assert stored.privacy == "public"
    assert stored.request_delay_seconds == 2.0
    assert stored.base_url is None
    assert stored.protocol == "torrent"
    assert stored.supports_search is True
    assert stored.supports_rss is True


def test_cardigann_without_settings_raises_integrity_error(session):
    indexer = Indexer(
        name="no-settings",
        kind="cardigann",
        definition_file="1337x",
        url="https://1337x.to/",
        categories=[2000],
    )
    session.add(indexer)
    with pytest.raises(IntegrityError):
        session.flush()


def test_duplicate_cardigann_definition_url_raises_integrity_error(session):
    first = Indexer(
        name="first",
        kind="cardigann",
        definition_file="1337x",
        settings_encrypted="enc",
        url="https://1337x.to/",
        categories=[2000],
    )
    session.add(first)
    session.commit()

    second = Indexer(
        name="second",
        kind="cardigann",
        definition_file="1337x",
        settings_encrypted="enc",
        url="https://1337x.to/",
        categories=[2000],
    )
    session.add(second)
    with pytest.raises(IntegrityError):
        session.flush()
