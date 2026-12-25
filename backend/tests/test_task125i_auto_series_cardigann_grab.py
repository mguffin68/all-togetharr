"""Task 125i: series auto-search passes cardigann_factory through to grab_release."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import Episode, Season, Title, TitleStatus, TitleType
from all_togetharr.decisions.auto_series import auto_search_scope
from all_togetharr.decisions.models import Release
from all_togetharr.downloads.fetch import FetchedRelease
from all_togetharr.downloads.models import Download
from all_togetharr.downloads.models import DownloadClient as DownloadClientModel
from all_togetharr.indexers.models import Indexer
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

DOWNLOAD_URL = "https://t.test/download?pass=secret&torrent=1"


@pytest.fixture()
def db_session(tmp_path: Path):
    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(Fernet.generate_key())


@pytest.fixture()
def cardigann_indexer(db_session, secret_box):
    idx = Indexer(
        name="CardigannIndexer",
        kind="cardigann",
        definition_file="x",
        url="https://t.test/",
        settings_encrypted=secret_box.encrypt("{}"),
        base_url=None,
        api_key_encrypted=None,
        categories=[2000],
        priority=25,
        enabled=True,
    )
    db_session.add(idx)
    db_session.commit()
    db_session.refresh(idx)
    return idx


@pytest.fixture()
def client_config(db_session, secret_box):
    client = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=secret_box.encrypt("qbpass"),
        category="series",
        enabled=True,
    )
    db_session.add(client)
    db_session.commit()
    db_session.refresh(client)
    return client


@pytest.fixture()
def series_title(db_session):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=1396,
        name="Breaking Bad",
        year=2008,
        series_type="standard",
        status=TitleStatus.SEARCHING,
        monitored=True,
    )
    db_session.add(title)
    db_session.flush()
    season = Season(season_number=1)
    season.episodes.append(
        Episode(
            season_number=1,
            episode_number=1,
            air_date=datetime(2008, 1, 20),
            monitored=True,
        )
    )
    title.seasons.append(season)
    db_session.commit()
    db_session.refresh(title)
    return title


class FakeClient:
    def __init__(self, added):
        self.added = added

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def ensure_category(self, name):
        pass

    def add(self, request):
        self.added.append(request)


class FakeCardigann:
    """Context-manager cardigann adapter that returns a .torrent payload."""

    def __init__(self):
        self.urls = []
        self.indexers = []

    def __call__(self, indexer):
        self.indexers.append(indexer)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def download(self, url):
        self.urls.append(url)
        return FetchedRelease(torrent_bytes=b"d4:infode")


def test_auto_series_grabs_cardigann_torrent(db_session, secret_box,
                                             cardigann_indexer, client_config,
                                             series_title):
    ep_id = db_session.query(Episode.id).filter(
        Episode.title_id == series_title.id
    ).first()[0]

    release = Release(
        title_id=series_title.id,
        indexer_id=cardigann_indexer.id,
        indexer_name=cardigann_indexer.name,
        guid="http://example.com/cardigann-series-guid",
        name="Breaking.Bad.S01E01.1080p.WEB-DL.x264",
        size_bytes=1_000_000_000,
        seeders=10,
        download_url_encrypted=secret_box.encrypt(DOWNLOAD_URL),
        magnet_url=None,
        accepted=True,
        rejections=[],
        flags=[],
        quality="Web-DL-1080p",
        episode_ids=[ep_id],
        season_pack=False,
    )
    db_session.add(release)
    db_session.commit()
    db_session.refresh(release)

    added = []

    def client_factory(u, k, p):
        return FakeClient(added)

    cardigann_factory = FakeCardigann()

    def torznab_factory(base_url, api_key):
        raise AssertionError("search must not run with recheck=True")

    outcome = auto_search_scope(
        db_session,
        series_title.id,
        1,
        1,
        secret_box=secret_box,
        torznab_factory=torznab_factory,
        cardigann_factory=cardigann_factory,
        client_factory=client_factory,
        recheck=True,
        now=datetime(2025, 1, 1, tzinfo=UTC),
    )

    assert outcome == "grabbed"
    downloads = db_session.query(Download).all()
    assert len(downloads) == 1
    assert downloads[0].release_guid == release.guid
    assert cardigann_factory.indexers == [cardigann_indexer]
    assert cardigann_factory.urls == [DOWNLOAD_URL]
    assert len(added) == 1
    assert added[0].torrent_bytes == b"d4:infode"
    assert added[0].magnet is None
