"""Task 123h: RSS sync routes cardigann indexers by kind."""

from datetime import UTC, datetime

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.rss import rss_sync
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind

API_KEY = "task-123h-indexer-key-12345"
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
# Fake cardigann factory
# ----------------------------------------------------------------------


class FakeCardigann:
    def __init__(self):
        self.secrets = ["pk123"]
        self.last_categories = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def rss(self, categories=None):
        self.last_categories = categories
        return [
            ReleaseItem(
                guid="https://tracker.test/dl/1?passkey=pk123",
                title="Task 122e Movie 2024 1080p WEB-DL x264-GRP",
                size_bytes=2_000_000_000,
                seeders=10,
                peers=12,
                download_url="https://tracker.test/dl/1?passkey=pk123",
                magnet_url=None,
                published_at=None,
                info_url=None,
                flags=frozenset(),
            )
        ]


def make_cardigann_factory(adapter_or_exc):
    calls = []

    def factory(idx):
        calls.append(idx)
        if isinstance(adapter_or_exc, Exception):
            raise adapter_or_exc
        return adapter_or_exc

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


def seed_cardigann_indexer(db, **extra):
    idx = Indexer(
        name="c",
        kind="cardigann",
        definition_file="testdef",
        settings_encrypted="x",
        url="https://tracker.test/",
        categories=[2000],
        priority=1,
        enabled=True,
        **extra,
    )
    db.add(idx)
    db.flush()
    return idx


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------


def test_rss_sync_cardigann_indexer(client, session):
    """A supports_rss cardigann indexer is synced via the cardigann factory."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    adapter = FakeCardigann()
    factory = make_cardigann_factory(adapter)
    torznab_factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=factory,
        now=now,
    )

    assert result["indexers"] == 2
    assert factory._calls == [cardigann]
    assert adapter.last_categories == [2000]
    session.refresh(cardigann)
    assert cardigann.last_rss_at is not None
    release = session.query(Release).filter_by(indexer_id=cardigann.id).first()
    assert release is not None
    assert release.guid == "https://tracker.test/dl/1?passkey=***"


def test_rss_sync_cardigann_factory_error_recorded(client, session):
    """A factory-raised TorznabError is recorded; torznab indexer still syncs."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    torznab = seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    factory = make_cardigann_factory(
        TorznabError(TorznabErrorKind.DEFINITION, detail="bad")
    )
    torznab_factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=factory,
        now=now,
    )

    assert result["failed"] == 1
    session.refresh(cardigann)
    assert cardigann.consecutive_failures == 1
    assert torznab_factory._calls == [TORZNAB_BASE_URL]
    session.refresh(torznab)
    assert torznab.consecutive_failures == 0


def test_rss_sync_cardigann_not_supported_skipped(client, session):
    """A cardigann row with supports_rss=False is never called."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    seed_cardigann_indexer(session, supports_rss=False)
    session.commit()

    adapter = FakeCardigann()
    factory = make_cardigann_factory(adapter)
    torznab_factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=factory,
        now=now,
    )

    assert factory._calls == []
    assert result["indexers"] == 1


def test_rss_sync_no_cardigann_factory(client, session):
    """Without a cardigann_factory, cardigann rows are skipped (today's behaviour)."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    seed_cardigann_indexer(session)
    session.commit()

    torznab_factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=torznab_factory,
        now=now,
    )

    assert result["indexers"] == 1
    assert torznab_factory._calls == [TORZNAB_BASE_URL]


def test_rss_sync_cardigann_factory_reaches_auto_search(client, session, monkeypatch):
    """The cardigann factory is passed through to auto_search_title."""
    box = client.app.state.secret_box
    seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    seed_cardigann_indexer(session)
    session.commit()

    adapter = FakeCardigann()
    factory = make_cardigann_factory(adapter)
    torznab_factory = make_factory()
    now = datetime(2025, 1, 1, 12, 0, 0, tzinfo=UTC)

    calls = []

    def recorder(db, title_id, **kwargs):
        calls.append(kwargs)
        return "skipped"

    monkeypatch.setattr("all_togetharr.decisions.rss.auto_search_title", recorder)

    result = rss_sync(
        session,
        secret_box=box,
        torznab_factory=torznab_factory,
        cardigann_factory=factory,
        now=now,
    )

    assert result["indexers"] == 2
    assert calls, "auto_search_title was never called"
    assert any(kwargs.get("cardigann_factory") is factory for kwargs in calls)
