"""Task 123f: auto-search passes cardigann_factory through to search_title."""

from datetime import datetime

from all_togetharr.catalog.models import (
    Episode,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.auto import auto_search_title
from all_togetharr.decisions.auto_series import auto_search_scope
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.downloads.models import (
    DownloadClient as DownloadClientModel,
)
from all_togetharr.indexers.models import Indexer

API_KEY = "auto-search-indexer-key-12345"


def seed_movie(db, name="Auto Hero", year=2024, status=TitleStatus.APPROVED,
               monitored=True, tmdb_id=5000):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        year=year,
        status=status,
        monitored=monitored,
    )
    db.add(title)
    db.flush()
    return title


def seed_series(db, name="Test Series", tmdb_id=6000, monitored=True,
                status=TitleStatus.SEARCHING):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name=name,
        monitored=monitored,
        status=status,
    )
    db.add(title)
    db.flush()
    return title


def seed_season(db, title, season_number, episodes):
    season = Season(season_number=season_number)
    for i, ep_data in enumerate(episodes, 1):
        ep = Episode(
            season_number=season_number,
            episode_number=ep_data.get("episode_number", i),
            air_date=ep_data["air_date"],
            monitored=ep_data.get("monitored", True),
        )
        season.episodes.append(ep)
    title.seasons.append(season)
    db.flush()


def seed_profile(db, title=None):
    profile = QualityProfile(
        name="Auto HD",
        qualities=["WEBDL-2160p", "WEBDL-1080p"],
        cutoff="WEBDL-1080p",
        is_default=True,
    )
    db.add(profile)
    db.flush()
    if title is not None:
        title.quality_profile_id = profile.id
    return profile


def seed_indexer(db, box, name="AutoIdx", enabled=True):
    idx = Indexer(
        name=name,
        base_url="https://auto.example.com/api",
        api_key_encrypted=box.encrypt(API_KEY),
        categories=[2000],
        priority=25,
        enabled=enabled,
    )
    db.add(idx)
    db.flush()
    return idx


def seed_client_config(db, box):
    c = DownloadClientModel(
        kind="qbittorrent",
        base_url="https://qb.example.com",
        username="qbuser",
        password_encrypted=box.encrypt("qbpass"),
        category="movies",
        enabled=True,
    )
    db.add(c)
    db.flush()


class Recorder:
    def __init__(self):
        self.kwargs = None

    def __call__(self, *args, **kwargs):
        self.kwargs = kwargs
        return {}


def test_auto_search_title_passes_cardigann_factory(client, session, monkeypatch):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    recorder = Recorder()
    monkeypatch.setattr("all_togetharr.decisions.auto.search_title", recorder)

    def tf(base_url, api_key):
        return None
    cf = object()
    auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=tf,
        cardigann_factory=cf,
    )

    assert recorder.kwargs is not None
    assert recorder.kwargs["cardigann_factory"] is cf


def test_auto_search_title_defaults_cardigann_factory_to_none(client, session, monkeypatch):
    title = seed_movie(session)
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    recorder = Recorder()
    monkeypatch.setattr("all_togetharr.decisions.auto.search_title", recorder)

    def tf(base_url, api_key):
        return None
    auto_search_title(
        session,
        title.id,
        secret_box=box,
        torznab_factory=tf,
    )

    assert recorder.kwargs is not None
    assert recorder.kwargs["cardigann_factory"] is None


def test_auto_search_scope_passes_cardigann_factory(client, session, monkeypatch):
    title = seed_series(session)
    seed_season(
        session, title, 1,
        [{"episode_number": 1, "air_date": datetime(2024, 1, 1)}],
    )
    seed_profile(session, title)
    box = client.app.state.secret_box
    seed_indexer(session, box)
    seed_client_config(session, box)
    session.commit()

    recorder = Recorder()
    monkeypatch.setattr("all_togetharr.decisions.auto_series.search_title", recorder)

    def tf(base_url, api_key):
        return None
    cf = object()
    auto_search_scope(
        session,
        title.id,
        1,
        None,
        secret_box=box,
        torznab_factory=tf,
        cardigann_factory=cf,
    )

    assert recorder.kwargs is not None
    assert recorder.kwargs["cardigann_factory"] is cf
