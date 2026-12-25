"""Stage 3 B11: sync uses Silo matching and guards against active-server races."""

import httpx
import pytest
from sqlalchemy import select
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
from all_togetharr.media_server import sync as sync_mod
from all_togetharr.media_server.jellyfin import JellyfinClient, JellyfinError
from all_togetharr.media_server.models import MediaServer
from all_togetharr.media_server.service import activate, get_media_server_config
from all_togetharr.platform.auth.models import AuthSource, Role, User
from all_togetharr.platform.db import create_db_engine
from all_togetharr.platform.jobs.models import Job
from all_togetharr.platform.migrations import run_migrations
from all_togetharr.platform.secrets import SecretBox

API_KEY = "admin-api-key-abcde"
JELLYFIN_URL = "http://jellyfin.test:8096"
SILO_URL = "http://silo.test:8098"
SILO_NATIVE_URL = "http://silo.test:8090"
ALICE_TOKEN = "token-alice"
BOB_TOKEN = "token-bob"
MOVIE_ITEM = "000000000000000000000000000000a1"
SERIES_ITEM = "000000000000000000000000000000b1"
EPISODE_ITEM = "000000000000000000000000000000c1"
PLAIN_USER_1 = "11111111111111111111111111111111"
PLAIN_USER_2 = "22222222222222222222222222222222"


@pytest.fixture()
def engine(settings):
    db_engine = create_db_engine(settings)
    run_migrations(db_engine)
    yield db_engine
    db_engine.dispose()


@pytest.fixture()
def session_factory(engine):
    return sessionmaker(bind=engine)


@pytest.fixture()
def secret_box():
    return SecretBox(__import__("cryptography.fernet").fernet.Fernet.generate_key())


def _add_server(
    db,
    secret_box,
    kind,
    *,
    active,
    base_url=None,
    native_url=None,
    api_key=API_KEY,
    enabled=True,
):
    if base_url is None:
        base_url = JELLYFIN_URL if kind == "jellyfin" else SILO_URL
    if kind == "silo":
        native_url = native_url or SILO_NATIVE_URL
    server = MediaServer(
        kind=kind,
        base_url=base_url,
        native_url=native_url,
        api_key_encrypted=secret_box.encrypt(api_key),
        enabled=enabled,
        path_mappings=[],
        is_active=active,
    )
    db.add(server)
    db.flush()
    return server


def _add_user(
    db,
    name,
    *,
    role=Role.REQUESTER,
    password_hash=None,
    silo_user_id=None,
    silo_token=None,
    jellyfin_user_id=None,
    jellyfin_token=None,
):
    user = User(
        name=name,
        name_key=name.strip().casefold(),
        role=role,
        auth_source=AuthSource.LOCAL if password_hash else AuthSource.SILO,
        password_hash=password_hash,
        silo_user_id=silo_user_id,
        silo_token_encrypted=silo_token,
        jellyfin_user_id=jellyfin_user_id,
        jellyfin_token_encrypted=jellyfin_token,
    )
    db.add(user)
    db.flush()
    return user


def _add_admin(db):
    return _add_user(db, "Admin", role=Role.ADMIN, password_hash="hash-admin")


