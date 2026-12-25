"""Task 165f — fetch a list's items and sync every due list."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import all_togetharr.models  # noqa: F401
from all_togetharr.catalog.models import RootFolder, Title, TitleType
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.import_lists.models import ImportList
from all_togetharr.import_lists.sync import run_list, sync_due_lists
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import TitleDetails, TmdbError, TmdbErrorKind
from all_togetharr.platform.db import Base
from all_togetharr.platform.secrets import SecretBox, load_or_create_key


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


@pytest.fixture()
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


class FakeTmdb:
    def __init__(self):
        self.calls: list[int] = []
        self.results: dict[int, list[tuple[int, TitleType]]] = {}
        self.failures: dict[int, TmdbErrorKind] = {}
        self.raises: dict[int, Exception] = {}

    def list_items(self, list_id: int) -> list[tuple[int, TitleType]]:
        self.calls.append(list_id)
        if list_id in self.raises:
            raise self.raises[list_id]
        if list_id in self.failures:
            raise TmdbError(self.failures[list_id])
        return list(self.results.get(list_id, []))

    def details(self, tmdb_id: int, title_type: TitleType) -> TitleDetails:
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

    def __enter__(self) -> "FakeTmdb":
        return self

    def __exit__(self, *args: object) -> None:
        return None


class FakeJellyfin:
    def __init__(self, favorites, error):
        self._favorites = favorites
        self._error = error

    def __enter__(self) -> "FakeJellyfin":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def favorite_tmdb_ids(self, user_id: str) -> list[tuple[int, TitleType]]:
        if self._error is not None:
            raise self._error
        return list(self._favorites)


def make_jellyfin_factory(record, favorites=None, error=None):
    def factory(base_url, key):
        record.append((base_url, key))
        return FakeJellyfin(favorites, error)

    return factory


def make_list(session: Session, **overrides) -> ImportList:
    defaults = {"name": "Watchlist", "kind": "tmdb_list", "source": "8227"}
    defaults.update(overrides)
    lst = ImportList(**defaults)
    session.add(lst)
    session.commit()
    return lst


def make_server(session: Session, secret_box: SecretBox, *, enabled=True):
    server = MediaServer(
        base_url="http://jf.test",
        api_key_encrypted=secret_box.encrypt("KEY"),
        enabled=enabled,
    )
    session.add(server)
    session.commit()
    return server


def test_run_list_tmdb_list_fetches_and_adds(session, folder, profile, secret_box):
    lst = make_list(session, quality_profile_id=profile.id, source="8227")
    tmdb = FakeTmdb()
    tmdb.results[8227] = [(603, TitleType.MOVIE)]
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

    added = run_list(session, lst, tmdb=tmdb, secret_box=secret_box, now=now)

    assert added == 1
    assert tmdb.calls == [8227]
    session.refresh(lst)
    assert lst.last_error is None
    assert lst.last_added == 1
    assert lst.last_synced_at == now
    assert session.scalar(select(Title.tmdb_id).where(Title.tmdb_id == 603)) == 603


@pytest.mark.parametrize(
    "source", ["abc", "8227/../x", "+8227", "8_227", "1234567890123"]
)
def test_run_list_invalid_source(session, folder, profile, secret_box, source):
    lst = make_list(session, quality_profile_id=profile.id, source=source)
    tmdb = FakeTmdb()

    added = run_list(session, lst, tmdb=tmdb, secret_box=secret_box)

    assert added == 0
    assert tmdb.calls == []
    session.refresh(lst)
    assert lst.last_error == "invalid_source"
    assert lst.last_added == 0


def test_run_list_tmdb_error_records_kind(session, folder, profile, secret_box):
    lst = make_list(session, quality_profile_id=profile.id, source="8227")
    tmdb = FakeTmdb()
    tmdb.failures[8227] = TmdbErrorKind.NOT_FOUND
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)

    added = run_list(session, lst, tmdb=tmdb, secret_box=secret_box, now=now)

    assert added == 0
    session.refresh(lst)
    assert lst.last_error == "not_found"
    assert lst.last_synced_at == now
    assert lst.last_added == 0


def test_jellyfin_favorites_added_with_decrypted_key(
    session, folder, profile, secret_box
):
    make_server(session, secret_box)
    lst = make_list(
        session,
        name="Favourites",
        kind="jellyfin_favorites",
        source="user-1",
        quality_profile_id=profile.id,
    )
    tmdb = FakeTmdb()
    record: list[tuple[str, str]] = []
    factory = make_jellyfin_factory(record, favorites=[(603, TitleType.MOVIE)])

    added = run_list(
        session, lst, tmdb=tmdb, secret_box=secret_box, jellyfin_factory=factory
    )

    assert added == 1
    assert record == [("http://jf.test", "KEY")]
    session.refresh(lst)
    assert lst.last_error is None
    assert lst.last_added == 1
    assert session.scalar(select(Title.tmdb_id).where(Title.tmdb_id == 603)) == 603


def test_jellyfin_without_server_row(session, folder, profile, secret_box):
    lst = make_list(
        session,
        name="Favourites",
        kind="jellyfin_favorites",
        source="user-1",
        quality_profile_id=profile.id,
    )
    tmdb = FakeTmdb()
    record: list[tuple[str, str]] = []
    factory = make_jellyfin_factory(record)

    added = run_list(
        session, lst, tmdb=tmdb, secret_box=secret_box, jellyfin_factory=factory
    )

    assert added == 0
    assert record == []
    session.refresh(lst)
    assert lst.last_error == "jellyfin_not_configured"


def test_jellyfin_disabled_server(session, folder, profile, secret_box):
    make_server(session, secret_box, enabled=False)
    lst = make_list(
        session,
        name="Favourites",
        kind="jellyfin_favorites",
        source="user-1",
        quality_profile_id=profile.id,
    )
    tmdb = FakeTmdb()
    record: list[tuple[str, str]] = []
    factory = make_jellyfin_factory(record)

    added = run_list(
        session, lst, tmdb=tmdb, secret_box=secret_box, jellyfin_factory=factory
    )

    assert added == 0
    assert record == []
    session.refresh(lst)
    assert lst.last_error == "jellyfin_not_configured"


def test_jellyfin_error_records_kind(session, folder, profile, secret_box):
    make_server(session, secret_box)
    lst = make_list(
        session,
        name="Favourites",
        kind="jellyfin_favorites",
        source="user-1",
        quality_profile_id=profile.id,
    )
    tmdb = FakeTmdb()
    record: list[tuple[str, str]] = []
    factory = make_jellyfin_factory(
        record, error=JellyfinError("unauthorized")
    )

    added = run_list(
        session, lst, tmdb=tmdb, secret_box=secret_box, jellyfin_factory=factory
    )

    assert added == 0
    session.refresh(lst)
    assert lst.last_error == "jellyfin_unauthorized"


def test_sync_due_lists_only_runs_due_enabled_lists(
    session, folder, profile, secret_box
):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    make_list(session, name="A", source="1", quality_profile_id=profile.id)
    list_b = make_list(
        session,
        name="B",
        source="2",
        quality_profile_id=profile.id,
        last_synced_at=now - timedelta(hours=1),
    )
    make_list(
        session,
        name="C",
        source="3",
        quality_profile_id=profile.id,
        enabled=False,
    )
    tmdb = FakeTmdb()
    tmdb.results[1] = [(603, TitleType.MOVIE)]

    result = sync_due_lists(
        session,
        secret_box=secret_box,
        tmdb_factory=lambda: tmdb,
        now=now,
    )

    assert result == {"due": 1, "synced": 1, "added": 1}
    assert tmdb.calls == [1]
    session.refresh(list_b)
    assert list_b.last_synced_at == now - timedelta(hours=1)
    assert list_b.last_error is None

    list_b.last_synced_at = now - timedelta(hours=13)
    session.commit()
    tmdb.results[2] = [(1396, TitleType.SERIES)]

    result = sync_due_lists(
        session,
        secret_box=secret_box,
        tmdb_factory=lambda: tmdb,
        now=now,
    )

    assert result == {"due": 1, "synced": 1, "added": 1}
    assert tmdb.calls == [1, 2]
    session.refresh(list_b)
    assert list_b.last_synced_at == now
    assert list_b.last_error is None


def test_sync_due_lists_nothing_due(session, folder, profile, secret_box):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    make_list(
        session,
        name="A",
        source="1",
        quality_profile_id=profile.id,
        last_synced_at=now - timedelta(hours=1),
    )

    def factory():
        raise AssertionError("tmdb_factory must not be called")

    result = sync_due_lists(
        session, secret_box=secret_box, tmdb_factory=factory, now=now
    )

    assert result == {"due": 0, "synced": 0, "added": 0}


def test_sync_due_lists_tmdb_factory_error(session, folder, profile, secret_box):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    list_a = make_list(session, name="A", source="1", quality_profile_id=profile.id)
    list_b = make_list(session, name="B", source="2", quality_profile_id=profile.id)

    def factory():
        raise TmdbError(TmdbErrorKind.NOT_CONFIGURED)

    result = sync_due_lists(
        session, secret_box=secret_box, tmdb_factory=factory, now=now
    )

    assert result == {"due": 2, "synced": 0, "added": 0}
    session.refresh(list_a)
    session.refresh(list_b)
    assert list_a.last_error == "not_configured"
    assert list_b.last_error == "not_configured"
    assert list_a.last_synced_at is None
    assert list_b.last_synced_at is None


def test_sync_due_lists_one_failure_does_not_stop_others(
    session, folder, profile, secret_box
):
    now = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    list_a = make_list(session, name="A", source="1", quality_profile_id=profile.id)
    list_b = make_list(session, name="B", source="2", quality_profile_id=profile.id)
    tmdb = FakeTmdb()
    tmdb.raises[1] = RuntimeError("boom")
    tmdb.results[2] = [(1396, TitleType.SERIES)]

    result = sync_due_lists(
        session,
        secret_box=secret_box,
        tmdb_factory=lambda: tmdb,
        now=now,
    )

    assert result == {"due": 2, "synced": 1, "added": 1}
    session.refresh(list_a)
    assert list_a.last_error == "internal"
    assert list_a.last_synced_at == now
    session.refresh(list_b)
    assert list_b.last_error is None
    assert list_b.last_synced_at == now
    assert list_b.last_added == 1