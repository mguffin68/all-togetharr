"""Stage 3 B10: Silo matching and personal watched marks."""

import logging
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from all_togetharr.catalog.models import (
    Episode,
    MediaFile,
    Season,
    Title,
    TitleStatus,
    TitleType,
)
from all_togetharr.media_server import silo_sync
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.silo_sync import (
    ServerChangedError,
    collect_matches,
    fetch_played,
    linked_accounts,
    match_library,
)
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'silo_sync.db'}")
    run_migrations(engine)
    factory = sessionmaker(bind=engine)
    session = factory()
    yield session
    session.close()
    engine.dispose()


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


def _movie(db, *, tmdb_id, name, imdb_id=None):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        name=name,
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    return title


def _series(db, *, tmdb_id, name, tvdb_id=None, imdb_id=None):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        tvdb_id=tvdb_id,
        imdb_id=imdb_id,
        name=name,
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    db.add(Season(title_id=title.id, season_number=0))
    db.add(Season(title_id=title.id, season_number=1))
    db.add(Season(title_id=title.id, season_number=2))
    db.flush()
    return title


def _episode(db, series, *, season, number):
    episode = Episode(
        title_id=series.id,
        season_number=season,
        episode_number=number,
        name=f"S{season}E{number}",
    )
    db.add(episode)
    db.flush()
    return episode


def _file(db, title, path, *, item_id=None):
    media_file = MediaFile(
        title_id=title.id,
        path=path,
        size=100,
        jellyfin_item_id=item_id,
    )
    db.add(media_file)
    db.flush()
    return media_file


def _item(n, **kw):
    base = {
        "id": f"{n:032x}",
        "tmdb_id": None,
        "tvdb_id": None,
        "imdb_id": None,
    }
    base.update(kw)
    return base


def _episode_item(n, *, series_id, season, episode, **kw):
    base = _item(n, series_id=series_id, season=season, episode=episode, **kw)
    return base


def _add_user(
    db,
    name,
    *,
    silo_user_id=None,
    silo_token=None,
    jellyfin_user_id=None,
    jellyfin_token=None,
    role=Role.REQUESTER,
):
    user = User(
        name=name,
        name_key=name.strip().casefold(),
        role=role,
        auth_source=AuthSource.SILO if silo_user_id else AuthSource.JELLYFIN,
        password_hash=None if silo_user_id else "hash",
        silo_user_id=silo_user_id,
        silo_token_encrypted=silo_token,
        jellyfin_user_id=jellyfin_user_id,
        jellyfin_token_encrypted=jellyfin_token,
    )
    db.add(user)
    db.flush()
    return user


class FakeUserClient:
    def __init__(self, token, played, errors=None):
        self.token = token
        self.played = played
        self.errors = errors or {}
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def played_item_ids(self, user_id):
        self.calls.append((self.token, user_id))
        error = self.errors.get(self.token)
        if error is not None:
            raise error
        return set(self.played.get(self.token, set()))


def test_movie_matches_tmdb_and_imdb_only_without_tmdb(db_session):
    by_tmdb = _movie(db_session, tmdb_id=10, name="By TMDB", imdb_id="tt0000010")
    by_imdb = _movie(db_session, tmdb_id=20, name="By IMDb", imdb_id="tt0000020")
    no_ids = _movie(db_session, tmdb_id=30, name="No IDs")
    f_tmdb = _file(db_session, by_tmdb, "/movies/a.mkv")
    f_imdb = _file(db_session, by_imdb, "/movies/b.mkv")
    f_none = _file(db_session, no_ids, "/movies/c.mkv")
    db_session.commit()

    movies = [
        _item(1, tmdb_id=10, imdb_id="tt0000020"),
        _item(2, tmdb_id=None, imdb_id="tt0000020"),
        _item(3, tmdb_id=999, imdb_id="tt0000020"),
        _item(4),
    ]
    item_ids, series_ids = match_library(db_session, movies, [], [])

    assert item_ids == {
        f_tmdb.id: "00000000000000000000000000000001",
        f_imdb.id: "00000000000000000000000000000002",
        f_none.id: None,
    }
    assert series_ids == {}
    db_session.expire_all()
    assert db_session.get(MediaFile, f_tmdb.id).jellyfin_item_id is None


