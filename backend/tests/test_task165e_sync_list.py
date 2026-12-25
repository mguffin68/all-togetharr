"""Task 165e — sync_list adds new import list items to the library."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

import all_togetharr.models  # noqa: F401
from all_togetharr.catalog.models import (
    RootFolder,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.import_lists.models import ImportList, ImportListItem
from all_togetharr.import_lists.sync import sync_list
from all_togetharr.metadata.tmdb import TitleDetails, TmdbError, TmdbErrorKind
from all_togetharr.platform.db import Base
from all_togetharr.platform.jobs.models import Job
from all_togetharr.requests.service import RequestDefaults


@pytest.fixture()
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(engine)
    return engine


@pytest.fixture()
def session(engine):
    maker = sessionmaker(engine)
    with maker() as session:
        yield session


@pytest.fixture()
def folder(session, tmp_path):
    folder = RootFolder(path=str(tmp_path))
    session.add(folder)
    session.commit()
    return folder


@pytest.fixture()
def profile(session):
    profile = QualityProfile(
        name="Any", qualities=[], cutoff="WEBDL-1080p", is_default=True
    )
    session.add(profile)
    session.commit()
    return profile


class FakeTmdb:
    def __init__(self):
        self.calls: list[tuple[int, TitleType]] = []
        self.failures: dict[int, TmdbErrorKind] = {}

    def details(self, tmdb_id: int, title_type: TitleType) -> TitleDetails:
        self.calls.append((tmdb_id, title_type))
        if tmdb_id in self.failures:
            raise TmdbError(self.failures[tmdb_id])
        return TitleDetails(
            tmdb_id=tmdb_id,
            type=title_type,
            name=f"Title {tmdb_id}",
            year=2020,
            overview="",
            poster_path=None,
            imdb_id=None,
            tvdb_id=None,
            runtime_minutes=None,
            seasons=[],
            release_dates=None,
        )


def make_list(session: Session, **overrides) -> ImportList:
    defaults = {"name": "Watchlist", "kind": "tmdb_list", "source": "8227"}
    defaults.update(overrides)
    lst = ImportList(**defaults)
    session.add(lst)
    session.commit()
    return lst


def titles(session: Session) -> list[Title]:
    return list(session.scalars(select(Title).order_by(Title.id)).all())


def items(session: Session) -> list[ImportListItem]:
    return list(session.scalars(select(ImportListItem).order_by(ImportListItem.id)).all())


def test_first_sync_adds_both(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

    added = sync_list(
        session, lst, [(603, TitleType.MOVIE), (1396, TitleType.SERIES)],
        tmdb=tmdb, now=now,
    )

    assert added == 2
    added_titles = titles(session)
    assert len(added_titles) == 2
    assert {t.tmdb_id for t in added_titles} == {603, 1396}
    for title in added_titles:
        assert title.status == TitleStatus.APPROVED
        assert title.root_folder_id == folder.id
    assert len(items(session)) == 2
    session.refresh(lst)
    assert lst.last_added == 2
    assert lst.last_error is None
    assert lst.last_synced_at == now
    assert session.scalar(select(func.count()).select_from(Job)) == 0


def test_second_sync_is_a_noop(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    pair = [(603, TitleType.MOVIE), (1396, TitleType.SERIES)]

    assert sync_list(session, lst, pair, tmdb=tmdb) == 2
    calls_after_first = len(tmdb.calls)

    assert sync_list(session, lst, pair, tmdb=tmdb) == 0
    assert len(titles(session)) == 2
    assert len(items(session)) == 2
    assert len(tmdb.calls) == calls_after_first


def test_deleted_title_is_not_readded(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    pair = [(603, TitleType.MOVIE), (1396, TitleType.SERIES)]
    sync_list(session, lst, pair, tmdb=tmdb)

    movie = session.scalar(select(Title).where(Title.tmdb_id == 603))
    session.delete(movie)
    session.commit()

    assert sync_list(session, lst, pair, tmdb=tmdb) == 0
    assert len(titles(session)) == 1


def test_existing_library_title_marked_seen(session, folder, profile):
    session.add(
        Title(tmdb_id=603, type=TitleType.MOVIE, name="Already here")
    )
    session.commit()
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()

    added = sync_list(session, lst, [(603, TitleType.MOVIE)], tmdb=tmdb)

    assert added == 0
    assert len(items(session)) == 1
    assert items(session)[0].tmdb_id == 603
    assert items(session)[0].type == "movie"
    assert tmdb.calls == []


def test_search_on_add_enqueues_jobs(session, folder, profile):
    lst = make_list(
        session, quality_profile_id=profile.id, search_on_add=True
    )
    tmdb = FakeTmdb()

    sync_list(
        session, lst, [(603, TitleType.MOVIE), (1396, TitleType.SERIES)],
        tmdb=tmdb,
    )

    movie_job = session.scalars(
        select(Job).where(Job.name == "auto_search_title")
    ).all()
    series_job = session.scalars(
        select(Job).where(Job.name == "auto_search_series")
    ).all()
    assert len(movie_job) == 1
    assert len(series_job) == 1
    movie = session.scalar(select(Title).where(Title.tmdb_id == 603))
    series = session.scalar(select(Title).where(Title.tmdb_id == 1396))
    assert movie_job[0].payload == {"title_id": movie.id}
    assert series_job[0].payload == {"title_id": series.id}
    assert movie_job[0].max_attempts == 3
    assert series_job[0].max_attempts == 3


def test_tmdb_error_stops_walk_and_records_error(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    tmdb.failures[1396] = TmdbErrorKind.RATE_LIMITED
    pair = [
        (603, TitleType.MOVIE),
        (1396, TitleType.SERIES),
        (1562, TitleType.SERIES),
    ]

    added = sync_list(session, lst, pair, tmdb=tmdb)

    assert added == 1
    session.refresh(lst)
    assert lst.last_error == "rate_limited"
    seen_pairs = {(i.tmdb_id, i.type) for i in items(session)}
    assert seen_pairs == {(603, "movie")}

    del tmdb.failures[1396]
    assert sync_list(session, lst, pair, tmdb=tmdb) == 2
    session.refresh(lst)
    assert lst.last_error is None
    assert len(titles(session)) == 3


def test_two_folders_need_defaults(session, tmp_path, profile):
    folder_a = RootFolder(path=str(tmp_path / "a"))
    folder_b = RootFolder(path=str(tmp_path / "b"))
    session.add_all([folder_a, folder_b])
    session.commit()
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()

    added = sync_list(
        session, lst, [(603, TitleType.MOVIE)], tmdb=tmdb, defaults=None
    )

    assert added == 0
    assert len(titles(session)) == 0
    session.refresh(lst)
    assert lst.last_error == "no_root_folder"

    defaults = RequestDefaults(
        movie_quality_profile_id=None,
        movie_root_folder_id=folder_b.id,
        series_quality_profile_id=None,
        series_root_folder_id=folder_b.id,
        series_monitor="all",
    )
    added = sync_list(
        session, lst, [(603, TitleType.MOVIE)], tmdb=tmdb, defaults=defaults
    )
    assert added == 1
    assert titles(session)[0].root_folder_id == folder_b.id
    session.refresh(lst)
    assert lst.last_error is None


def test_missing_list_root_folder_is_invalid_settings(session, folder, profile):
    lst = make_list(
        session, quality_profile_id=profile.id, movie_root_folder_id=999
    )
    tmdb = FakeTmdb()

    added = sync_list(session, lst, [(603, TitleType.MOVIE)], tmdb=tmdb)

    assert added == 0
    assert len(titles(session)) == 0
    assert len(items(session)) == 0
    session.refresh(lst)
    assert lst.last_error == "invalid_settings"


def test_cap_of_100_adds_per_sync(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    pair = [(i, TitleType.MOVIE) for i in range(1, 106)]

    added = sync_list(session, lst, pair, tmdb=tmdb)

    assert added == 100
    assert len(titles(session)) == 100
    assert len(items(session)) == 100

    added = sync_list(session, lst, pair, tmdb=tmdb)
    assert added == 5
    assert len(titles(session)) == 105


def test_duplicate_pair_added_once(session, folder, profile):
    lst = make_list(session, quality_profile_id=profile.id)
    tmdb = FakeTmdb()

    added = sync_list(
        session, lst, [(603, TitleType.MOVIE), (603, TitleType.MOVIE)],
        tmdb=tmdb,
    )

    assert added == 1
    assert len(titles(session)) == 1
    assert len(items(session)) == 1
    assert len(tmdb.calls) == 1