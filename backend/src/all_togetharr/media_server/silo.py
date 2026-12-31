"""Silo API client."""

import re
from typing import Any

import httpx

from all_togetharr.media_server.jellyfin import (
    JellyfinClient,
    JellyfinError,
    _is_resumable_or_played,
    _item_kind_and_title,
    _parse_last_played,
    auth_header,
)
from all_togetharr.media_server.silo_ids import to_dashed, to_plain

_DASHED_UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_PLAIN_HEX_RE = re.compile(r"[0-9a-fA-F]{32}")
_IMDB_ID_RE = re.compile(r"tt[0-9]+")
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_MAX_IMAGE_BYTES = 2_000_000


def _display_name(name: str) -> str:
    """Drop the domain of an email-shaped name, keeping any ``#Profile`` suffix."""
    if "#" in name:
        base, profile = name.split("#", 1)
        if "@" in base:
            base = base.split("@", 1)[0]
        return f"{base}#{profile}"
    if "@" in name:
        return name.split("@", 1)[0]
    return name


def _plain_item_id(raw: object) -> str | None:
    """Return ``raw`` as 32 lowercase hex, or ``None`` when unusable."""
    if not isinstance(raw, str):
        return None
    try:
        return to_plain(raw)
    except ValueError:
        return None


def _provider_int(raw: object) -> int | None:
    """Parse a TMDB or TVDB provider id as a positive int, else ``None``."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    if not isinstance(raw, str):
        return None
    value = raw.strip()
    if not value or not value.isascii() or not value.isdigit():
        return None
    parsed = int(value)
    return parsed if parsed > 0 else None


def _provider_imdb(raw: object) -> str | None:
    """Parse an IMDb provider id as lowercase ``tt...``, else ``None``."""
    if not isinstance(raw, str):
        return None
    value = raw.strip().lower()
    if _IMDB_ID_RE.fullmatch(value) is None:
        return None
    return value


def _provider_ids(item: dict) -> tuple[int | None, int | None, str | None]:
    """Return ``(tmdb_id, tvdb_id, imdb_id)`` from a Silo item's ProviderIds."""
    raw = item.get("ProviderIds")
    if not isinstance(raw, dict):
        return None, None, None
    by_name: dict[str, object] = {}
    for key, value in raw.items():
        if isinstance(key, str):
            by_name[key.strip().lower()] = value
    return (
        _provider_int(by_name.get("tmdb")),
        _provider_int(by_name.get("tvdb")),
        _provider_imdb(by_name.get("imdb")),
    )


def _item_number(raw: object) -> int | None:
    """Return a non-negative int season or episode number, else ``None``."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return None
    return raw


def _origin(url: httpx.URL) -> tuple[str, str, int] | None:
    """Return the normalized ``(scheme, host, port)`` origin of ``url``."""
    scheme = url.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    host = url.host
    if not isinstance(host, str) or not host:
        return None
    port = url.port
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host.lower(), port


SIGN_OUT_TIMEOUT = 3.0


def sign_out_silo(
    base_url: str,
    token: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> bool:
    """Ask Silo to end the session for ``token``. Best effort; never raises.

    Posts to Silo's Jellyfin-compatible ``/Sessions/Logout`` with the token in
    the Authorization header and a short timeout. Returns whether Silo
    accepted the sign-out. The token is never logged.
    """
    if not base_url or not token:
        return False
    try:
        with httpx.Client(
            base_url=base_url,
            timeout=SIGN_OUT_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        ) as client:
            resp = client.post(
                "/Sessions/Logout",
                headers={"Authorization": auth_header(token)},
            )
    except (httpx.HTTPError, ValueError, TypeError):
        return False
    return 200 <= resp.status_code < 300


def authenticate_silo(
    base_url: str,
    username: str,
    password: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> tuple[str, str, str]:
    """Authenticate a user via Silo's AuthenticateByName endpoint.

    Returns ``(silo_user_id, display_name, access_token)``. The user id is
    stored as 32 lowercase hex characters.

    Raises ``JellyfinError`` with kind ``unauthorized`` (401/403),
    ``login_rejected`` (400), ``rate_limited`` (429), ``unreachable``
    (5xx or network error), or ``bad_response`` for anything else.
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
        if resp.status_code == 400:
            raise JellyfinError("login_rejected")
        if resp.status_code == 429:
            raise JellyfinError("rate_limited")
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
        if _PLAIN_HEX_RE.fullmatch(user_id) is None:
            raise JellyfinError("bad_response")
        access_token = data.get("AccessToken")
        if not isinstance(access_token, str) or not access_token:
            raise JellyfinError("bad_response")
        display_name = _display_name(user_name).strip()
        if not display_name:
            raise JellyfinError("bad_response")
        return user_id.lower(), display_name, access_token
    finally:
        client.close()


