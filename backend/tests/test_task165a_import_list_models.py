"""Task 165a — ImportList and ImportListItem model constraints and defaults."""

import pytest
from sqlalchemy import create_engine, exc
from sqlalchemy.orm import Session

import all_togetharr.models  # noqa: F401
from all_togetharr.import_lists.models import ImportList, ImportListItem
from all_togetharr.platform.db import Base


@pytest.fixture()
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


def make_list(**overrides) -> ImportList:
    defaults = {"name": "Watchlist", "kind": "tmdb_list", "source": "8227"}
    defaults.update(overrides)
    return ImportList(**defaults)


def test_defaults_after_flush(session):
    lst = make_list()
    session.add(lst)
    session.flush()
    assert lst.id is not None
    assert lst.enabled is True
    assert lst.monitor == "all"
    assert lst.minimum_availability == "released"
    assert lst.search_on_add is False
    assert lst.sync_interval_hours == 12
    assert lst.last_added == 0
    assert lst.last_synced_at is None
    assert lst.last_error is None
    assert lst.quality_profile_id is None
    assert lst.movie_root_folder_id is None
    assert lst.series_root_folder_id is None
    assert lst.created_at.tzinfo is not None


def test_duplicate_name_rejected(session):
    session.add(make_list(name="Watchlist"))
    session.flush()
    session.add(make_list(name="Watchlist"))
    with pytest.raises(exc.IntegrityError):
        session.flush()


def test_bad_kind_rejected(session):
    session.add(make_list(kind="trakt"))
    with pytest.raises(exc.IntegrityError):
        session.flush()


@pytest.mark.parametrize("interval", [0, 169])
def test_interval_out_of_range_rejected(session, interval):
    session.add(make_list(sync_interval_hours=interval))
    with pytest.raises(exc.IntegrityError):
        session.flush()


@pytest.mark.parametrize("interval", [1, 168])
def test_interval_bounds_accepted(session, interval):
    session.add(make_list(sync_interval_hours=interval))
    session.flush()


def test_item_unique_per_list_tmdb_and_type(session):
    lst = make_list()
    other = make_list(name="Other")
    session.add_all([lst, other])
    session.flush()
    movie = ImportListItem(list_id=lst.id, tmdb_id=603, type="movie")
    session.add(movie)
    # Commit so the duplicate's IntegrityError cannot roll back these rows.
    session.commit()
    assert session.get(ImportListItem, movie.id) is not None
    # Same tmdb_id, same type, same list -> rejected.
    session.add(ImportListItem(list_id=lst.id, tmdb_id=603, type="movie"))
    with pytest.raises(exc.IntegrityError):
        session.flush()
    session.rollback()
    # The committed movie row must have survived the rollback.
    assert session.get(ImportListItem, movie.id) is not None
    # Same tmdb_id with a different type on the same list -> accepted.
    session.add(ImportListItem(list_id=lst.id, tmdb_id=603, type="series"))
    # Same tmdb_id and type on another list -> accepted.
    session.add(ImportListItem(list_id=other.id, tmdb_id=603, type="movie"))
    session.flush()
    assert session.query(ImportListItem).count() == 3


def test_removing_item_from_collection_deletes_row(session):
    lst = make_list()
    session.add(lst)
    session.flush()
    kept = ImportListItem(list_id=lst.id, tmdb_id=603, type="movie")
    dropped = ImportListItem(list_id=lst.id, tmdb_id=155, type="movie")
    session.add_all([kept, dropped])
    session.commit()
    lst.items.remove(dropped)
    session.commit()
    assert session.get(ImportListItem, dropped.id) is None
    assert session.get(ImportListItem, kept.id) is not None
    assert session.query(ImportListItem).count() == 1


def test_deleting_list_removes_items(session):
    lst = make_list()
    session.add(lst)
    session.flush()
    session.add(ImportListItem(list_id=lst.id, tmdb_id=603, type="movie"))
    session.add(ImportListItem(list_id=lst.id, tmdb_id=155, type="movie"))
    session.flush()
    assert session.query(ImportListItem).count() == 2
    session.delete(lst)
    session.commit()
    assert session.query(ImportListItem).count() == 0


def test_tables_registered():
    assert "import_lists" in Base.metadata.tables
    assert "import_list_items" in Base.metadata.tables