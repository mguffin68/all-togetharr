"""Task 122e: RSS sync and interactive search skip non-Torznab (cardigann) indexers."""

from datetime import UTC, datetime

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.decisions.search import search_title
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.torznab import Caps

API_KEY = "task-122e-indexer-key-12345"
TORZNAB_BASE_URL = "https://rss.example.com/api"


# ----------------------------------------------------------------------
# Fake torznab factory
# ----------------------------------------------------------------------


class FakeTorznab:
    def __init__(self, base_url, api_key):
        self.base_url = base_url
        self.api_key = api_key

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def caps(self):
        return Caps(movie_search_params=frozenset(["q", "imdbid", "tmdbid"]), categories=[2000])

    def search_movie(self, caps, **kwargs):
        return []

    def rss(self, categories=None):
        return []


def make_factory():
    calls = []

    def factory(base_url, api_key):
        calls.append(base_url)
        return FakeTorznab(base_url, api_key)

    factory._calls = calls
    return factory


# ----------------------------------------------------------------------
# Seed helpers
# ----------------------------------------------------------------------


def seed_movie(db, name="Task 122e Movie", year=2024, **extra):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=6001,
        name=name,
        year=year,
        status=TitleStatus.APPROVED,
        monitored=True,
        **extra,
    )
    db.add(title)
    db.flush()
    return title


def seed_profile(db):
    if db.query(QualityProfile).filter_by(is_default=True).first() is not None:
        return
    profile = QualityProfile(
        name="Task 122e HD",
        qualities=["WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    return profile


def seed_torznab_indexer(db, box):
    idx = Indexer(
        name="TorznabIdx",
        base_url=TORZNAB_BASE_URL,
        api_key_encrypted=box.encrypt(API_KEY),
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_cardigann_indexer(db):
    idx = Indexer(
        name="c",
        kind="cardigann",
        definition_file="testdef",
        settings_encrypted="x",
        url="https://tracker.test/",
        categories=[2000],
        priority=1,
        enabled=True,
    )
    db.add(idx)
    db.flush()
    return idx


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


def test_rss_sync_skips_cardigann_indexer(client, session):
    """RSS sync ignores cardigann rows: no exception, factory only called
    with the torznab base_url, cardigann row stays at 0 failures."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    torznab = seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=factory,
        now=now,
    )

    assert result["indexers"] == 1
    assert factory._calls == [TORZNAB_BASE_URL]
    session.refresh(cardigann)
    assert cardigann.consecutive_failures == 0
    assert torznab.consecutive_failures == 0


def test_search_title_skips_cardigann_indexer(client, session):
    """Interactive search ignores cardigann rows: no exception, factory only
    called with the torznab base_url, cardigann row absent from health list."""
    box = client.app.state.secret_box
    title = seed_movie(session)
    seed_profile(session)
    torznab = seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    factory = make_factory()

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=factory,
        refresh=True,
    )

    assert factory._calls == [TORZNAB_BASE_URL]
    health_ids = [h["id"] for h in result["indexers"]]
    assert cardigann.id not in health_ids
    assert torznab.id in health_ids
    session.refresh(cardigann)
    assert cardigann.consecutive_failures == 0