def _movie(db, *, tmdb_id=100, name="Film"):
    title = Title(
        type=TitleType.MOVIE,
        tmdb_id=tmdb_id,
        name=name,
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    media_file = MediaFile(title_id=title.id, path="/movies/film.mkv", size=100)
    db.add(media_file)
    db.commit()
    return title, media_file


def _series_with_episode(db, *, tmdb_id=200):
    title = Title(
        type=TitleType.SERIES,
        tmdb_id=tmdb_id,
        name="Show",
        status=TitleStatus.AVAILABLE,
    )
    db.add(title)
    db.flush()
    db.add(Season(title_id=title.id, season_number=1))
    db.flush()
    media_file = MediaFile(title_id=title.id, path="/tv/show.mkv", size=100)
    db.add(media_file)
    db.flush()
    episode = Episode(
        title_id=title.id,
        season_number=1,
        episode_number=1,
        name="Episode 1",
        file_id=media_file.id,
    )
    db.add(episode)
    db.commit()
    return title, episode, media_file


def _switch(session_factory, kind):
    with session_factory() as other:
        activate(other, kind, [])
        other.commit()


class FakeSiloClient:
    def __init__(self, token, *, on_list_movies=None, fail_played=None, fail_list_series=None):
        self.token = token
        self.on_list_movies = on_list_movies
        self.fail_played = fail_played or {}
        self.fail_list_series = fail_list_series
        self.played_calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def list_movies(self):
        if self.on_list_movies is not None:
            callback = self.on_list_movies
            self.on_list_movies = None
            callback()
        return [
            {
                "id": MOVIE_ITEM,
                "tmdb_id": 100,
                "tvdb_id": None,
                "imdb_id": None,
            }
        ]

    def list_series(self):
        if self.fail_list_series is not None:
            raise self.fail_list_series
        return [
            {
                "id": SERIES_ITEM,
                "tmdb_id": 200,
                "tvdb_id": None,
                "imdb_id": None,
            }
        ]

    def list_episodes(self):
        return [
            {
                "id": EPISODE_ITEM,
                "tmdb_id": None,
                "tvdb_id": None,
                "imdb_id": None,
                "series_id": SERIES_ITEM,
                "season": 1,
                "episode": 1,
            }
        ]

    def played_item_ids(self, user_id):
        self.played_calls.append((self.token, user_id))
        error = self.fail_played.get(self.token)
        if error is not None:
            raise error
        if self.token == ALICE_TOKEN:
            return {MOVIE_ITEM, EPISODE_ITEM}
        return {MOVIE_ITEM}


def test_silo_sync_matches_items_and_uses_personal_tokens(session_factory, secret_box):
    with session_factory() as db:
        _add_server(db, secret_box, "silo", active=True)
        _add_admin(db)
        alice = _add_user(
            db,
            "Alice",
            silo_user_id=PLAIN_USER_1,
            silo_token=secret_box.encrypt(ALICE_TOKEN),
        )
        bob = _add_user(
            db,
            "Bob",
            silo_user_id=PLAIN_USER_2,
            silo_token=secret_box.encrypt(BOB_TOKEN),
            jellyfin_user_id="jelly-id-ignored",
            jellyfin_token=secret_box.encrypt("jelly-token-ignored"),
        )
        movie, movie_file = _movie(db)
        series, episode, episode_file = _series_with_episode(db)
        movie_id, movie_file_id = movie.id, movie_file.id
        series_id, episode_id, episode_file_id = series.id, episode.id, episode_file.id
        alice_id, bob_id = alice.id, bob.id

    clients = []

    def factory(url, token):
        client = FakeSiloClient(token)
        client.url = url
        clients.append(client)
        return client

    with session_factory() as db:
        result = sync_mod.sync_media_server(
            db,
            secret_box=secret_box,
            client_factory=factory,
        )

    assert result == {"matched": 2, "unmatched": 0, "users": 2, "episodes": 1}
    assert all(client.url == SILO_URL for client in clients)
    assert sorted(client.token for client in clients) == sorted([API_KEY, ALICE_TOKEN, BOB_TOKEN])
    for client in clients:
        if client.token == API_KEY:
            assert client.played_calls == []
        else:
            assert all(token != API_KEY for token, _uid in client.played_calls)

    with session_factory() as db:
        stored_movie = db.get(Title, movie_id)
        assert stored_movie.jellyfin_item_id is None
        assert stored_movie.watched_by == ["Alice", "Bob"]
        assert db.get(MediaFile, movie_file_id).jellyfin_item_id == MOVIE_ITEM
        stored_series = db.get(Title, series_id)
        assert stored_series.jellyfin_item_id == SERIES_ITEM
        assert stored_series.watched_by == ["Alice"]
        stored_episode = db.get(Episode, episode_id)
        assert stored_episode.watched_by == ["Alice"]
        assert db.get(MediaFile, episode_file_id).jellyfin_item_id == EPISODE_ITEM
        server = get_media_server_config(db)
        assert server.kind == "silo"
        assert server.last_success_at is not None
        assert server.last_error_kind is None
        assert db.get(User, alice_id).silo_token_encrypted is not None
        assert db.get(User, bob_id).silo_token_encrypted is not None


def test_silo_sync_outage_stops_before_clearing_marks(session_factory, secret_box):
    with session_factory() as db:
        _add_server(db, secret_box, "silo", active=True)
        _add_admin(db)
        _add_user(
            db,
            "Alice",
            silo_user_id=PLAIN_USER_1,
            silo_token=secret_box.encrypt(ALICE_TOKEN),
        )
        movie, movie_file = _movie(db)
        movie.jellyfin_item_id = "old-movie"
        movie.watched_by = ["Old"]
        movie_file.jellyfin_item_id = "old-file"
        db.commit()
        movie_id, file_id = movie.id, movie_file.id

    def factory(url, token):
        return FakeSiloClient(
            token,
            fail_played={ALICE_TOKEN: JellyfinError("unreachable")},
        )

    with session_factory() as db:
        with pytest.raises(JellyfinError, match="unreachable"):
            sync_mod.sync_media_server(db, secret_box=secret_box, client_factory=factory)

    with session_factory() as db:
        db.expire_all()
        movie = db.get(Title, movie_id)
        assert movie.jellyfin_item_id == "old-movie"
        assert movie.watched_by == ["Old"]
        assert db.get(MediaFile, file_id).jellyfin_item_id == "old-file"
        server = db.get(MediaServer, 1)
        assert server.last_error_kind == "unreachable"
        assert server.consecutive_failures == 1
        assert server.last_success_at is None
        assert db.query(Job).count() == 0


@pytest.mark.parametrize(
    "start_kind,new_kind",
    [("jellyfin", "silo"), ("silo", "jellyfin")],
)
def test_switch_mid_requests_writes_nothing_in_either_direction(
    session_factory, secret_box, start_kind, new_kind
):
    with session_factory() as db:
        _add_server(db, secret_box, start_kind, active=True)
        _add_server(db, secret_box, new_kind, active=False)
        _add_admin(db)
        movie, movie_file = _movie(db)
        movie_id, file_id = movie.id, movie_file.id

    switched = {"done": False}

    def switch_once():
        if not switched["done"]:
            switched["done"] = True
            _switch(session_factory, new_kind)

    if start_kind == "jellyfin":
        movie_id_plain = "0123456789abcdef0123456789abcdef"

        def transport_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/Items":
                if req.url.params["IncludeItemTypes"] == "Movie":
                    items = [{"Id": movie_id_plain, "Path": "/movies/film.mkv"}]
                else:
                    items = []
                return httpx.Response(
                    200,
                    json={"Items": items, "TotalRecordCount": len(items)},
                )
            if req.url.path == "/Users":
                switch_once()
                return httpx.Response(200, json=[{"Id": "u" * 32, "Name": "Person"}])
            if req.url.path == f"/Users/{'u' * 32}/Items":
                return httpx.Response(
                    200,
                    json={"Items": [{"Id": movie_id_plain}], "TotalRecordCount": 1},
                )
            return httpx.Response(404)

        def factory(url, key):
            return JellyfinClient(url, key, transport=httpx.MockTransport(transport_handler))

    else:

        def factory(url, token):
            return FakeSiloClient(token, on_list_movies=switch_once)

    with session_factory() as db:
        result = sync_mod.sync_media_server(db, secret_box=secret_box, client_factory=factory)

    assert result == {"skipped": True}
    assert switched["done"]
    with session_factory() as db:
        db.expire_all()
        server = get_media_server_config(db)
        assert server.kind == new_kind
        movie = db.get(Title, movie_id)
        assert movie.jellyfin_item_id is None
        assert movie.watched_by == []
        assert db.get(MediaFile, file_id).jellyfin_item_id is None
        old_server = db.scalar(select(MediaServer).where(MediaServer.kind == start_kind))
        assert old_server.last_success_at is None
        assert old_server.last_error_kind is None
        assert old_server.consecutive_failures == 0
        assert db.query(Job).filter_by(name="jellyfin_sync").count() == 1


@pytest.mark.parametrize(
    "start_kind,new_kind",
    [("jellyfin", "silo"), ("silo", "jellyfin")],
)
def test_failure_while_switch_happens_records_against_used_server(
    session_factory, secret_box, start_kind, new_kind
):
    with session_factory() as db:
        _add_server(db, secret_box, start_kind, active=True)
        _add_server(db, secret_box, new_kind, active=False)
        _add_admin(db)
        db.commit()

    switched = {"done": False}

    def switch_once():
        if not switched["done"]:
            switched["done"] = True
            _switch(session_factory, new_kind)

    if start_kind == "jellyfin":

        def transport_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/Items":
                switch_once()
                return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
            if req.url.path == "/Users":
                return httpx.Response(500)
            return httpx.Response(404)

        def factory(url, key):
            return JellyfinClient(url, key, transport=httpx.MockTransport(transport_handler))

    else:

        def factory(url, token):
            return FakeSiloClient(
                token,
                on_list_movies=switch_once,
                fail_list_series=JellyfinError("unreachable"),
            )

    with session_factory() as db:
        with pytest.raises(JellyfinError, match="unreachable"):
            sync_mod.sync_media_server(db, secret_box=secret_box, client_factory=factory)

    assert switched["done"]
    with session_factory() as db:
        db.expire_all()
        active = get_media_server_config(db)
        assert active.kind == new_kind
        assert active.last_error_kind is None
        assert active.consecutive_failures == 0
        used = db.scalar(select(MediaServer).where(MediaServer.kind == start_kind))
        assert used.last_error_kind == "unreachable"
        assert used.consecutive_failures == 1


@pytest.mark.parametrize("change", ["address", "disabled"])
def test_same_kind_edit_mid_requests_skips_without_writing(session_factory, secret_box, change):
    with session_factory() as db:
        server = _add_server(db, secret_box, "silo", active=True)
        _add_admin(db)
        movie, movie_file = _movie(db)
        movie_id, file_id = movie.id, movie_file.id
        server_id = server.id

    def edit_server():
        with session_factory() as other:
            row = other.get(MediaServer, server_id)
            if change == "address":
                row.base_url = "http://other-silo.test:8098"
            else:
                row.enabled = False
            other.commit()

    def factory(url, token):
        return FakeSiloClient(token, on_list_movies=edit_server)

    with session_factory() as db:
        result = sync_mod.sync_media_server(db, secret_box=secret_box, client_factory=factory)

    assert result == {"skipped": True}
    with session_factory() as db:
        db.expire_all()
        assert db.get(MediaServer, server_id).last_success_at is None
        movie = db.get(Title, movie_id)
        assert movie.jellyfin_item_id is None
        assert movie.watched_by == []
        assert db.get(MediaFile, file_id).jellyfin_item_id is None


def test_silo_sync_uses_build_client_for_admin_when_no_factory(
    session_factory, secret_box, monkeypatch
):
    with session_factory() as db:
        _add_server(db, secret_box, "silo", active=True)
        _add_admin(db)
        movie, movie_file = _movie(db)
        movie_id, file_id = movie.id, movie_file.id

    requests = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        if req.url.path == "/Items":
            return httpx.Response(200, json={"Items": [], "TotalRecordCount": 0})
        return httpx.Response(404)

    seen = []
    real_build = silo_sync.build_client

    def wrapped(server, api_key, *, transport=None):
        seen.append((server.kind, api_key))
        return real_build(server, api_key, transport=httpx.MockTransport(handler))

    monkeypatch.setattr(sync_mod, "build_client", wrapped)
    with session_factory() as db:
        result = sync_mod.sync_media_server(db, secret_box=secret_box)

    assert seen == [("silo", API_KEY)]
    assert result == {"matched": 0, "unmatched": 1, "users": 0, "episodes": 0}
    assert [req.url.path for req in requests] == ["/Items", "/Items", "/Items"]
    with session_factory() as db:
        assert db.get(MediaFile, file_id).jellyfin_item_id is None
        assert db.get(Title, movie_id).jellyfin_item_id is None
