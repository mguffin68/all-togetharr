"""Jellyfin API client."""

import logging
import re
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import httpx

from all_togetharr.catalog.models import TitleType
from all_togetharr.media_server.silo_ids import to_plain

logger = logging.getLogger("all_togetharr.media_server.jellyfin")

NEXT_UP_TIMEOUT = 3.0


def auth_header(api_key: str) -> str:
    """Return the Authorization header value for the given API key."""
    return (
        f'MediaBrowser Client="all-togetharr", Device="all-togetharr", '
        f'DeviceId="all-togetharr", Version="1.0", Token="{api_key}"'
    )


def authenticate_full(
    base_url: str,
    username: str,
    password: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, str, str]:
    """Authenticate a user via Jellyfin's AuthenticateByName endpoint.

    Returns ``(jellyfin_user_id, jellyfin_user_name, access_token)``.

    Raises ``JellyfinError`` with kind ``unreachable``, ``unauthorized``,
    or ``bad_response``.
    """
    client = httpx.Client(
        base_url=base_url,
        timeout=15.0,
        follow_redirects=False,
        transport=transport,
    )
    try:
        auth_value = (
            'MediaBrowser Client="all-togetharr", Device="all-togetharr", '
            'DeviceId="all-togetharr", Version="1.0"'
        )
        try:
            resp = client.post(
                "/Users/AuthenticateByName",
                json={"Username": username, "Pw": password},
                headers={"Authorization": auth_value},
            )
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        user = data.get("User")
        if not isinstance(user, dict):
            raise JellyfinError("bad_response")
        user_id = user.get("Id")
        user_name = user.get("Name")
        if not isinstance(user_id, str) or not isinstance(user_name, str):
            raise JellyfinError("bad_response")
        access_token = data.get("AccessToken")
        if not isinstance(access_token, str) or not access_token:
            raise JellyfinError("bad_response")
        return user_id, user_name, access_token
    finally:
        client.close()


def authenticate_by_name(
    base_url: str,
    username: str,
    password: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, str]:
    """Authenticate a user via Jellyfin's AuthenticateByName endpoint.

    Returns ``(jellyfin_user_id, jellyfin_user_name)``.

    Raises ``JellyfinError`` with kind ``unreachable``, ``unauthorized``,
    or ``bad_response``.
    """
    user_id, user_name, _access_token = authenticate_full(
        base_url, username, password, transport=transport
    )
    return user_id, user_name


class JellyfinError(Exception):
    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


def _check_user_id(user_id: str) -> None:
    """Raise ``ValueError`` unless *user_id* is a 32-hex or dashed UUID form id."""
    plain = re.fullmatch(r"[0-9a-fA-F]{32}", user_id)
    dashed = (
        re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            user_id,
        )
        is not None
    )
    if plain is None and not dashed:
        raise ValueError("invalid Jellyfin user id")


def _check_item_id(item_id: str) -> None:
    """Raise ``ValueError`` unless *item_id* is a 32-character lowercase hex id."""
    if re.fullmatch(r"[0-9a-f]{32}", item_id) is None:
        raise ValueError("invalid Jellyfin item id")


_PLAYBACK_REPORT_PATHS = {
    "start": "/Sessions/Playing",
    "progress": "/Sessions/Playing/Progress",
    "stop": "/Sessions/Playing/Stopped",
}


def _item_kind_and_title(item: dict) -> tuple[str, str]:
    """Return ``(kind, title)`` for a Jellyfin item dict."""
    item_type = item.get("Type")
    if item_type == "Episode":
        kind = "episode"
    elif item_type == "Movie":
        kind = "movie"
    else:
        kind = "other"

    name = item.get("Name")
    name = name if isinstance(name, str) else "Unknown"

    if kind == "episode":
        series_name = item.get("SeriesName")
        if isinstance(series_name, str):
            season = item.get("ParentIndexNumber")
            episode = item.get("IndexNumber")
            season_ok = isinstance(season, int) and not isinstance(season, bool)
            episode_ok = isinstance(episode, int) and not isinstance(episode, bool)
            if season_ok and episode_ok:
                title = f"{series_name} · S{season:02d}E{episode:02d} · {name}"
            else:
                title = f"{series_name} · {name}"
        else:
            title = name
    elif kind == "movie":
        year = item.get("ProductionYear")
        if isinstance(year, int) and not isinstance(year, bool):
            title = f"{name} ({year})"
        else:
            title = name
    else:
        title = name
    return kind, title


def _parse_series_id(raw: object) -> str | None:
    """Return a stripped Jellyfin series id if valid, else ``None``."""
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", stripped) is None:
        return None
    return stripped