def test_series_matches_tmdb_then_tvdb_then_imdb(db_session):
    by_tmdb = _series(db_session, tmdb_id=100, name="Tmdb Show", tvdb_id=7001, imdb_id="tt0000100")
    by_tvdb = _series(db_session, tmdb_id=200, name="Tvdb Show", tvdb_id=7002)
    by_imdb = _series(db_session, tmdb_id=300, name="Imdb Show", imdb_id="tt0000300")
    no_ids = _series(db_session, tmdb_id=400, name="No IDs")
    ep = _episode(db_session, by_tmdb, season=1, number=1)
    f1 = _file(db_session, by_tmdb, "/tv/a.mkv")
    f2 = _file(db_session, by_tvdb, "/tv/b.mkv")
    f3 = _file(db_session, by_imdb, "/tv/c.mkv")
    f4 = _file(db_session, no_ids, "/tv/d.mkv")
    f1b = _file(db_session, by_tmdb, "/tv/a2.mkv")
    ep.file_id = f1.id
    ep2 = _episode(db_session, by_tvdb, season=1, number=1)
    ep2.file_id = f2.id
    ep3 = _episode(db_session, by_imdb, season=1, number=1)
    ep3.file_id = f3.id
    ep4 = _episode(db_session, no_ids, season=1, number=1)
    ep4.file_id = f4.id
    db_session.commit()

    series_items = [
        _item(10, tmdb_id=100, tvdb_id=999, imdb_id="tt9999999"),
        _item(11, tmdb_id=999, tvdb_id=7002),
        _item(12, tmdb_id=None, tvdb_id=None, imdb_id="TT0000300"),
        _item(13),
    ]
    episodes = [
        _episode_item(21, series_id="0000000000000000000000000000000a", season=1, episode=1),
        _episode_item(22, series_id="0000000000000000000000000000000b", season=1, episode=1),
        _episode_item(23, series_id="0000000000000000000000000000000c", season=1, episode=1),
        _episode_item(24, series_id="0000000000000000000000000000000d", season=1, episode=1),
    ]
    item_ids, series_ids = match_library(db_session, [], series_items, episodes)

    assert item_ids == {
        f1.id: "00000000000000000000000000000015",
        f1b.id: None,
        f2.id: "00000000000000000000000000000016",
        f3.id: "00000000000000000000000000000017",
        f4.id: None,
    }
    assert series_ids == {
        by_tmdb.id: "0000000000000000000000000000000a",
        by_tvdb.id: "0000000000000000000000000000000b",
        by_imdb.id: "0000000000000000000000000000000c",
    }


def test_wrong_series_or_season_never_matches_and_specials_do(db_session):
    series = _series(db_session, tmdb_id=500, name="Show")
    other = _series(db_session, tmdb_id=501, name="Other")
    special = _episode(db_session, series, season=0, number=1)
    normal = _episode(db_session, series, season=1, number=1)
    other_ep = _episode(db_session, other, season=1, number=1)
    special.file_id = _file(db_session, series, "/tv/special.mkv").id
    normal.file_id = _file(db_session, series, "/tv/normal.mkv").id
    other_ep.file_id = _file(db_session, other, "/tv/other.mkv").id
    db_session.commit()

    # Series item 0x65 has a TMDB id that matches no local series, so its
    # episodes must not fall back to local series "Other".
    series_items = [
        _item(100, tmdb_id=500),
        _item(101, tmdb_id=999),
    ]
    episodes = [
        _episode_item(200, series_id="00000000000000000000000000000064", season=0, episode=1),
        _episode_item(201, series_id="00000000000000000000000000000064", season=1, episode=1),
        _episode_item(202, series_id="00000000000000000000000000000064", season=2, episode=1),
        _episode_item(203, series_id="00000000000000000000000000000065", season=1, episode=1),
        _episode_item(204, series_id="000000000000000000000000000000ff", season=1, episode=1),
    ]
    item_ids, series_ids = match_library(db_session, [], series_items, episodes)

    assert item_ids == {
        special.file_id: "000000000000000000000000000000c8",
        normal.file_id: "000000000000000000000000000000c9",
        other_ep.file_id: None,
    }
    assert series_ids == {
        series.id: "00000000000000000000000000000064",
    }


