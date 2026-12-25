"""Match Silo items to local titles and files, and read personal played marks."""

import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from all_togetharr.catalog.models import Episode, MediaFile, Title, TitleType
from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.models import MediaServer as MediaServerModel
from all_togetharr.media_server.servers import build_client
from all_togetharr.platform.auth.models import User
from all_togetharr.platform.secrets import SecretBox, SecretDecryptError

logger = logging.getLogger("all_togetharr.media_server.silo_sync")


def _imdb_key(value: object) -> str | None:
    """Normalize an IMDb id for comparison, or return None when unusable."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    return key or None


def _non_negative_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _provider_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def match_library(
    db: Session,
    movies: list[dict[str, Any]],
    series: list[dict[str, Any]],
    episodes: list[dict[str, Any]],
) -> tuple[dict[int, str | None], dict[int, str]]:
    """Build the ``item_ids`` and ``series_ids`` arguments for apply_matches.

    No database rows are changed. Silo items claiming the same local movie,
    series or episode resolve to the lexicographically lowest Silo item id,
    and the number of ignored duplicate claims is logged without names.
    """
    titles = list(db.query(Title).all())
    files = list(db.query(MediaFile).all())
    local_episodes = list(db.query(Episode).all())

    movie_titles = sorted(
        (title for title in titles if title.type is TitleType.MOVIE),
        key=lambda title: title.id,
    )
    series_titles = sorted(
        (title for title in titles if title.type is TitleType.SERIES),
        key=lambda title: title.id,
    )

    movie_by_tmdb: dict[int, Title] = {}
    movie_by_imdb: dict[str, Title] = {}
    for title in movie_titles:
        movie_by_tmdb.setdefault(title.tmdb_id, title)
        imdb_key = _imdb_key(title.imdb_id)
        if imdb_key is not None:
            movie_by_imdb.setdefault(imdb_key, title)

    series_by_tmdb: dict[int, Title] = {}
    series_by_tvdb: dict[int, Title] = {}
    series_by_imdb: dict[str, Title] = {}
    for title in series_titles:
        series_by_tmdb.setdefault(title.tmdb_id, title)
        tvdb_id = _provider_int(title.tvdb_id)
        if tvdb_id is not None:
            series_by_tvdb.setdefault(tvdb_id, title)
        imdb_key = _imdb_key(title.imdb_id)
        if imdb_key is not None:
            series_by_imdb.setdefault(imdb_key, title)

    duplicate_count = 0

    movie_item_ids: dict[int, str] = {}

    def choose_movie(title_id: int, item_id: str) -> None:
        nonlocal duplicate_count
        current = movie_item_ids.get(title_id)
        if current is None:
            movie_item_ids[title_id] = item_id
            return
        duplicate_count += 1
        if item_id < current:
            movie_item_ids[title_id] = item_id

    for item in sorted(movies, key=lambda entry: str(entry.get("id", ""))):
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            continue
        tmdb_id = _provider_int(item.get("tmdb_id"))
        if tmdb_id is not None:
            title = movie_by_tmdb.get(tmdb_id)
        else:
            imdb_key = _imdb_key(item.get("imdb_id"))
            title = movie_by_imdb.get(imdb_key) if imdb_key is not None else None
        if title is not None:
            choose_movie(title.id, item_id)

    silo_series_title: dict[str, Title] = {}
    series_item_ids: dict[int, str] = {}

    def choose_series(title_id: int, item_id: str) -> None:
        nonlocal duplicate_count
        current = series_item_ids.get(title_id)
        if current is None:
            series_item_ids[title_id] = item_id
            return
        duplicate_count += 1
        if item_id < current:
            series_item_ids[title_id] = item_id

    for item in sorted(series, key=lambda entry: str(entry.get("id", ""))):
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            continue
        title = None
        tmdb_id = _provider_int(item.get("tmdb_id"))
        if tmdb_id is not None:
            title = series_by_tmdb.get(tmdb_id)
        if title is None:
            tvdb_id = _provider_int(item.get("tvdb_id"))
            if tvdb_id is not None:
                title = series_by_tvdb.get(tvdb_id)
        if title is None:
            imdb_key = _imdb_key(item.get("imdb_id"))
            if imdb_key is not None:
                title = series_by_imdb.get(imdb_key)
        if title is None:
            continue
        silo_series_title[item_id] = title
        choose_series(title.id, item_id)

    episode_by_key: dict[tuple[int, int, int], Episode] = {}
    for episode in sorted(local_episodes, key=lambda ep: ep.id):
        episode_by_key.setdefault(
            (episode.title_id, episode.season_number, episode.episode_number),
            episode,
        )

    episode_item_ids: dict[int, str] = {}

    def choose_episode(episode_id: int, item_id: str) -> None:
        nonlocal duplicate_count
        current = episode_item_ids.get(episode_id)
        if current is None:
            episode_item_ids[episode_id] = item_id
            return
        duplicate_count += 1
        if item_id < current:
            episode_item_ids[episode_id] = item_id

    for item in sorted(episodes, key=lambda entry: str(entry.get("id", ""))):
        item_id = item.get("id")
        if not isinstance(item_id, str) or not item_id:
            continue
        silo_series_id = item.get("series_id")
        title = silo_series_title.get(silo_series_id)
        if title is None:
            continue
        season = _non_negative_int(item.get("season"))
        number = _non_negative_int(item.get("episode"))
        if season is None or number is None:
            continue
        episode = episode_by_key.get((title.id, season, number))
        if episode is not None:
            choose_episode(episode.id, item_id)

    titles_by_id = {title.id: title for title in titles}
    episodes_by_file: dict[int, list[Episode]] = {}
    for episode in local_episodes:
        if episode.file_id is not None:
            episodes_by_file.setdefault(episode.file_id, []).append(episode)

    file_title_ids: dict[int, int] = {}
    item_ids: dict[int, str | None] = {}
    for media_file in sorted(files, key=lambda entry: entry.id):
        title = titles_by_id.get(media_file.title_id)
        item_id: str | None = None
        if title is not None and title.type is TitleType.MOVIE:
            item_id = movie_item_ids.get(title.id)
        elif title is not None and title.type is TitleType.SERIES:
            candidates = [
                episode
                for episode in episodes_by_file.get(media_file.id, [])
                if episode.id in episode_item_ids
            ]
            if candidates:
                lowest = min(
                    candidates,
                    key=lambda ep: (ep.season_number, ep.episode_number, ep.id),
                )
                item_id = episode_item_ids[lowest.id]
        item_ids[media_file.id] = item_id
        file_title_ids[media_file.id] = media_file.title_id

    titles_with_files = set(file_title_ids.values())
    series_ids: dict[int, str] = {
        title.id: series_item_ids[title.id]
        for title in series_titles
        if title.id in series_item_ids and title.id in titles_with_files
    }

    if duplicate_count:
        logger.warning("Silo sync: ignored %d duplicate Silo match(es)", duplicate_count)

    return item_ids, series_ids


def _make_user_client(
    config,
    token: str,
    client_factory: Callable | None,
):
    if client_factory is None:
        return build_client(config, token)
    return client_factory(config.base_url, token)


class ServerChangedError(RuntimeError):
    """The Silo server config changed while ``collect_matches`` was reading."""


def linked_accounts(db: Session) -> list[tuple]:
    """Read the Silo-linked users with a saved token, Silo columns only."""
    return db.execute(
        select(
            User.id,
            User.name,
            User.silo_user_id,
            User.silo_token_encrypted,
        )
        .where(User.silo_user_id.is_not(None))
        .where(User.silo_user_id != "")
        .where(User.silo_token_encrypted.is_not(None))
        .where(User.silo_token_encrypted != "")
        .order_by(User.id)
    ).all()


def fetch_played(
    db: Session,
    config,
    rows,
    *,
    secret_box: SecretBox,
    client_factory: Callable | None = None,
) -> tuple[dict[str, set[str]], dict[str, str]]:
    """Read played item ids for the linked accounts in ``rows``.

    Each person's own token is decrypted and used for their client; the admin
    key is never used here. A decrypt failure or an ``unauthorized`` answer
    skips only that person. Any other ``JellyfinError`` propagates so the
    caller aborts before writes.
    """
    played: dict[str, set[str]] = {}
    user_names: dict[str, str] = {}
    skipped = 0
    for _user_id, name, silo_user_id, encrypted_token in rows:
        try:
            token = secret_box.decrypt(encrypted_token)
        except SecretDecryptError:
            skipped += 1
            continue
        if not token:
            skipped += 1
            continue
        try:
            client = _make_user_client(config, token, client_factory)
            with client:
                played_ids = client.played_item_ids(silo_user_id)
        except JellyfinError as exc:
            if exc.kind == "unauthorized":
                skipped += 1
                continue
            raise
        played[silo_user_id] = set(played_ids)
        user_names[silo_user_id] = name

    if skipped:
        logger.warning(
            "Silo sync: skipped %d linked account(s) with unreadable or rejected tokens",
            skipped,
        )

    return played, user_names


def collect_matches(
    db: Session,
    config,
    *,
    secret_box: SecretBox,
    admin_client,
    client_factory: Callable | None = None,
) -> tuple[
    dict[int, str | None],
    dict[int, str],
    dict[str, set[str]],
    dict[str, str],
]:
    """Return the four apply_matches() arguments from Silo's library and marks.

    Makes every Silo request for this sync, performs no database writes, and
    lets unexpected errors propagate before any row is touched. The linked
    accounts are read before any request, then the server row is re-read by
    ``config.id``; if it is gone, inactive, or at a different address than
    ``config.base_url``, ``ServerChangedError`` is raised before any request
    so a token read for one address is never sent to another.
    """
    rows = linked_accounts(db)
    server_id = getattr(config, "id", None)
    if server_id is not None:
        current = db.execute(
            select(
                MediaServerModel.kind,
                MediaServerModel.base_url,
                MediaServerModel.is_active,
            ).where(MediaServerModel.id == server_id)
        ).first()
        if (
            current is None
            or not current.is_active
            or current.base_url != config.base_url
            or current.kind != config.kind
        ):
            raise ServerChangedError(
                "Silo server config changed while collecting matches"
            )
    movies = admin_client.list_movies()
    series = admin_client.list_series()
    episodes = admin_client.list_episodes()
    item_ids, series_ids = match_library(db, movies, series, episodes)
    played, user_names = fetch_played(
        db,
        config,
        rows,
        secret_box=secret_box,
        client_factory=client_factory,
    )
    return item_ids, series_ids, played, user_names