def _parse_last_played(user_data: dict) -> float | None:
    """Return ``UserData.LastPlayedDate`` as UTC epoch seconds, or ``None``."""
    raw = user_data.get("LastPlayedDate")
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.timestamp()


def _episode_series_id(item: dict) -> str | None:
    """Return a normalised series id for an episode item, else ``None``."""
    if item.get("Type") != "Episode":
        return None
    raw = item.get("SeriesId")
    if isinstance(raw, str):
        stripped = raw.strip()
        try:
            return to_plain(stripped)
        except ValueError:
            pass
    return _parse_series_id(raw)


def _is_resumable_or_played(user_data: dict) -> bool:
    """Return True when UserData marks an item as played or partly watched."""
    if user_data.get("Played") is True:
        return True
    position_ticks = user_data.get("PlaybackPositionTicks")
    return (
        isinstance(position_ticks, int)
        and not isinstance(position_ticks, bool)
        and position_ticks > 0
    )


def _poster_item_id(item: dict) -> str | None:
    """Return the item id whose primary image should represent *item*.

    Episodes carry their series' poster; every other item shows its own.
    Returns ``None`` when no valid 32-character lowercase hex id exists.
    """
    if item.get("Type") == "Episode":
        series_id = item.get("SeriesId")
        if isinstance(series_id, str) and re.fullmatch(r"[0-9a-f]{32}", series_id):
            return series_id
    item_id = item.get("Id")
    if isinstance(item_id, str) and re.fullmatch(r"[0-9a-f]{32}", item_id):
        return item_id
    return None