def test_multi_episode_file_takes_lowest_matching_episode(db_session):
    series = _series(db_session, tmdb_id=600, name="Show")
    ep2 = _episode(db_session, series, season=1, number=2)
    ep5 = _episode(db_session, series, season=1, number=5)
    media_file = _file(db_session, series, "/tv/s01e02e05.mkv")
    ep2.file_id = media_file.id
    ep5.file_id = media_file.id
    solo = _episode(db_session, series, season=1, number=9)
    solo.file_id = _file(db_session, series, "/tv/s01e09.mkv").id
    db_session.commit()

    series_items = [_item(1000, tmdb_id=600)]
    episodes = [
        _episode_item(2005, series_id="000000000000000000000000000003e8", season=1, episode=5),
        _episode_item(2002, series_id="000000000000000000000000000003e8", season=1, episode=2),
    ]
    item_ids, _ = match_library(db_session, [], series_items, episodes)

    assert item_ids[media_file.id] == "000000000000000000000000000007d2"
    assert item_ids[solo.file_id] is None


def test_series_ids_only_for_matched_series_with_a_file(db_session):
    with_file = _series(db_session, tmdb_id=700, name="With File")
    without_file = _series(db_session, tmdb_id=701, name="No File")
    ep = _episode(db_session, with_file, season=1, number=1)
    ep.file_id = _file(db_session, with_file, "/tv/with.mkv").id
    db_session.commit()

    series_items = [
        _item(1, tmdb_id=700),
        _item(2, tmdb_id=701),
    ]
    episodes = [_episode_item(3, series_id="00000000000000000000000000000001", season=1, episode=1)]
    _, series_ids = match_library(db_session, [], series_items, episodes)

    assert series_ids == {with_file.id: "00000000000000000000000000000001"}
    assert without_file.id not in series_ids


def test_duplicate_silo_claims_choose_lowest_id_and_log_only_count(db_session, caplog):
    movie = _movie(db_session, tmdb_id=800, name="Secret Movie Title")
    movie_file = _file(db_session, movie, "/movies/secret.mkv")
    series = _series(db_session, tmdb_id=801, name="Secret Series Title")
    episode = _episode(db_session, series, season=1, number=1)
    episode_file = _file(db_session, series, "/tv/secret.mkv")
    episode.file_id = episode_file.id
    db_session.commit()

    movies = [
        _item(0xBB, tmdb_id=800),
        _item(0xAA, tmdb_id=800),
    ]
    series_items = [_item(0xDD, tmdb_id=801)]
    episodes = [
        _episode_item(0x11, series_id="000000000000000000000000000000dd", season=1, episode=1),
        _episode_item(0x10, series_id="000000000000000000000000000000dd", season=1, episode=1),
    ]
    with caplog.at_level(logging.WARNING):
        item_ids, _ = match_library(db_session, movies, series_items, episodes)

    assert item_ids[movie_file.id] == f"{0xAA:032x}"
    assert item_ids[episode_file.id] == f"{0x10:032x}"

    reversed_items, _ = match_library(
        db_session, list(reversed(movies)), series_items, list(reversed(episodes))
    )
    assert reversed_items == item_ids

    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "2 duplicate" in messages
    assert "Secret Movie Title" not in messages
    assert "Secret Series Title" not in messages
    assert f"{0xAA:032x}" not in messages
    assert "000000000000000000000000000000bb" not in messages


