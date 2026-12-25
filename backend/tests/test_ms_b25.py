"""Stage 3 B25: Jellyfin favourites import lists pause while Silo is active."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import RootFolder, TitleType
from all_togetharr.decisions.models import QualityProfile
from all_togetharr.import_lists.models import ImportList
from all_togetharr.import_lists.sync import _ListError, fetch_items, run_list
from all_togetharr.media_server.models import MediaServer
from all_togetharr.metadata.tmdb import TitleDetails
from all_togetharr.platform.db import Base
from all_togetharr.platform.secrets import SecretBox, load_or_create_key

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture()
def session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 't.db'}")
    Base.metadata.create_all(engine)
    maker = sessionmaker(engine)
    with maker() as db:
        yield db
    engine.dispose()


@pytest.fixture()
def secret_box(tmp_path):
    return SecretBox(load_or_create_key(tmp_path / "keys"))


@pytest.fixture()
def folder(session, tmp_path):
    row = RootFolder(path=str(tmp_path))
    session.add(row)
    session.commit()
    return row


@pytest.fixture()
def profile(session):
    row = QualityProfile(name="Any", qualities=[], cutoff="WEBDL-1080p", is_default=True)
    session.add(row)
    session.commit()
    return row


class ExplodingBox:
    def decrypt(self, value):
        raise AssertionError("must not decrypt before the active check")


class FakeTmdb:
    def __init__(self):
        self.calls = []

    def list_items(self, list_id):
        self.calls.append(list_id)
        return []

    def details(self, tmdb_id, title_type):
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

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None


class FakeJellyfin:
    def __init__(self, favorites):
        self._favorites = favorites

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def favorite_tmdb_ids(self, user_id):
        return list(self._favorites)


def make_factory(record, favorites=None):
    def factory(base_url, key):
        record.append((base_url, key))
        return FakeJellyfin(favorites or [])

    return factory


def _add_server(session, kind, *, active, base_url="http://server.test", enabled=True):
    row = MediaServer(
        kind=kind,
        base_url=base_url,
        native_url="http://silo.test:8090" if kind == "silo" else None,
        api_key_encrypted="ciphertext-key",
        enabled=enabled,
        path_mappings=[],
        is_active=active,
    )
    session.add(row)
    session.commit()
    return row


def _set_active(session, kind):
    rows = session.query(MediaServer).all()
    for row in rows:
        row.is_active = False
    session.commit()
    active = next(row for row in rows if row.kind == kind)
    active.is_active = True
    session.commit()


def _make_list(session, **overrides):
    defaults = {
        "name": "Favourites",
        "kind": "jellyfin_favorites",
        "source": "user-1",
    }
    defaults.update(overrides)
    row = ImportList(**defaults)
    session.add(row)
    session.commit()
    return row


def test_jellyfin_active_fetches_favourites_with_key(session, secret_box):
    server = _add_server(
        session,
        "jellyfin",
        active=True,
        base_url="http://jellyfin.test:8096",
    )
    server.api_key_encrypted = secret_box.encrypt("KEY")
    session.commit()
    lst = _make_list(session)
    record = []
    factory = make_factory(record, [(603, TitleType.MOVIE)])
    tmdb = FakeTmdb()

    items = fetch_items(session, lst, tmdb=tmdb, secret_box=secret_box, jellyfin_factory=factory)

    assert items == [(603, TitleType.MOVIE)]
    assert record == [("http://jellyfin.test:8096", "KEY")]


def test_silo_active_raises_not_active_before_decrypt_or_contact(session):
    _add_server(session, "jellyfin", active=False, base_url="http://jellyfin.test")
    _add_server(session, "silo", active=True, base_url="http://silo-compat.test:8098")
    lst = _make_list(session)
    record = []
    factory = make_factory(record)

    with pytest.raises(_ListError) as excinfo:
        fetch_items(
            session,
            lst,
            tmdb=FakeTmdb(),
            secret_box=ExplodingBox(),
            jellyfin_factory=factory,
        )

    assert excinfo.value.kind == "jellyfin_not_active"
    assert record == []


def test_silo_active_with_lower_id_than_active_jellyfin_uses_active_only(session):
    # Inactive Jellyfin has the lower id; active Silo must win.
    jellyfin = _add_server(session, "jellyfin", active=False)
    silo = _add_server(session, "silo", active=False)
    assert jellyfin.id < silo.id
    _set_active(session, "silo")
    lst = _make_list(session)
    record = []

    with pytest.raises(_ListError) as excinfo:
        fetch_items(
            session,
            lst,
            tmdb=FakeTmdb(),
            secret_box=ExplodingBox(),
            jellyfin_factory=make_factory(record),
        )
    assert excinfo.value.kind == "jellyfin_not_active"
    assert record == []


def test_jellyfin_active_with_lower_id_than_inactive_silo_runs(session, secret_box):
    silo = _add_server(session, "silo", active=False)
    jellyfin = _add_server(session, "jellyfin", active=False)
    assert silo.id < jellyfin.id
    _set_active(session, "jellyfin")
    jellyfin.api_key_encrypted = secret_box.encrypt("KEY")
    session.commit()
    lst = _make_list(session)
    record = []
    factory = make_factory(record, [(7, TitleType.MOVIE)])

    items = fetch_items(
        session, lst, tmdb=FakeTmdb(), secret_box=secret_box, jellyfin_factory=factory
    )

    assert items == [(7, TitleType.MOVIE)]
    assert record == [("http://server.test", "KEY")]


def test_nothing_saved_is_not_configured_without_contact(session):
    lst = _make_list(session)
    record = []

    with pytest.raises(_ListError) as excinfo:
        fetch_items(
            session,
            lst,
            tmdb=FakeTmdb(),
            secret_box=ExplodingBox(),
            jellyfin_factory=make_factory(record),
        )

    assert excinfo.value.kind == "jellyfin_not_configured"
    assert record == []


def test_disabled_jellyfin_is_not_configured(session):
    _add_server(session, "jellyfin", active=True, enabled=False)
    lst = _make_list(session)
    record = []

    with pytest.raises(_ListError) as excinfo:
        fetch_items(
            session,
            lst,
            tmdb=FakeTmdb(),
            secret_box=ExplodingBox(),
            jellyfin_factory=make_factory(record),
        )

    assert excinfo.value.kind == "jellyfin_not_configured"
    assert record == []


def test_disabled_active_silo_is_not_active(session):
    _add_server(session, "silo", active=True, enabled=False)
    lst = _make_list(session)
    record = []

    with pytest.raises(_ListError) as excinfo:
        fetch_items(
            session,
            lst,
            tmdb=FakeTmdb(),
            secret_box=ExplodingBox(),
            jellyfin_factory=make_factory(record),
        )

    assert excinfo.value.kind == "jellyfin_not_active"
    assert record == []


def test_run_list_paused_while_silo_active_stays_due_and_resumes(
    session, folder, profile, secret_box
):
    jellyfin = _add_server(session, "jellyfin", active=False)
    _add_server(session, "silo", active=False)
    _set_active(session, "silo")
    jellyfin.api_key_encrypted = secret_box.encrypt("KEY")
    session.commit()
    lst = _make_list(session, quality_profile_id=profile.id)
    last_synced = NOW - timedelta(hours=36)
    lst.last_synced_at = last_synced
    lst.last_added = 4
    session.commit()
    record = []
    tmdb = FakeTmdb()

    added = run_list(
        session,
        lst,
        tmdb=tmdb,
        secret_box=ExplodingBox(),
        jellyfin_factory=make_factory(record),
        now=NOW,
    )

    assert added == 0
    assert record == []
    session.refresh(lst)
    assert lst.last_error == "jellyfin_not_active"
    assert lst.last_synced_at == last_synced
    assert lst.last_added == 4

    # Switch back: the list is still due and syncs, clearing the paused state.
    _set_active(session, "jellyfin")
    factory = make_factory(record, [(603, TitleType.MOVIE)])
    added = run_list(
        session,
        lst,
        tmdb=tmdb,
        secret_box=secret_box,
        jellyfin_factory=factory,
        now=NOW + timedelta(minutes=1),
    )

    assert added == 1
    assert record == [("http://server.test", "KEY")]
    session.refresh(lst)
    assert lst.last_error is None
    assert lst.last_added == 1