class JellyfinClient:
    """Context-managed Jellyfin HTTP client."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(
            base_url=base_url,
            timeout=15.0,
            follow_redirects=False,
            headers={"Authorization": auth_header(api_key)},
            transport=transport,
        )

    def __enter__(self) -> "JellyfinClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _item_ref(self, item_id: str) -> str:
        """Return the item id for a request; a subclass may convert the id."""
        return item_id

    def system_info(self) -> str:
        """Return the Jellyfin version string."""
        try:
            resp = self._client.get("/System/Info")
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        version = data.get("Version")
        if not isinstance(version, str):
            raise JellyfinError("bad_response")
        return version

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET ``path``, mapping transport and status errors to JellyfinError."""
        try:
            resp = self._client.get(path, params=params)
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        return data

    def _get_short_timeout(
        self, path: str, params: dict[str, Any] | None = None
    ) -> Any:
        """GET ``path`` with ``NEXT_UP_TIMEOUT``, separating 401 and 403."""
        try:
            resp = self._client.get(path, params=params, timeout=NEXT_UP_TIMEOUT)
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code == 401:
            raise JellyfinError("unauthorized")
        if resp.status_code == 403:
            raise JellyfinError("key_scope")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        return data

    def _post_json(self, path: str, **kwargs: Any) -> Any:
        """POST to ``path`` and return parsed JSON, mapping errors like ``_get``."""
        try:
            resp = self._client.post(path, **kwargs)
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        try:
            data = resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        return data

    def _list_items(self, item_type: str, *, include_series_id: bool = False) -> list[dict]:
        """Return [{id, path}] (or [{id, path, series_id}]) for items with a Path."""
        data = self._get(
            "/Items",
            params={
                "Recursive": "true",
                "IncludeItemTypes": item_type,
                "Fields": "Path",
            },
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result = []
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = item.get("Id")
            path = item.get("Path")
            if isinstance(item_id, str) and isinstance(path, str) and path:
                entry = {"id": item_id, "path": path}
                if include_series_id:
                    entry["series_id"] = _parse_series_id(item.get("SeriesId"))
                result.append(entry)
        return result

    def list_movies(self) -> list[dict]:
        """Return [{id, path}] for every movie with a Path."""
        return self._list_items("Movie")

    def list_episodes(self) -> list[dict]:
        """Return [{id, path, series_id}] for every episode with a Path."""
        return self._list_items("Episode", include_series_id=True)

    def list_users(self) -> list[dict]:
        """Return [{id, name}] for every user."""
        data = self._get("/Users")
        if not isinstance(data, list):
            raise JellyfinError("bad_response")
        result = []
        for user in data:
            if not isinstance(user, dict):
                continue
            user_id = user.get("Id")
            name = user.get("Name")
            if isinstance(user_id, str) and isinstance(name, str):
                result.append({"id": user_id, "name": name})
        return result

    def active_sessions(self) -> list[dict]:
        """Return the sessions that are playing something, normalised."""
        data = self._get("/Sessions", params={"ActiveWithinSeconds": 960})
        if not isinstance(data, list):
            raise JellyfinError("bad_response")
        result: list[dict] = []
        for session in data:
            if not isinstance(session, dict):
                continue
            now_playing = session.get("NowPlayingItem")
            if not isinstance(now_playing, dict):
                continue
            session_id = session.get("Id")
            if not isinstance(session_id, str):
                continue

            user = session.get("UserName")
            user = user if isinstance(user, str) else ""
            client = session.get("Client")
            client = client if isinstance(client, str) else ""
            device = session.get("DeviceName")
            device = device if isinstance(device, str) else ""
            user_id = session.get("UserId")
            user_id = user_id if isinstance(user_id, str) else ""

            kind, title = _item_kind_and_title(now_playing)

            play_state = session.get("PlayState")
            if not isinstance(play_state, dict):
                play_state = {}
            position_ticks = play_state.get("PositionTicks")
            if (
                isinstance(position_ticks, int)
                and not isinstance(position_ticks, bool)
                and position_ticks >= 0
            ):
                position_seconds = position_ticks // 10_000_000
            else:
                position_seconds = 0
            runtime_ticks = now_playing.get("RunTimeTicks")
            if (
                isinstance(runtime_ticks, int)
                and not isinstance(runtime_ticks, bool)
                and runtime_ticks >= 0
            ):
                runtime_seconds = runtime_ticks // 10_000_000
            else:
                runtime_seconds = None
            paused = play_state.get("IsPaused") is True

            transcoding_info = session.get("TranscodingInfo")
            has_transcoding = isinstance(transcoding_info, dict)

            play_method_raw = play_state.get("PlayMethod")
            if play_method_raw == "DirectPlay":
                play_method = "direct_play"
            elif play_method_raw == "DirectStream":
                play_method = "direct_stream"
            elif play_method_raw == "Transcode":
                play_method = "transcode"
            else:
                play_method = "transcode" if has_transcoding else "direct_play"

            transcode_reasons: list[str] = []
            if play_method == "transcode" and has_transcoding:
                raw_reasons = transcoding_info.get("TranscodeReasons")
                if isinstance(raw_reasons, list):
                    transcode_reasons = [
                        reason for reason in raw_reasons if isinstance(reason, str)
                    ]
                elif isinstance(raw_reasons, str):
                    transcode_reasons = [
                        part.strip()
                        for part in raw_reasons.split(",")
                        if part.strip()
                    ]

            if has_transcoding:
                video_codec = transcoding_info.get("VideoCodec")
                video_codec = video_codec if isinstance(video_codec, str) else None
                audio_codec = transcoding_info.get("AudioCodec")
                audio_codec = audio_codec if isinstance(audio_codec, str) else None
            else:
                video_codec = None
                audio_codec = None

            result.append(
                {
                    "id": session_id,
                    "user": user,
                    "user_id": user_id,
                    "client": client,
                    "device": device,
                    "kind": kind,
                    "title": title,
                    "position_seconds": position_seconds,
                    "runtime_seconds": runtime_seconds,
                    "paused": paused,
                    "play_method": play_method,
                    "transcode_reasons": transcode_reasons,
                    "video_codec": video_codec,
                    "audio_codec": audio_codec,
                    "poster_item_id": _poster_item_id(now_playing),
                }
            )

        result.sort(
            key=lambda item: (item["user"].casefold(), item["title"].casefold())
        )
        return result

    def played_item_ids(self, user_id: str) -> set[str]:
        """Return the set of movie and episode item ids played by the given user."""
        data = self._get(
            f"/Users/{user_id}/Items",
            params={
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Episode",
                "Fields": "Path",
                "IsPlayed": "true",
            },
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            item_id = item.get("Id")
            if isinstance(item_id, str):
                result.add(item_id)
        return result

    def favorite_tmdb_ids(self, user_id: str) -> list[tuple[int, TitleType]]:
        """The user's favourite movies and series that carry a TMDB id, without duplicates."""
        _check_user_id(user_id)
        data = self._get(
            f"/Users/{user_id}/Items",
            params={
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Series",
                "Filters": "IsFavorite",
                "Fields": "ProviderIds",
            },
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result: list[tuple[int, TitleType]] = []
        seen: set[tuple[int, TitleType]] = set()
        for item in items:
            if not isinstance(item, dict):
                continue
            item_type = item.get("Type")
            if item_type == "Movie":
                title_type = TitleType.MOVIE
            elif item_type == "Series":
                title_type = TitleType.SERIES
            else:
                continue
            provider_ids = item.get("ProviderIds")
            if not isinstance(provider_ids, dict):
                continue
            raw = provider_ids.get("Tmdb")
            if raw is None:
                raw = provider_ids.get("tmdb")
            if isinstance(raw, bool):
                continue
            if isinstance(raw, int):
                tmdb_id = raw
            elif isinstance(raw, str) and raw.isascii() and raw.isdigit():
                tmdb_id = int(raw)
            else:
                continue
            if tmdb_id <= 0:
                continue
            pair = (tmdb_id, title_type)
            if pair in seen:
                continue
            seen.add(pair)
            result.append(pair)
        return result

    def resume_items(self, user_id: str, limit: int = 8) -> list[dict]:
        """The user's partly watched movies and episodes, most recent first."""
        _check_user_id(user_id)
        data = self._get(
            f"/Users/{user_id}/Items/Resume",
            params={"Limit": limit, "MediaTypes": "Video", "Recursive": "true"},
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result: list[dict] = []
        for item in items:
            if len(result) >= limit:
                break
            if not isinstance(item, dict):
                continue
            item_id = item.get("Id")
            if not isinstance(item_id, str):
                continue
            kind, title = _item_kind_and_title(item)
            user_data = item.get("UserData")
            if not isinstance(user_data, dict):
                user_data = {}
            position_ticks = user_data.get("PlaybackPositionTicks")
            if (
                isinstance(position_ticks, int)
                and not isinstance(position_ticks, bool)
                and position_ticks >= 0
            ):
                position_seconds = position_ticks // 10_000_000
            else:
                position_seconds = 0
            runtime_ticks = item.get("RunTimeTicks")
            if (
                isinstance(runtime_ticks, int)
                and not isinstance(runtime_ticks, bool)
                and runtime_ticks >= 0
            ):
                runtime_seconds = runtime_ticks // 10_000_000
            else:
                runtime_seconds = None
            result.append(
                {
                    "id": item_id,
                    "kind": kind,
                    "title": title,
                    "position_seconds": position_seconds,
                    "runtime_seconds": runtime_seconds,
                    "poster_item_id": _poster_item_id(item),
                    "series_id": _episode_series_id(item),
                    "last_played": _parse_last_played(user_data),
                }
            )
        return result

    def next_up_items(self, user_id: str, limit: int = 16) -> list[dict]:
        """The user's next unstarted episodes for in-progress series."""
        _check_user_id(user_id)
        data = self._get_short_timeout(
            "/Shows/NextUp",
            params={
                "UserId": user_id,
                "Limit": limit,
                "EnableResumable": "false",
                "EnableUserData": "true",
            },
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result: list[dict] = []
        for item in items:
            if len(result) >= limit:
                break
            if not isinstance(item, dict):
                continue
            raw_type = item.get("Type")
            if raw_type is None:
                effective_item = {**item, "Type": "Episode"}
            elif raw_type == "Episode":
                effective_item = item
            else:
                continue
            item_id = effective_item.get("Id")
            if not isinstance(item_id, str):
                continue
            user_data = effective_item.get("UserData")
            if not isinstance(user_data, dict):
                user_data = {}
            if _is_resumable_or_played(user_data):
                continue
            kind, title = _item_kind_and_title(effective_item)
            runtime_ticks = effective_item.get("RunTimeTicks")
            if (
                isinstance(runtime_ticks, int)
                and not isinstance(runtime_ticks, bool)
                and runtime_ticks >= 0
            ):
                runtime_seconds = runtime_ticks // 10_000_000
            else:
                runtime_seconds = None
            result.append(
                {
                    "id": item_id,
                    "kind": kind,
                    "title": title,
                    "position_seconds": 0,
                    "runtime_seconds": runtime_seconds,
                    "poster_item_id": _poster_item_id(effective_item),
                    "series_id": _episode_series_id(effective_item),
                    "last_played": _parse_last_played(user_data),
                }
            )
        return result

    def recent_played_series_dates(
        self, user_id: str, limit: int = 24
    ) -> dict[str, float]:
        """Return ``{series_id: latest_last_played}`` for recently finished episodes."""
        _check_user_id(user_id)
        data = self._get_short_timeout(
            f"/Users/{user_id}/Items",
            params={
                "IncludeItemTypes": "Episode",
                "IsPlayed": "true",
                "Recursive": "true",
                "SortBy": "DatePlayed",
                "SortOrder": "Descending",
                "Limit": limit,
                "EnableUserData": "true",
                "EnableImages": "false",
                "EnableTotalRecordCount": "false",
            },
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        items = data.get("Items")
        if not isinstance(items, list):
            raise JellyfinError("bad_response")
        result: dict[str, float] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("Type") != "Episode":
                continue
            series_id = _episode_series_id(item)
            if series_id is None:
                continue
            user_data = item.get("UserData")
            if not isinstance(user_data, dict):
                continue
            played_at = _parse_last_played(user_data)
            if played_at is None:
                continue
            prev = result.get(series_id)
            if prev is None or played_at > prev:
                result[series_id] = played_at
        return result

    def primary_image(self, item_id: str, max_height: int = 330) -> tuple[bytes, str]:
        """Fetch the primary image for *item_id* as ``(bytes, content_type)``.

        *item_id* must be a 32-character lowercase hex id; anything else
        raises ``ValueError`` before any request is made.
        """
        if re.fullmatch(r"[0-9a-f]{32}", item_id) is None:
            raise ValueError("invalid Jellyfin item id")
        try:
            resp = self._client.get(
                f"/Items/{self._item_ref(item_id)}/Images/Primary",
                params={"fillHeight": max_height, "quality": 90},
            )
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code == 404:
            raise JellyfinError("not_found")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()
        if content_type not in ("image/jpeg", "image/png", "image/webp"):
            raise JellyfinError("bad_response")
        if len(resp.content) > 2_000_000:
            raise JellyfinError("bad_response")
        return resp.content, content_type

    def _post(self, path: str, **kwargs: Any) -> None:
        """POST to ``path``, mapping transport and status errors to JellyfinError."""
        try:
            resp = self._client.post(path, **kwargs)
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if not (200 <= resp.status_code < 300):
            raise JellyfinError("bad_response")

    def refresh_path(self, path: str) -> None:
        """Ask Jellyfin to scan a newly added file.

        Jellyfin can ignore path notices, so a full library refresh follows.
        """
        payload: dict[str, Any] = {
            "Updates": [{"Path": path, "UpdateType": "Created"}],
        }
        self._post("/Library/Media/Updated", json=payload)
        self._post("/Library/Refresh")

    def playback_info(self, user_id: str, item_id: str) -> dict[str, Any]:
        """Return the PlaybackInfo payload for *item_id* as *user_id*.

        Both ids are validated before any request is made.
        """
        _check_user_id(user_id)
        _check_item_id(item_id)
        data = self._post_json(
            f"/Items/{self._item_ref(item_id)}/PlaybackInfo",
            params={"UserId": user_id},
            json={"UserId": user_id, "IsPlayback": True, "AutoOpenLiveStream": True},
        )
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        media_sources = data.get("MediaSources")
        if not isinstance(media_sources, list) or not media_sources:
            raise JellyfinError("bad_response")
        return data

    def report_playback(
        self,
        event: str,
        item_id: str,
        *,
        position_ticks: int,
        play_session_id: str | None,
        media_source_id: str | None,
        is_paused: bool = False,
    ) -> None:
        """Report a playback *event* (``start``, ``progress``, or ``stop``)."""
        path = _PLAYBACK_REPORT_PATHS.get(event)
        if path is None:
            raise ValueError("unknown playback event")
        _check_item_id(item_id)
        if (
            not isinstance(position_ticks, int)
            or isinstance(position_ticks, bool)
            or position_ticks < 0
        ):
            raise ValueError("position_ticks must be a non-negative int")
        payload: dict[str, Any] = {
            "ItemId": self._item_ref(item_id),
            "PositionTicks": position_ticks,
            "PlayMethod": "DirectPlay",
            "CanSeek": True,
            "IsPaused": is_paused,
        }
        if play_session_id is not None:
            payload["PlaySessionId"] = play_session_id
        if media_source_id is not None:
            payload["MediaSourceId"] = media_source_id
        self._post(path, json=payload)

    @contextmanager
    def stream(
        self,
        item_id: str,
        media_source_id: str | None,
        range_header: str | None,
    ):
        """Yield the open streaming response for ``/Videos/{item_id}/stream``.

        The body is not read here; the caller iterates ``resp`` inside the
        ``with`` block while the connection stays open.
        """
        _check_item_id(item_id)
        params = {"static": "true"}
        if media_source_id:
            params["MediaSourceId"] = media_source_id
        headers = {"Range": range_header} if range_header else {}
        try:
            with self._client.stream(
                "GET",
                f"/Videos/{self._item_ref(item_id)}/stream",
                params=params,
                headers=headers,
                timeout=httpx.Timeout(10.0, read=None),
            ) as resp:
                if resp.status_code in (401, 403):
                    raise JellyfinError("unauthorized")
                if resp.status_code == 404:
                    raise JellyfinError("not_found")
                if resp.status_code >= 500:
                    raise JellyfinError("unreachable")
                if resp.status_code not in (200, 206):
                    raise JellyfinError("bad_response")
                yield resp
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
