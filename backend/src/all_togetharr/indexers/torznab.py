"""Torznab / Newznab API client with typed errors."""

import logging
import re
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from xml.etree import ElementTree as ET

import defusedxml.ElementTree as DefusedET
import httpx

from all_togetharr.indexers.release import ReleaseItem
from all_togetharr.platform.logging import redact_tracker_keys as _redact_tracker_keys

TORZNAB_NS = "http://torznab.com/schemas/2005/feed"
TORZNAB_NS_2015 = "http://torznab.com/schemas/2015/feed"

# ---------------------------------------------------------------------------
# httpx log redaction — idempotent, attached once at import time
# ---------------------------------------------------------------------------

_httpx_redacted = False

_RE_APIKEY = re.compile(r"apikey=[^&\"\s]+")


def _redact_apikey(record: logging.LogRecord) -> None:
    msg = record.getMessage()
    redacted = _RE_APIKEY.sub("apikey=REDACTED", msg)
    if redacted != msg:
        record.msg = redacted
        record.args = ()


class _ApiKeyFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        _redact_apikey(record)
        return True


def _ensure_httpx_redacted() -> None:
    global _httpx_redacted
    if _httpx_redacted:
        return
    _httpx_redacted = True
    logger = logging.getLogger("httpx")
    logger.addFilter(_ApiKeyFilter())


_TORZNAB_LOG = logging.getLogger("all_togetharr.indexers.torznab")


def _redact_url(url: str) -> str:
    """Strip the Torznab apikey from a URL for logging."""
    return _RE_APIKEY.sub("apikey=REDACTED", url)


def _body_snippet(body: bytes | None) -> str:
    """Return the first 200 characters of a response body."""
    if not body:
        return ""
    return body.decode("utf-8", errors="replace")[:200]


_HTML_RESPONSE_DETAIL = (
    "This URL returned a web page, not a Torznab feed. In Prowlarr, open the "
    "indexer and copy its Torznab feed URL (for example http://prowlarr:9696/1/api)."
)


def _body_looks_like_html(body: bytes) -> bool:
    """Detect an HTML page by its leading bytes, ignoring a BOM and whitespace."""
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]
    stripped = body.lstrip()
    if not stripped:
        return False
    prefix = stripped.decode("utf-8", errors="replace")[:256].lower()
    return prefix.startswith("<!doctype html") or prefix.startswith("<html")


@dataclass(frozen=True)
class Caps:
    movie_search_params: frozenset[str]
    categories: list[int]
    tv_search_params: frozenset[str] = frozenset()


def _normalise_imdb(raw: str | None) -> str | None:
    """Normalise an IMDb ID to 'tt' + zero-padded digits (>=7 digits)."""
    if not raw:
        return None
    digits = re.sub(r"[^0-9]", "", raw)
    if not digits:
        return None
    padded = digits.zfill(7)
    return f"tt{padded}"


TorznabRelease = ReleaseItem


def _tv_query_text(
    query: str,
    season: int | None,
    episode: int | None,
    air_date: date | None,
) -> str:
    """Build the free-text query for the text-search fallback."""
    if air_date is not None:
        return f"{query} {air_date.year:04d} {air_date.month:02d} {air_date.day:02d}"
    if season is not None and episode is not None:
        return f"{query} S{season:02d}E{episode:02d}"
    if season is not None:
        return f"{query} S{season:02d}"
    if episode is not None:
        return f"{query} E{episode:02d}"
    return query


_BASE_TIMEOUT = 10.0


class TorznabErrorKind(StrEnum):
    UNAUTHORIZED = "unauthorized"
    RATE_LIMITED = "rate_limited"
    UNREACHABLE = "unreachable"
    BAD_RESPONSE = "bad_response"
    CAPTCHA_FAILED = "captcha_failed"
    DEFINITION = "definition"