def test_watched_marks_use_personal_tokens_and_skip_bad_ones(db_session, secret_box):
    config = SimpleNamespace(
        kind="silo",
        base_url="http://silo.test:8098",
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    _add_user(
        db_session,
        "Alice",
        silo_user_id="shared-id",
        silo_token=secret_box.encrypt("token-alice"),
        jellyfin_user_id="shared-id",
        jellyfin_token=secret_box.encrypt("jellyfin-alice"),
    )
    _add_user(
        db_session,
        "Bob",
        silo_user_id="bob-silo",
        silo_token=secret_box.encrypt("token-bob"),
    )
    _add_user(
        db_session,
        "Broken Token",
        silo_user_id="broken-silo",
        silo_token="not-decryptable",
    )
    _add_user(
        db_session,
        "Rejected",
        silo_user_id="rejected-silo",
        silo_token=secret_box.encrypt("token-rejected"),
    )
    _add_user(
        db_session,
        "Jellyfin Only",
        jellyfin_user_id="jelly-only",
        jellyfin_token=secret_box.encrypt("token-jelly"),
    )
    db_session.commit()

    clients = []

    def factory(url, token):
        client = FakeUserClient(
            token,
            {
                "token-alice": {"item-a", "item-b"},
                "token-bob": {"item-b"},
                "token-rejected": set(),
            },
            errors={"token-rejected": JellyfinError("unauthorized")},
        )
        client.url = url
        clients.append(client)
        return client

    played, names = fetch_played(
        db_session,
        config,
        linked_accounts(db_session),
        secret_box=secret_box,
        client_factory=factory,
    )

    assert played == {
        "shared-id": {"item-a", "item-b"},
        "bob-silo": {"item-b"},
    }
    assert names == {"shared-id": "Alice", "bob-silo": "Bob"}
    called_tokens = [client.token for client in clients]
    assert sorted(called_tokens) == ["token-alice", "token-bob", "token-rejected"]
    assert "jellyfin-alice" not in called_tokens
    assert "token-jelly" not in called_tokens
    assert all(client.url == config.base_url for client in clients)
    assert all(client.token != "admin-key-ciphertext" for client in clients)
    assert all(user_id != "jelly-only" for client in clients for _token, user_id in client.calls)


def test_fetch_played_other_error_stops_and_writes_nothing(db_session, secret_box):
    config = SimpleNamespace(
        kind="silo",
        base_url="http://silo.test:8098",
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    you = _add_user(
        db_session,
        "You",
        silo_user_id="you-silo",
        silo_token=secret_box.encrypt("token-you"),
    )
    db_session.commit()

    def factory(url, token):
        return FakeUserClient(
            token,
            {},
            errors={"token-you": JellyfinError("unreachable")},
        )

    with pytest.raises(JellyfinError, match="unreachable"):
        fetch_played(
            db_session,
            config,
            linked_accounts(db_session),
            secret_box=secret_box,
            client_factory=factory,
        )

    db_session.expire_all()
    stored = db_session.get(User, you.id)
    assert stored.silo_token_encrypted is not None


def test_fetch_played_never_reads_jellyfin_columns(db_session, secret_box):
    config = SimpleNamespace(
        kind="silo",
        base_url="http://silo.test:8098",
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    _add_user(
        db_session,
        "Person",
        silo_user_id="silo-person",
        silo_token=secret_box.encrypt("token-person"),
        jellyfin_user_id="jelly-person",
        jellyfin_token="bad-jellyfin-ciphertext",
    )
    db_session.commit()

    statements = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        played, names = fetch_played(
            db_session,
            config,
            linked_accounts(db_session),
            secret_box=secret_box,
            client_factory=lambda url, token: FakeUserClient(token, {"token-person": {"item-1"}}),
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture)

    assert played == {"silo-person": {"item-1"}}
    assert names == {"silo-person": "Person"}
    assert all("jellyfin" not in statement.lower() for statement in statements)


def test_collect_matches_returns_apply_matches_arguments_without_writes(db_session, secret_box):
    config = SimpleNamespace(
        kind="silo",
        base_url="http://silo.test:8098",
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    movie = _movie(db_session, tmdb_id=900, name="Film")
    movie_file = _file(db_session, movie, "/movies/film.mkv", item_id="stale")
    _add_user(
        db_session,
        "Person",
        silo_user_id="person-silo",
        silo_token=secret_box.encrypt("token-person"),
    )
    db_session.commit()

    class FakeAdminClient:
        def list_movies(self):
            return [_item(1, tmdb_id=900)]

        def list_series(self):
            return []

        def list_episodes(self):
            return []

    captured = {}

    def recording_factory(url, token):
        captured["url"] = url
        captured["token"] = token
        return FakeUserClient(token, {"token-person": {"00000000000000000000000000000001"}})

    item_ids, series_ids, played, names = collect_matches(
        db_session,
        config,
        secret_box=secret_box,
        admin_client=FakeAdminClient(),
        client_factory=recording_factory,
    )

    assert item_ids == {movie_file.id: "00000000000000000000000000000001"}
    assert series_ids == {}
    assert played == {"person-silo": {"00000000000000000000000000000001"}}
    assert names == {"person-silo": "Person"}
    assert captured == {
        "url": config.base_url,
        "token": "token-person",
    }
    db_session.expire_all()
    assert db_session.get(MediaFile, movie_file.id).jellyfin_item_id == "stale"
    assert db_session.query(Title).filter_by(id=movie.id).one().watched_by == []


def test_collect_matches_uses_snapshot_token_when_address_and_token_change_during_list_movies(
    db_session, secret_box
):
    old_url = "http://silo.test:8098"
    new_url = "http://silo.test:9999"
    server = MediaServerModel(
        kind="silo",
        base_url=old_url,
        api_key_encrypted="admin-key-ciphertext",
        enabled=True,
        is_active=True,
        native_url="http://silo.test:8090",
    )
    db_session.add(server)
    db_session.flush()
    config = SimpleNamespace(
        id=server.id,
        kind="silo",
        base_url=old_url,
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    user = _add_user(
        db_session,
        "Person",
        silo_user_id="person-silo",
        silo_token=secret_box.encrypt("token-old"),
    )
    db_session.commit()

    class ChangingAdminClient:
        def list_movies(self):
            # An admin re-points the server and rotates the person's token
            # while the slow library request is in flight.
            db_session.get(MediaServerModel, server.id).base_url = new_url
            db_session.get(User, user.id).silo_token_encrypted = secret_box.encrypt(
                "token-new"
            )
            db_session.commit()
            return []

        def list_series(self):
            return []

        def list_episodes(self):
            return []

    calls = []

    def recording_factory(url, token):
        calls.append((url, token))
        return FakeUserClient(
            token, {"token-old": {"item-old"}, "token-new": {"item-new"}}
        )

    _item_ids, _series_ids, played, names = collect_matches(
        db_session,
        config,
        secret_box=secret_box,
        admin_client=ChangingAdminClient(),
        client_factory=recording_factory,
    )

    assert played == {"person-silo": {"item-old"}}
    assert names == {"person-silo": "Person"}
    assert calls == [(old_url, "token-old")]
    assert (new_url, "token-new") not in calls
    assert all(token != "token-new" for _url, token in calls)


def test_collect_matches_aborts_without_requests_when_address_changes_before_accounts(
    db_session, secret_box, monkeypatch
):
    old_url = "http://silo.test:8098"
    new_url = "http://silo.test:9999"
    server = MediaServerModel(
        kind="silo",
        base_url=old_url,
        api_key_encrypted="admin-key-ciphertext",
        enabled=True,
        is_active=True,
        native_url="http://silo.test:8090",
    )
    db_session.add(server)
    db_session.flush()
    config = SimpleNamespace(
        id=server.id,
        kind="silo",
        base_url=old_url,
        native_url="http://silo.test:8090",
        api_key_encrypted="admin-key-ciphertext",
    )
    movie = _movie(db_session, tmdb_id=900, name="Film")
    movie_file = _file(db_session, movie, "/movies/film.mkv", item_id="stale")
    _add_user(
        db_session,
        "Person",
        silo_user_id="person-silo",
        silo_token=secret_box.encrypt("token-person"),
    )
    db_session.commit()

    real_linked_accounts = silo_sync.linked_accounts

    def changing_linked_accounts(db):
        rows = real_linked_accounts(db)
        # The address changes after the accounts are read but before any
        # Silo request; the re-read must catch it.
        db.get(MediaServerModel, server.id).base_url = new_url
        db.commit()
        return rows

    monkeypatch.setattr(silo_sync, "linked_accounts", changing_linked_accounts)

    admin_calls = []

    class RecordingAdminClient:
        def list_movies(self):
            admin_calls.append("list_movies")
            return []

        def list_series(self):
            admin_calls.append("list_series")
            return []

        def list_episodes(self):
            admin_calls.append("list_episodes")
            return []

    factory_calls = []

    def recording_factory(url, token):
        factory_calls.append((url, token))
        return FakeUserClient(token, {})

    with pytest.raises(ServerChangedError):
        collect_matches(
            db_session,
            config,
            secret_box=secret_box,
            admin_client=RecordingAdminClient(),
            client_factory=recording_factory,
        )

    assert admin_calls == []
    assert factory_calls == []
    db_session.expire_all()
    assert db_session.get(MediaFile, movie_file.id).jellyfin_item_id == "stale"