class SiloClient(JellyfinClient):
    """Jellyfin-compatible client for a Silo server."""

    PAGE_SIZE = 1000
    MAX_PAGES = 100

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        native_url: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._base_url = base_url
        self._native_url = native_url
        self._transport = transport
        super().__init__(base_url, api_key, transport=transport)

    def _item_ref(self, item_id: str) -> str:
        """Return the item id for a request; Silo uses a dashed UUID."""
        return to_dashed(item_id)

    def _paged_items(self, path: str, params: dict[str, Any]) -> list[dict]:
        """Read every item across explicit, offset pages of ``/Items``.

        Raises ``JellyfinError("bad_response")`` for a malformed page or count,
        an empty page before the latest count is reached, or more pages than
        ``MAX_PAGES`` so a short list is never mistaken for the whole library.
        """
        limit = min(self.PAGE_SIZE, 1000)
        collected: list[dict] = []
        start = 0
        for _ in range(self.MAX_PAGES):
            page_params = dict(params)
            page_params["StartIndex"] = start
            page_params["Limit"] = limit
            data = self._get(path, params=page_params)
            if not isinstance(data, dict):
                raise JellyfinError("bad_response")
            items = data.get("Items")
            if not isinstance(items, list):
                raise JellyfinError("bad_response")
            total = data.get("TotalRecordCount")
            if not isinstance(total, int) or isinstance(total, bool) or total < 0:
                raise JellyfinError("bad_response")
            if not items:
                if start < total:
                    raise JellyfinError("bad_response")
                return collected
            for item in items:
                if isinstance(item, dict):
                    collected.append(item)
            start += len(items)
            if start >= total:
                return collected
        raise JellyfinError("bad_response")

    def _matching_items(self, item_type: str) -> list[dict]:
        """Return matching fields for every item of ``item_type``."""
        raw_items = self._paged_items(
            "/Items",
            {
                "Recursive": "true",
                "IncludeItemTypes": item_type,
                "Fields": "ProviderIds",
            },
        )
        result: list[dict] = []
        for item in raw_items:
            item_id = _plain_item_id(item.get("Id"))
            if item_id is None:
                continue
            tmdb_id, tvdb_id, imdb_id = _provider_ids(item)
            entry: dict[str, Any] = {
                "id": item_id,
                "tmdb_id": tmdb_id,
                "tvdb_id": tvdb_id,
                "imdb_id": imdb_id,
            }
            if item_type == "Episode":
                entry["series_id"] = _plain_item_id(item.get("SeriesId"))
                entry["season"] = _item_number(item.get("ParentIndexNumber"))
                entry["episode"] = _item_number(item.get("IndexNumber"))
            result.append(entry)
        return result

    def list_movies(self) -> list[dict]:
        """Return matching fields for every movie."""
        return self._matching_items("Movie")

    def list_series(self) -> list[dict]:
        """Return matching fields for every series."""
        return self._matching_items("Series")

    def list_episodes(self) -> list[dict]:
        """Return matching fields for every episode."""
        return self._matching_items("Episode")

    def list_users(self) -> list[dict]:
        """Refuse: Silo's /Users only returns the caller, never everyone."""
        raise JellyfinError("bad_response")

    def played_item_ids(self, user_id: str) -> set[str]:
        """Return the plain hex ids the token's owner has played."""
        plain_user_id = to_plain(user_id)
        items = self._paged_items(
            f"/Users/{plain_user_id}/Items",
            {
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Episode",
                "IsPlayed": "true",
            },
        )
        result: set[str] = set()
        for item in items:
            item_id = _plain_item_id(item.get("Id"))
            if item_id is not None:
                result.add(item_id)
        return result

    def refresh_path(self, path: str) -> None:
        """Ask Silo to scan a path; never call the absent /Library/Refresh."""
        payload: dict[str, Any] = {
            "Updates": [{"Path": path, "UpdateType": "Created"}],
        }
        self._post("/Library/Media/Updated", json=payload)

    def resume_items(self, user_id: str, limit: int = 8) -> list[dict]:
        """The user's partly watched movies and episodes, most recent first."""
        plain_user_id = to_plain(user_id)
        data = self._get(
            f"/Users/{plain_user_id}/Items/Resume",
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
            item_id = _plain_item_id(item.get("Id"))
            if item_id is None:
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
            series_id = (
                _plain_item_id(item.get("SeriesId"))
                if item.get("Type") == "Episode"
                else None
            )
            poster_item_id = series_id if series_id is not None else item_id
            result.append(
                {
                    "id": item_id,
                    "kind": kind,
                    "title": title,
                    "position_seconds": position_seconds,
                    "runtime_seconds": runtime_seconds,
                    "poster_item_id": poster_item_id,
                    "series_id": series_id,
                    "last_played": _parse_last_played(user_data),
                }
            )
        return result

    def next_up_items(self, user_id: str, limit: int = 16) -> list[dict]:
        """The user's next unstarted episodes for in-progress series."""
        plain_user_id = to_plain(user_id)
        data = self._get_short_timeout(
            "/Shows/NextUp",
            params={
                "UserId": plain_user_id,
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
            item_id = _plain_item_id(effective_item.get("Id"))
            if item_id is None:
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
            series_id = _plain_item_id(effective_item.get("SeriesId"))
            poster_item_id = series_id if series_id is not None else item_id
            result.append(
                {
                    "id": item_id,
                    "kind": kind,
                    "title": title,
                    "position_seconds": 0,
                    "runtime_seconds": runtime_seconds,
                    "poster_item_id": poster_item_id,
                    "series_id": series_id,
                    "last_played": _parse_last_played(user_data),
                }
            )
        return result

    def recent_played_series_dates(
        self, user_id: str, limit: int = 24
    ) -> dict[str, float]:
        """Return ``{series_id: latest_last_played}`` for recently finished episodes."""
        plain_user_id = to_plain(user_id)
        data = self._get_short_timeout(
            f"/Users/{plain_user_id}/Items",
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
            series_id = _plain_item_id(item.get("SeriesId"))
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

    def playback_info(self, user_id: str, item_id: str) -> dict[str, Any]:
        """Return PlaybackInfo with the saved position in ``UserData``."""
        data = super().playback_info(user_id, item_id)
        user_data: dict[str, Any] = {"PlaybackPositionTicks": 0}
        try:
            raw = self._get(f"/UserItems/{self._item_ref(item_id)}/UserData")
        except JellyfinError as exc:
            if exc.kind == "unauthorized":
                raise
        else:
            if isinstance(raw, dict):
                user_data = dict(raw)
                user_data.setdefault("PlaybackPositionTicks", 0)
        data["UserData"] = user_data
        return data

    def _image_response(self, resp: httpx.Response) -> tuple[bytes, str]:
        if resp.status_code in (401, 403):
            raise JellyfinError("unauthorized")
        if resp.status_code == 404:
            raise JellyfinError("not_found")
        if resp.status_code >= 500:
            raise JellyfinError("unreachable")
        if resp.status_code != 200:
            raise JellyfinError("bad_response")
        content_type = (
            resp.headers.get("content-type", "").split(";")[0].strip().lower()
        )
        if content_type not in _IMAGE_TYPES:
            raise JellyfinError("bad_response")
        if len(resp.content) > _MAX_IMAGE_BYTES:
            raise JellyfinError("bad_response")
        return resp.content, content_type

    def _allowed_origins(self) -> set[tuple[str, str, int]]:
        origins: set[tuple[str, str, int]] = set()
        for raw in (self._base_url, self._native_url):
            if not isinstance(raw, str) or not raw.strip():
                continue
            try:
                url = httpx.URL(raw.strip())
            except (httpx.InvalidURL, ValueError, TypeError):
                continue
            origin = _origin(url)
            if origin is not None:
                origins.add(origin)
        return origins

    def _redirect_target(self, resp: httpx.Response) -> httpx.URL:
        location = resp.headers.get("location")
        if not isinstance(location, str) or not location.strip():
            raise JellyfinError("bad_response")
        try:
            target = resp.url.join(location.strip())
        except (httpx.InvalidURL, ValueError, TypeError):
            raise JellyfinError("bad_response") from None
        if target.username or target.password:
            raise JellyfinError("bad_response")
        origin = _origin(target)
        if origin is None or origin not in self._allowed_origins():
            raise JellyfinError("bad_response")
        return target

    def primary_image(self, item_id: str, max_height: int = 330) -> tuple[bytes, str]:
        """Fetch a poster directly or by one redirect to a trusted origin."""
        if re.fullmatch(r"[0-9a-f]{32}", item_id) is None:
            raise ValueError("invalid Jellyfin item id")
        try:
            resp = self._client.get(
                f"/Items/{self._item_ref(item_id)}/Images/Primary",
                params={"fillHeight": max_height, "quality": 90},
            )
        except httpx.HTTPError:
            raise JellyfinError("unreachable") from None
        if resp.status_code in _REDIRECT_STATUSES:
            target = self._redirect_target(resp)
            client = httpx.Client(
                timeout=15.0,
                follow_redirects=False,
                transport=self._transport,
            )
            try:
                try:
                    followed = client.get(target)
                except httpx.HTTPError:
                    raise JellyfinError("unreachable") from None
            finally:
                client.close()
            return self._image_response(followed)
        return self._image_response(resp)

    def system_info(self) -> str:
        """Return the Silo version string, verifying the server is Silo."""
        with httpx.Client(
            base_url=self._base_url,
            timeout=15.0,
            follow_redirects=False,
            transport=self._transport,
        ) as public:
            try:
                resp = public.get("/System/Info/Public")
            except httpx.HTTPError:
                raise JellyfinError("unreachable") from None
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
            server_id = data.get("Id")
            if not isinstance(server_id, str) or _DASHED_UUID_RE.fullmatch(server_id) is None:
                raise JellyfinError("not_silo")
            version = data.get("Version")
            if not isinstance(version, str):
                raise JellyfinError("bad_response")
        try:
            resp = self._client.get("/Users/Me")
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
        if not isinstance(data, dict):
            raise JellyfinError("bad_response")
        user_id = data.get("Id")
        if not isinstance(user_id, str) or _PLAIN_HEX_RE.fullmatch(user_id) is None:
            raise JellyfinError("bad_response")
        return version