_ERROR_MESSAGES = {
    TorznabErrorKind.UNAUTHORIZED: "Indexer authentication failed",
    TorznabErrorKind.RATE_LIMITED: "Indexer rate limit exceeded",
    TorznabErrorKind.UNREACHABLE: "Indexer is unreachable",
    TorznabErrorKind.BAD_RESPONSE: "Indexer returned an unexpected response",
    TorznabErrorKind.CAPTCHA_FAILED: "Indexer captcha was not accepted",
    TorznabErrorKind.DEFINITION: "Indexer definition could not be used",
}


class TorznabError(Exception):
    """Typed error for Torznab API failures."""

    def __init__(
        self,
        kind: TorznabErrorKind,
        retry_after: int | None = None,
        detail: str | None = None,
    ) -> None:
        super().__init__(_ERROR_MESSAGES[kind])
        self.kind = kind
        self.retry_after = retry_after
        self.detail = detail


def _parse_published_at(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.strptime(raw, "%a, %d %b %Y %H:%M:%S %z")
        return dt
    except (ValueError, AttributeError):
        return None


def _parse_release(item_el: ET.Element) -> TorznabRelease | None:
    guid_el = item_el.find("guid")
    title_el = item_el.find("title")
    size_el = item_el.find("size")
    enclosure_el = item_el.find("enclosure")
    guid: str | None = None
    if guid_el is not None and guid_el.text:
        guid = guid_el.text
    title = title_el.text if title_el is not None and title_el.text else None
    if not title:
        return None
    torznab_attrs: dict[str, str] = {}
    attr_els = item_el.findall(f"{{{TORZNAB_NS}}}attr")
    attr_els.extend(item_el.findall(f"{{{TORZNAB_NS_2015}}}attr"))
    for attr_el in attr_els:
        name = attr_el.get("name")
        value = attr_el.get("value")
        if name is not None and value is not None:
            torznab_attrs[name] = value
    size_bytes: int | None = None
    if "size" in torznab_attrs:
        try:
            size_bytes = int(torznab_attrs["size"])
        except (ValueError, TypeError):
            pass
    if size_bytes is None and size_el is not None:
        try:
            size_bytes = int(size_el.text)
        except (ValueError, TypeError):
            pass
    if size_bytes is None and enclosure_el is not None:
        try:
            size_bytes = int(enclosure_el.get("length"))
        except (ValueError, TypeError):
            pass
    if size_bytes is None:
        return None
    download_url: str | None = None
    if enclosure_el is not None:
        url = enclosure_el.get("url")
        if url:
            download_url = url
    magnet_url: str | None = torznab_attrs.get("magneturl")
    if download_url is None and magnet_url is None:
        return None
    if guid is None:
        if download_url:
            guid = download_url
        elif magnet_url:
            guid = magnet_url
        else:
            guid = ""
    seeders: int | None = None
    s = torznab_attrs.get("seeders")
    if s is not None:
        try:
            seeders = int(s)
        except (ValueError, TypeError):
            pass
    peers: int | None = None
    p = torznab_attrs.get("peers")
    if p is not None:
        try:
            peers = int(p)
        except (ValueError, TypeError):
            pass
    pub_el = item_el.find("pubDate")
    published_at = _parse_published_at(pub_el.text if pub_el is not None else None)
    info_url = torznab_attrs.get("info_url")
    flags: list[str] = []
    download_vf = torznab_attrs.get("downloadvolumefactor")
    if download_vf is not None:
        try:
            vf = float(download_vf)
        except (ValueError, TypeError):
            pass
        else:
            if vf == 0:
                flags.append("freeleech")
            elif vf == 0.5:
                flags.append("halfleech")
    upload_vf = torznab_attrs.get("uploadvolumefactor")
    if upload_vf is not None:
        try:
            vf = float(upload_vf)
        except (ValueError, TypeError):
            pass
        else:
            if vf == 2:
                flags.append("doubleupload")
    imdb_id = _normalise_imdb(
        torznab_attrs.get("imdb") or torznab_attrs.get("imdbid")
    )
    tmdb_id: int | None = None
    raw_tmdb = torznab_attrs.get("tmdbid")
    if raw_tmdb is not None:
        try:
            tmdb_id = int(raw_tmdb)
        except (ValueError, TypeError):
            pass

    return TorznabRelease(
        guid=guid or "", title=title, size_bytes=size_bytes,
        seeders=seeders, peers=peers,
        download_url=download_url, magnet_url=magnet_url,
        published_at=published_at, info_url=info_url,
        flags=frozenset(flags),
        imdb_id=imdb_id, tmdb_id=tmdb_id,
    )


class TorznabClient:
    """Torznab / Newznab API client with typed errors."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        _ensure_httpx_redacted()
        self._client = httpx.Client(
            base_url=base_url,
            timeout=_BASE_TIMEOUT,
            follow_redirects=False,
            transport=transport,
        )
        self._api_key = api_key

    def __enter__(self) -> "TorznabClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    @contextmanager
    def _parsing(self, body_holder: list[bytes] | None = None):
        """Turn parse errors into BAD_RESPONSE and log the cause."""
        try:
            yield
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            url = _redact_url(str(self._client.base_url))
            body_snippet = _body_snippet(body_holder[-1]) if body_holder and body_holder else ""
            detail = f"{type(exc).__name__}: {exc}"
            if body_snippet:
                detail = f"{detail}; body: {body_snippet}"
            detail = self._redact_detail(detail)
            _TORZNAB_LOG.warning(
                "Torznab response parsing failed for %s: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail) from None

    def _redact_detail(self, text: str) -> str:
        """Redact the configured API key and common tracker key patterns."""
        if self._api_key:
            text = text.replace(self._api_key, "REDACTED")
        return _redact_tracker_keys(text)

    def _get(self, params: dict | None = None) -> bytes:
        """Send GET request and map every failure."""
        url = _redact_url(str(self._client.base_url))
        try:
            response = self._client.get(
                "", params={**params, "apikey": self._api_key}
            )
        except httpx.HTTPError as exc:
            detail = self._redact_detail(f"{type(exc).__name__}: {exc}")
            _TORZNAB_LOG.warning(
                "Torznab request to %s failed: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise TorznabError(TorznabErrorKind.UNREACHABLE, detail=detail) from None
        return self._process(response)

    def _process(self, response: httpx.Response) -> bytes:
        url = _redact_url(str(self._client.base_url))
        if response.status_code == 200:
            content_type = response.headers.get("content-type", "")
            if "text/html" in content_type or _body_looks_like_html(response.content):
                detail = self._redact_detail(_HTML_RESPONSE_DETAIL)
                _TORZNAB_LOG.warning(
                    "Torznab request to %s returned a web page",
                    url,
                    extra={"url": url, "detail": detail},
                )
                raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail)
            return response.content

        body_snippet = _body_snippet(response.content)
        detail = f"HTTP {response.status_code}"
        if body_snippet:
            detail = f"{detail}; body: {body_snippet}"
        detail = self._redact_detail(detail)
        extra = {"url": url, "status": response.status_code, "detail": detail}

        if response.status_code in (401, 403):
            _TORZNAB_LOG.warning(
                "Torznab request to %s unauthorized (%s)",
                url,
                response.status_code,
                extra=extra,
            )
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED, detail=detail)
        if response.status_code == 429:
            retry_after_header = response.headers.get("Retry-After")
            retry_after: int | None = None
            if retry_after_header is not None:
                try:
                    retry_after = int(retry_after_header)
                except (ValueError, TypeError):
                    pass
            _TORZNAB_LOG.warning(
                "Torznab request to %s rate limited",
                url,
                extra=extra,
            )
            raise TorznabError(
                TorznabErrorKind.RATE_LIMITED,
                retry_after=retry_after,
                detail=detail,
            )
        if response.status_code >= 500:
            _TORZNAB_LOG.warning(
                "Torznab request to %s server error (%s)",
                url,
                response.status_code,
                extra=extra,
            )
            raise TorznabError(TorznabErrorKind.UNREACHABLE, detail=detail)
        _TORZNAB_LOG.warning(
            "Torznab request to %s unexpected response (%s)",
            url,
            response.status_code,
            extra=extra,
        )
        raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail)

    def _handle_xml_error(self, body: bytes) -> bytes:
        """Check for Torznab <error> element and map codes."""
        url = _redact_url(str(self._client.base_url))
        body_snippet = _body_snippet(body)
        try:
            root = DefusedET.fromstring(body)
        except ET.ParseError as exc:
            detail = self._redact_detail(
                f"XML parse error: {exc}; body: {body_snippet}"
            )
            _TORZNAB_LOG.warning(
                "Torznab XML parse failed for %s: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail) from None
        if root.tag == "error":
            return self._check_error_code(root, url, body_snippet)
        error_el = root.find(".//error")
        if error_el is not None:
            return self._check_error_code(error_el, url, body_snippet)
        return body

    def _check_error_code(
        self,
        el: ET.Element,
        url: str,
        body_snippet: str,
    ) -> bytes:
        code_str = el.get("code")
        if code_str is None:
            detail = self._redact_detail(
                f"Missing torznab error code; body: {body_snippet}"
            )
            _TORZNAB_LOG.warning(
                "Torznab error element missing code for %s: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail) from None
        try:
            code = int(code_str)
        except (ValueError, TypeError) as exc:
            detail = self._redact_detail(
                f"Invalid torznab error code {code_str!r}: {exc}; body: {body_snippet}"
            )
            _TORZNAB_LOG.warning(
                "Torznab error element has invalid code for %s: %s",
                url,
                detail,
                extra={"url": url, "detail": detail},
            )
            raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail) from None

        detail = self._redact_detail(f"Torznab error code {code}; body: {body_snippet}")
        extra = {"url": url, "torznab_code": code, "detail": detail}
        if code in (100, 101, 102):
            _TORZNAB_LOG.warning(
                "Torznab authentication error from %s: code %s",
                url,
                code,
                extra=extra,
            )
            raise TorznabError(TorznabErrorKind.UNAUTHORIZED, detail=detail)
        if code in (500, 501):
            _TORZNAB_LOG.warning(
                "Torznab rate limit from %s: code %s",
                url,
                code,
                extra=extra,
            )
            raise TorznabError(TorznabErrorKind.RATE_LIMITED, detail=detail)
        _TORZNAB_LOG.warning(
            "Torznab error from %s: code %s",
            url,
            code,
            extra=extra,
        )
        raise TorznabError(TorznabErrorKind.BAD_RESPONSE, detail=detail)

    def caps(self) -> Caps:
        """Fetch and parse indexer capabilities."""
        with self._parsing(body_holder := []):
            body = self._get({"t": "caps"})
            body = self._handle_xml_error(body)
            body_holder.append(body)
            root = DefusedET.fromstring(body)
            categories: list[int] = []
            for cat_el in root.findall(".//category"):
                cat_id = cat_el.get("id")
                if cat_id is not None:
                    try:
                        categories.append(int(cat_id))
                    except (ValueError, TypeError):
                        pass
                for subcat_el in cat_el.findall("subcat"):
                    sub_id = subcat_el.get("id")
                    if sub_id is not None:
                        try:
                            categories.append(int(sub_id))
                        except (ValueError, TypeError):
                            pass
            seen: set[int] = set()
            unique_categories: list[int] = []
            for cat_id in categories:
                if cat_id not in seen:
                    seen.add(cat_id)
                    unique_categories.append(cat_id)
            movie_search_el = root.find(".//movie-search")
            params: frozenset[str] = frozenset()
            if movie_search_el is not None:
                available = movie_search_el.get("available")
                if available == "yes":
                    supported = movie_search_el.get("supportedParams")
                    if supported:
                        params = frozenset(supported.split(","))
            tv_search_el = root.find(".//tv-search")
            tv_params: frozenset[str] = frozenset()
            if tv_search_el is not None:
                available = tv_search_el.get("available")
                if available == "yes":
                    supported = tv_search_el.get("supportedParams")
                    if supported:
                        tv_params = frozenset(supported.split(","))
            return Caps(
                movie_search_params=params,
                categories=unique_categories,
                tv_search_params=tv_params,
            )

    def _parse_items(self, body: bytes) -> list[TorznabRelease]:
        """Parse release items from a Torznab XML response body."""
        root = DefusedET.fromstring(body)
        releases: list[TorznabRelease] = []
        for item in root.findall(".//channel//item"):
            try:
                release = _parse_release(item)
            except Exception:
                continue
            if release is not None:
                releases.append(release)
        return releases

    def search_movie(
        self,
        caps: Caps,
        *,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        query: str,
        categories: list[int] | None = None,
    ) -> list[TorznabRelease]:
        """Search for a movie release."""
        params: dict = {"t": "movie"}
        if "imdbid" in caps.movie_search_params and imdb_id:
            params["imdbid"] = imdb_id[2:] if imdb_id.startswith("tt") else imdb_id
        elif "tmdbid" in caps.movie_search_params and tmdb_id is not None:
            params["tmdbid"] = str(tmdb_id)
        else:
            params["t"] = "search"
            params["q"] = query
        if categories:
            params["cat"] = ",".join(str(c) for c in categories)
        with self._parsing(body_holder := []):
            body = self._get(params)
            body = self._handle_xml_error(body)
            body_holder.append(body)
            return self._parse_items(body)

    def search_tv(
        self,
        caps: Caps,
        *,
        query: str,
        imdb_id: str | None = None,
        tvdb_id: int | None = None,
        season: int | None = None,
        episode: int | None = None,
        air_date: date | None = None,
        categories: list[int] | None = None,
    ) -> list[TorznabRelease]:
        """Search for a TV release."""
        params: dict = {}
        tv_params = caps.tv_search_params
        if tv_params:
            candidate: dict = {"t": "tvsearch"}
            usable = True
            if "tvdbid" in tv_params and tvdb_id is not None:
                candidate["tvdbid"] = str(tvdb_id)
            elif "imdbid" in tv_params and imdb_id:
                candidate["imdbid"] = imdb_id[2:] if imdb_id.startswith("tt") else imdb_id
            elif "q" in tv_params:
                candidate["q"] = query
            else:
                usable = False
            if usable:
                if air_date is not None:
                    if "season" in tv_params and "ep" in tv_params:
                        candidate["season"] = str(air_date.year)
                        candidate["ep"] = f"{air_date.month:02d}/{air_date.day:02d}"
                    else:
                        usable = False
                else:
                    if season is not None:
                        if "season" in tv_params:
                            candidate["season"] = str(season)
                        else:
                            usable = False
                    if episode is not None:
                        if "ep" in tv_params:
                            candidate["ep"] = str(episode)
                        else:
                            usable = False
            if usable:
                params = candidate
        if not params:
            params = {"t": "search", "q": _tv_query_text(query, season, episode, air_date)}
        if categories:
            params["cat"] = ",".join(str(c) for c in categories)
        with self._parsing(body_holder := []):
            body = self._get(params)
            body = self._handle_xml_error(body)
            body_holder.append(body)
            return self._parse_items(body)

    def rss(self, categories: list[int] | None = None) -> list[TorznabRelease]:
        """Fetch the RSS feed (t=search with no query)."""
        params: dict = {"t": "search", "limit": "100"}
        if categories:
            params["cat"] = ",".join(str(c) for c in categories)
        with self._parsing(body_holder := []):
            body = self._get(params)
            body = self._handle_xml_error(body)
            body_holder.append(body)
            return self._parse_items(body)
