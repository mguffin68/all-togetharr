"""Task 123e: search_title routes Cardigann indexers by kind."""

from all_togetharr.catalog.models import Title, TitleStatus, TitleType
from all_togetharr.decisions.models import QualityProfile, Release
from all_togetharr.decisions.search import _clean_secrets, search_title
from all_togetharr.indexers.models import Indexer
from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.indexers.torznab import Caps, TorznabError, TorznabErrorKind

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
# Fake cardigann factory
# ----------------------------------------------------------------------


class FakeCardigann:
    def __init__(self):
        self.secrets = ["pk123"]
        self.kw = None

    def caps(self):
        return Caps(movie_search_params=frozenset({"q"}), categories=[2000])

    def search_movie(self, caps, **kw):
        self.kw = kw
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


class _CardigannCtx:
    def __init__(self, adapter):
        self.adapter = adapter

    def __enter__(self):
        return self.adapter

    def __exit__(self, *args):
        return False


def make_cardigann_factory(adapter_or_exc):
    calls = []

    def factory(idx):
        calls.append(idx)
        if isinstance(adapter_or_exc, Exception):
            raise adapter_or_exc
        return _CardigannCtx(adapter_or_exc)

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


def test_search_title_searches_cardigann_indexer(client, session):
    box = client.app.state.secret_box
    title = seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    adapter = FakeCardigann()
    cardigann_factory = make_cardigann_factory(adapter)
    factory = make_factory()

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )

    health = {h["id"]: h for h in result["indexers"]}
    assert cardigann.id in health
    assert health[cardigann.id]["ok"] is True
    assert health[cardigann.id]["result_count"] == 1

    rows = session.query(Release).filter_by(indexer_id=cardigann.id).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.guid == "https://tracker.test/dl/1?passkey=***"
    assert box.decrypt(row.download_url_encrypted) == "https://tracker.test/dl/1?passkey=pk123"

    assert adapter.kw["query"] == "Task 122e Movie 2024"
    assert adapter.kw["categories"] == [2000]


def test_search_title_cardigann_factory_error_recorded(client, session):
    box = client.app.state.secret_box
    title = seed_movie(session)
    seed_profile(session)
    torznab = seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session)
    session.commit()

    cardigann_factory = make_cardigann_factory(
        TorznabError(TorznabErrorKind.DEFINITION, detail="bad")
    )
    factory = make_factory()

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )

    health = {h["id"]: h for h in result["indexers"]}
    assert health[cardigann.id]["ok"] is False
    assert health[cardigann.id]["error_kind"] == "definition"
    assert health[torznab.id]["ok"] is True
    assert factory._calls == [TORZNAB_BASE_URL]

    session.refresh(cardigann)
    assert cardigann.consecutive_failures == 1


def test_search_title_skips_cardigann_without_search_support(client, session):
    box = client.app.state.secret_box
    title = seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
    cardigann = seed_cardigann_indexer(session, supports_search=False)
    session.commit()

    adapter = FakeCardigann()
    cardigann_factory = make_cardigann_factory(adapter)
    factory = make_factory()

    result = search_title(
        session,
        title,
        secret_box=box,
        torznab_factory=factory,
        cardigann_factory=cardigann_factory,
        refresh=True,
    )

    assert cardigann_factory._calls == []
    health_ids = [h["id"] for h in result["indexers"]]
    assert cardigann.id not in health_ids


def test_search_title_skips_cardigann_without_factory(client, session):
    box = client.app.state.secret_box
    title = seed_movie(session)
    seed_profile(session)
    seed_torznab_indexer(session, box)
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


def test_clean_secrets_accepts_list_and_skips_empty():
    assert _clean_secrets("a pk b", ["pk", ""]) == "a *** b"
    assert _clean_secrets("abc", "") == "abc"
    assert _clean_secrets("abc", []) == "abc"
    assert _clean_secrets(None, ["x"]) is None
