"""Silo native admin sessions client for Now Playing."""

import math
import uuid

import httpx

from all_togetharr.media_server.jellyfin import JellyfinError
from all_togetharr.media_server.silo_ids import poster_item_id

_SILO_USER_NAMESPACE = uuid.UUID("3dfcc388-bf95-5572-bc16-7f1a375992dd")


def silo_user_id(user_id: object, profile_id: object) -> str:
    """Return the Silo user id for an account and profile, or '' when invalid."""
    if isinstance(user_id, bool):
        return ""
    if isinstance(user_id, str):
        if not user_id:
            return ""
        user_part = user_id
    elif isinstance(user_id, int):
        user_part = str(user_id)
    else:
        return ""
    if not isinstance(profile_id, str) or not profile_id:
        return ""
    return uuid.uuid5(_SILO_USER_NAMESPACE, f"{user_part}:{profile_id}").hex


def _normalize_session(row: object) -> dict | None:
    """Return one Silo session in JellyfinClient.active_sessions() shape.

    Returns ``None`` for a malformed row so the caller can skip it.
    """
    if not isinstance(row, dict):
        return None
    session_id = row.get("session_id")
    media_title = row.get("media_title")
    media_type = row.get("media_type")
    if (
        not isinstance(session_id, str)
        or not session_id
        or not isinstance(media_title, str)
        or not isinstance(media_type, str)
    ):
        return None

    username = row.get("username")
    user = username if isinstance(username, str) else ""
    user_id = silo_user_id(row.get("user_id"), row.get("profile_id"))
    client_name = row.get("client_name")
    client = client_name if isinstance(client_name, str) else ""
    device_platform = row.get("device_platform")
    device = device_platform if isinstance(device_platform, str) else ""

    if media_type == "episode":
        kind = "episode"
    elif media_type == "movie":
        kind = "movie"
    else:
        kind = "other"

    title = media_title
    if kind == "episode":
        series_title = row.get("series_title")
        if isinstance(series_title, str):
            season = row.get("season_number")
            episode = row.get("episode_number")
            season_ok = isinstance(season, int) and not isinstance(season, bool)
            episode_ok = isinstance(episode, int) and not isinstance(episode, bool)
            if season_ok and episode_ok:
                title = f"{series_title} · S{season:02d}E{episode:02d} · {media_title}"
            else:
                title = f"{series_title} · {media_title}"

    position_raw = row.get("position_seconds")
    if (
        isinstance(position_raw, (int, float))
        and not isinstance(position_raw, bool)
        and math.isfinite(position_raw)
        and position_raw >= 0
    ):
        position_seconds = int(position_raw)
    else:
        position_seconds = 0

    duration = row.get("file_duration")
    if isinstance(duration, int) and not isinstance(duration, bool) and duration >= 0:
        runtime_seconds = duration
    else:
        runtime_seconds = None

    paused = row.get("is_paused") is True

    method = row.get("effective_play_method")
    if method == "direct_stream":
        play_method = "direct_stream"
    elif method == "transcode":
        play_method = "transcode"
    elif method == "remux":
        play_method = "direct_stream"
    else:
        play_method = "direct_play"

    raw_reasons = row.get("adaptation_reasons")
    if isinstance(raw_reasons, list):
        transcode_reasons = [reason for reason in raw_reasons if isinstance(reason, str)]
    else:
        transcode_reasons = []

    if play_method == "transcode":
        video_raw = row.get("target_video_codec")
        video_codec = video_raw if isinstance(video_raw, str) and video_raw else None
        audio_raw = row.get("target_audio_codec")
        audio_codec = audio_raw if isinstance(audio_raw, str) and audio_raw else None
    else:
        video_codec = None
        audio_codec = None

    return {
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
        "poster_item_id": poster_item_id(row.get("media_item_id")),
    }


def _parse_page(data: object) -> tuple[list, bool, str | None]:
    """Validate a Silo cursor page and return ``(items, has_more, next_cursor)``."""
    if not isinstance(data, dict):
        raise JellyfinError("bad_response")
    items = data.get("items")
    if not isinstance(items, list):
        raise JellyfinError("bad_response")
    page = data.get("page")
    if not isinstance(page, dict):
        raise JellyfinError("bad_response")
    has_more = page.get("has_more")
    if not isinstance(has_more, bool):
        raise JellyfinError("bad_response")
    next_cursor = page.get("next_cursor")
    if next_cursor is not None and not isinstance(next_cursor, str):
        raise JellyfinError("bad_response")
    if has_more and not next_cursor:
        raise JellyfinError("bad_response")
    return items, has_more, next_cursor or None


class SiloNativeClient:
    """Context-managed Silo native API client for admin playback sessions."""

    MAX_PAGES = 50

    def __init__(
        self,
        native_url: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._client = httpx.Client(
            base_url=native_url,
            timeout=15.0,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        )

    def __enter__(self) -> "SiloNativeClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _get_page(self, cursor: str | None) -> object:
        params = {"cursor": cursor} if cursor is not None else None
        try:
            resp = self._client.get("/api/v2/admin/sessions", params=params)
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
            return resp.json()
        except (ValueError, TypeError):
            raise JellyfinError("bad_response") from None

    def active_sessions(self) -> list[dict]:
        """Return every active playback session, normalised like Jellyfin's."""
        result: list[dict] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for _ in range(self.MAX_PAGES):
            items, has_more, next_cursor = _parse_page(self._get_page(cursor))
            for row in items:
                session = _normalize_session(row)
                if session is not None:
                    result.append(session)
            if not has_more:
                break
            if next_cursor is None or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor
        result.sort(key=lambda item: (item["user"].casefold(), item["title"].casefold()))
        return result
