"""Fake TMDB + Torznab server for the all-togetharr end-to-end docker test.

Python 3.12 standard library only.

Env config:
  PORT       listen port (default 8000)
  SEED_DIR   directory for the dummy seed file (default /seed)
  PUBLIC_URL public base URL used in enclosure links (default http://fakes:8000)
"""

import hashlib
import html
import json
import os
import re
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

RELEASE_NAME = "E2E.Movie.2020.1080p.BluRay.x264-E2E"
SEED_NAME = RELEASE_NAME + ".mkv"
SEED_SIZE = 1024 * 1024  # 1 MiB
ADVERTISED_SIZE = 2 * 1024**3  # size the indexer reports in RSS (not the real file size)
PIECE_LENGTH = 262144
TORRENT_FILE = "e2e.torrent"

EPISODE_RELEASE_NAME = "E2E.Show.S01E01.1080p.WEB-DL.x264-E2E"
EPISODE_SEED_NAME = EPISODE_RELEASE_NAME + ".mkv"
EPISODE_SEED_SIZE = 1024 * 1024  # 1 MiB
EPISODE_ADVERTISED_SIZE = 1536 * 1024**2  # 1.5 GiB
EPISODE_TORRENT_FILE = "e2e-show.torrent"

# Fake Cardigann tracker: a public site and a login-protected one.
TRACKER_PUBLIC_PREFIX = "/tracker/"
TRACKER_LOGIN_PREFIX = "/tracker-login/"
TRACKER_USERNAME = "e2e-user"
TRACKER_PASSWORD = "e2e-tracker-pass"
TRACKER_SESSION_COOKIE = "e2e_session"
DEFINITIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "definitions")
# (release name, site category id, size text, details id, download id)
TRACKER_ROWS = (
    (RELEASE_NAME, "1", "2.0 GB", "1", "1"),
    (EPISODE_RELEASE_NAME, "2", "1.5 GB", "2", "2"),
)
_DEFINITION_ID = re.compile(r"[A-Za-z0-9._-]+")


def _row_matches(keyword: str, release_name: str) -> bool:
    """True when every whitespace token of ``keyword`` is in the release name.

    The release name is compared with dots treated as spaces, case-insensitively.
    An empty keyword matches every row.
    """
    if not keyword or not keyword.strip():
        return True
    haystack = release_name.replace(".", " ").lower()
    return all(token.lower() in haystack for token in keyword.split())


def _login_page(error: str | None = None) -> bytes:
    error_html = f'<div class="error">{html.escape(error)}</div>' if error else ""
    return f"""<!doctype html>
<html><head><title>Login</title></head><body>
{error_html}
<form method="post" action="login">
<input type="text" name="username" placeholder="Username">
<input type="password" name="password" placeholder="Password">
<button type="submit">Login</button>
</form>
</body></html>
""".encode()


def _browse_page(rows, *, logged_in: bool) -> bytes:
    logout = '<a href="logout">Log out</a>' if logged_in else ""
    row_html = ""
    for name, category, size, details_id, download_id in rows:
        row_html += (
            "<tr>"
            f'<td class="cat" data-cat="{category}">{category}</td>'
            f'<td class="name"><a href="details/{details_id}">{html.escape(name)}</a></td>'
            f'<td class="dl"><a href="download/{download_id}.torrent">Download</a></td>'
            f'<td class="size">{size}</td>'
            f'<td class="seeders">{_SEEDERS}</td>'
            f'<td class="leechers">{_PEERS}</td>'
            '<td class="date">2024-01-01</td>'
            "</tr>"
        )
    return f"""<!doctype html>
<html><head><title>E2E Tracker</title></head><body>
{logout}
<table id="torrents"><tbody>
{row_html}</tbody></table>
</body></html>
""".encode()

_TMDB_MOVIE_ID = 900001
_TMDB_IMDB_ID = "tt9000001"
_TMDB_TITLE = "E2E Movie"
_TMDB_RELEASE_DATE = "2020-05-01"
_TMDB_RUNTIME = 100
_TMDB_OVERVIEW = "A deterministic movie for all-togetharr end-to-end tests."

_TMDB_TV_ID = 900002
_TMDB_TV_IMDB_ID = "tt9000002"
_TMDB_TV_TVDB_ID = 900002
_TMDB_TV_TITLE = "E2E Show"
_TMDB_TV_FIRST_AIR_DATE = "2020-03-01"
_TMDB_TV_RUNTIME = 45
_TMDB_TV_OVERVIEW = "A deterministic TV show for all-togetharr end-to-end tests."

_TORZNAB_NS = "http://torznab.com/schemas/2005/feed"
_PUB_DATE = "Mon, 01 Jan 2024 00:00:00 +0000"
_SEEDERS = "50"
_PEERS = "50"

_TMDB_404 = json.dumps(
    {
        "status_code": 34,
        "status_message": "The resource you requested could not be found.",
        "success": False,
    }
).encode("utf-8")


def bencode(value: object) -> bytes:
    """Encode an int/bytes/str/list/dict value as bencode."""
    if isinstance(value, bool):
        raise TypeError("cannot bencode bool")
    if isinstance(value, int):
        return b"i" + str(value).encode("ascii") + b"e"
    if isinstance(value, str):
        data = value.encode("utf-8")
        return str(len(data)).encode("ascii") + b":" + data
    if isinstance(value, bytes):
        return str(len(value)).encode("ascii") + b":" + value
    if isinstance(value, list):
        return b"l" + b"".join(bencode(item) for item in value) + b"e"
    if isinstance(value, dict):
        items = sorted(
            value.items(),
            key=lambda kv: kv[0].encode("utf-8") if isinstance(kv[0], str) else kv[0],
        )
        out = b"d"
        for key, item in items:
            if isinstance(key, str):
                key = key.encode("utf-8")
            out += bencode(key) + bencode(item)
        return out + b"e"
    raise TypeError(f"cannot bencode {type(value)!r}")


def _xml_escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def make_seed_file(seed_dir: str, name: str = SEED_NAME, size: int = SEED_SIZE,
                   unit: bytes = b"all-togetharr-e2e\n") -> str:
    """Write the deterministic dummy file unless one already exists."""
    os.makedirs(seed_dir, exist_ok=True)
    path = os.path.join(seed_dir, name)
    if os.path.exists(path) and os.path.getsize(path) == size:
        return path
    data = (unit * (size // len(unit) + 1))[:size]
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def build_torrent(seed_path: str, announce: str) -> bytes:
    """Build a single-file v1 torrent for the seed file."""
    with open(seed_path, "rb") as handle:
        data = handle.read()
    pieces = b""
    for offset in range(0, len(data), PIECE_LENGTH):
        pieces += hashlib.sha1(data[offset : offset + PIECE_LENGTH]).digest()
    info = {
        "length": len(data),
        "name": os.path.basename(seed_path),
        "piece length": PIECE_LENGTH,
        "pieces": pieces,
        "private": 1,
    }
    return bencode({"announce": announce, "info": info})


class _Handler(BaseHTTPRequestHandler):
    server_version = "E2EFakes/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        print(f"{self.address_string()} {format % args}", flush=True)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_extra(
        self, status: int, body: bytes, content_type: str, headers: dict[str, str]
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        query = {key: value[0] for key, value in parse_qs(parsed.query).items()}
        if path == "/health":
            self._send(200, b"ok", "text/plain; charset=utf-8")
        elif path == f"/torrents/{TORRENT_FILE}":
            self._send(200, self.server.torrent_bytes, "application/x-bittorrent")
        elif path == f"/torrents/{EPISODE_TORRENT_FILE}":
            self._send(200, self.server.episode_torrent_bytes, "application/x-bittorrent")
        elif path.startswith("/3/"):
            self._tmdb(path)
        elif path.startswith("/api"):
            self._torznab(query)
        elif path == "/caught":
            items = self.server.caught_items(query.get("prefix"))
            body = json.dumps({"items": items}).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/control/search":
            raw = query.get("enabled", "1")
            enabled = raw != "0"
            self.server.search_enabled = enabled
            self._send(200, b"ok", "text/plain; charset=utf-8")
        elif path == "/control/reset-caught":
            self.server.reset_caught()
            self._send(200, b"ok", "text/plain; charset=utf-8")
        elif path.startswith((TRACKER_PUBLIC_PREFIX, TRACKER_LOGIN_PREFIX)):
            self._tracker(path, query)
        elif path.startswith("/cardigann/"):
            self._cardigann(path)
        elif path == "/control/tracker/expire":
            self.server.tracker_expire()
            self._send(200, b"ok", "text/plain; charset=utf-8")
        elif path == "/control/tracker/state":
            body = json.dumps(self.server.tracker_state()).encode("utf-8")
            self._send(200, body, "application/json")
        else:
            self._send(404, b'{"error": "not found"}', "application/json")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/tracker-login/login":
            self._tracker_login()
            return
        if not path.startswith("/catch/"):
            self._send(404, b'{"error": "not found"}', "application/json")
            return
        length = 0
        raw_length = self.headers.get("Content-Length")
        if raw_length:
            try:
                length = max(int(raw_length), 0)
            except ValueError:
                length = 0
        raw = self.rfile.read(length) if length else b""
        self.server.record_caught(
            {
                "path": self.path,
                "title": self.headers.get("Title"),
                "content_type": self.headers.get("Content-Type"),
                "body": raw.decode("utf-8", errors="replace"),
            }
        )
        self._send(200, b'{"ok": true}', "application/json")

    # -- fake Cardigann tracker ---------------------------------------

    def _read_body(self) -> bytes:
        length = 0
        raw_length = self.headers.get("Content-Length")
        if raw_length:
            try:
                length = max(int(raw_length), 0)
            except ValueError:
                length = 0
        return self.rfile.read(length) if length else b""

    def _session_token(self) -> str | None:
        header = self.headers.get("Cookie") or ""
        for part in header.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == TRACKER_SESSION_COOKIE:
                return value
        return None

    def _tracker_login(self) -> None:
        raw = self._read_body()
        form = {
            key: values[0]
            for key, values in parse_qs(raw.decode("utf-8", errors="replace")).items()
        }
        token = self.server.tracker_login(
            form.get("username", ""), form.get("password", "")
        )
        if token is None:
            self._send(
                200, _login_page("Invalid username or password"),
                "text/html; charset=utf-8",
            )
            return
        body = _browse_page(TRACKER_ROWS, logged_in=True)
        self._send_extra(
            200, body, "text/html; charset=utf-8",
            {"Set-Cookie": f"{TRACKER_SESSION_COOKIE}={token}; Path=/"},
        )

    def _tracker(self, path: str, query: dict[str, str]) -> None:
        if path.startswith(TRACKER_LOGIN_PREFIX):
            prefix = TRACKER_LOGIN_PREFIX
            login_site = True
        else:
            prefix = TRACKER_PUBLIC_PREFIX
            login_site = False
        rest = path[len(prefix):]
        authorized = not login_site or self.server.tracker_has_session(
            self._session_token()
        )

        if rest == "browse":
            self.server.tracker_note_search()
            if not authorized:
                self._send(200, _login_page(), "text/html; charset=utf-8")
                return
            keyword = query.get("q", "")
            rows = [row for row in TRACKER_ROWS if _row_matches(keyword, row[0])]
            self._send(
                200, _browse_page(rows, logged_in=login_site),
                "text/html; charset=utf-8",
            )
            return

        if rest.startswith("download/"):
            if not authorized:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            name = rest[len("download/"):]
            if name == "1.torrent":
                data = self.server.torrent_bytes
            elif name == "2.torrent":
                data = self.server.episode_torrent_bytes
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            self.server.tracker_note_download()
            self._send(200, data, "application/x-bittorrent")
            return

        if rest.startswith("details/"):
            if not authorized:
                self._send(403, b"forbidden", "text/plain; charset=utf-8")
                return
            number = html.escape(rest[len("details/"):])
            body = f"<html><body><h1>Details {number}</h1></body></html>".encode()
            self._send(200, body, "text/html; charset=utf-8")
            return

        if rest == "logout":
            self._send(200, b"logged out", "text/plain; charset=utf-8")
            return

        self._send(404, b"not found", "text/plain; charset=utf-8")

    def _cardigann(self, path: str) -> None:
        name = path[len("/cardigann/"):]
        if not name.endswith(".yml"):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        base = name[: -len(".yml")]
        if (
            not _DEFINITION_ID.fullmatch(base)
            or base.startswith(".")
            or ".." in base
        ):
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        file_path = os.path.join(DEFINITIONS_DIR, base + ".yml")
        try:
            with open(file_path, "rb") as handle:
                data = handle.read()
        except OSError:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._send(200, data, "text/yaml; charset=utf-8")

    def _tmdb(self, path: str) -> None:
        if path == "/3/trending/all/week":
            body = json.dumps(self.server.tmdb_trending()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/movie/popular":
            body = json.dumps(self.server.tmdb_movie_popular()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/movie/upcoming":
            body = json.dumps(self.server.tmdb_movie_upcoming()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/discover/movie":
            body = json.dumps(self.server.tmdb_discover_movie()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/tv/popular":
            body = json.dumps(self.server.tmdb_tv_popular()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/tv/on_the_air":
            body = json.dumps(self.server.tmdb_tv_on_the_air()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/discover/tv":
            body = json.dumps(self.server.tmdb_discover_tv()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/genre/movie/list":
            body = json.dumps(self.server.tmdb_genre_movie_list()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/genre/tv/list":
            body = json.dumps(self.server.tmdb_genre_tv_list()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/search/movie":
            body = json.dumps(self.server.tmdb_search_movie()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == "/3/search/tv":
            body = json.dumps(self.server.tmdb_search_tv()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path.startswith("/3/movie/"):
            parts = path.split("/3/movie/", 1)
            if len(parts) == 2:
                suffix = parts[1]
                if suffix == str(_TMDB_MOVIE_ID):
                    body = json.dumps(self.server.tmdb_movie_details()).encode("utf-8")
                    self._send(200, body, "application/json")
                elif suffix == str(_TMDB_MOVIE_ID) + "/release_dates":
                    body = json.dumps(self.server.tmdb_movie_release_dates()).encode("utf-8")
                    self._send(200, body, "application/json")
                else:
                    self._send(404, _TMDB_404, "application/json")
            else:
                self._send(404, _TMDB_404, "application/json")
        elif path == f"/3/tv/{_TMDB_TV_ID}":
            body = json.dumps(self.server.tmdb_tv_details()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path == f"/3/tv/{_TMDB_TV_ID}/season/1":
            body = json.dumps(self.server.tmdb_tv_season_1()).encode("utf-8")
            self._send(200, body, "application/json")
        elif path.startswith("/3/tv/"):
            self._send(404, _TMDB_404, "application/json")
        else:
            self._send(404, _TMDB_404, "application/json")

    def _torznab(self, query: dict) -> None:
        if query.get("t") == "caps":
            self._send(200, self.server.caps_xml(), "application/xml; charset=utf-8")
        elif query.get("t") == "tvsearch":
            self._send(200, self.server.tvsearch_xml(query), "application/xml; charset=utf-8")
        elif (
            query.get("t") == "search"
            and "q" not in query
            and "imdbid" not in query
            and "tmdbid" not in query
        ):
            self._send(200, self.server.search_xml(), "application/xml; charset=utf-8")
        elif self.server.search_enabled:
            self._send(200, self.server.search_xml(), "application/xml; charset=utf-8")
        else:
            self._send(200, self.server.empty_search_xml(), "application/xml; charset=utf-8")


class FakeServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, port: int, seed_dir: str, public_url: str) -> None:
        # socket.getfqdn("0.0.0.0") does a reverse DNS lookup that can hang
        # for seconds; server_name only feeds the Server header.
        _getfqdn = socket.getfqdn
        socket.getfqdn = lambda name: name
        try:
            super().__init__(("0.0.0.0", port), _Handler)
        finally:
            socket.getfqdn = _getfqdn
        self.seed_dir = seed_dir
        self.public_url = public_url.rstrip("/")
        self.seed_path = make_seed_file(seed_dir)
        self.torrent_bytes = build_torrent(self.seed_path, f"{self.public_url}/announce")
        self.episode_seed_path = make_seed_file(
            seed_dir, EPISODE_SEED_NAME, EPISODE_SEED_SIZE,
            unit=b"all-togetharr-e2e-show\n",
        )
        self.episode_torrent_bytes = build_torrent(
            self.episode_seed_path, f"{self.public_url}/announce",
        )
        self.search_enabled = True
        self.caught: list[dict] = []
        self.caught_lock = threading.Lock()
        self.tracker_lock = threading.Lock()
        self.tracker_sessions: set[str] = set()
        self.tracker_logins = 0
        self.tracker_failed_logins = 0
        self.tracker_searches = 0
        self.tracker_downloads = 0

    def record_caught(self, entry: dict) -> None:
        with self.caught_lock:
            self.caught.append(entry)

    def caught_items(self, prefix: str | None = None) -> list[dict]:
        with self.caught_lock:
            items = list(self.caught)
        if prefix:
            items = [entry for entry in items if entry["path"].startswith(prefix)]
        return items

    def reset_caught(self) -> None:
        with self.caught_lock:
            self.caught.clear()

    def tracker_state(self) -> dict:
        with self.tracker_lock:
            return {
                "logins": self.tracker_logins,
                "failed_logins": self.tracker_failed_logins,
                "sessions": len(self.tracker_sessions),
                "searches": self.tracker_searches,
                "downloads": self.tracker_downloads,
            }

    def tracker_expire(self) -> None:
        with self.tracker_lock:
            self.tracker_sessions.clear()

    def tracker_has_session(self, token: str | None) -> bool:
        if not token:
            return False
        with self.tracker_lock:
            return token in self.tracker_sessions

    def tracker_login(self, username: str, password: str) -> str | None:
        """Record a login attempt; return a new session token on success."""
        with self.tracker_lock:
            if username == TRACKER_USERNAME and password == TRACKER_PASSWORD:
                token = secrets.token_hex(16)
                self.tracker_sessions.add(token)
                self.tracker_logins += 1
                return token
            self.tracker_failed_logins += 1
            return None

    def tracker_note_search(self) -> None:
        with self.tracker_lock:
            self.tracker_searches += 1

    def tracker_note_download(self) -> None:
        with self.tracker_lock:
            self.tracker_downloads += 1

    def _movie_item(self) -> dict:
        return {
            "adult": False,
            "backdrop_path": None,
            "genre_ids": [35],
            "id": _TMDB_MOVIE_ID,
            "original_language": "en",
            "original_title": _TMDB_TITLE,
            "overview": _TMDB_OVERVIEW,
            "popularity": 1.0,
            "poster_path": None,
            "release_date": _TMDB_RELEASE_DATE,
            "title": _TMDB_TITLE,
            "video": False,
            "vote_average": 7.0,
            "vote_count": 42,
        }

    def _show_item(self) -> dict:
        return {
            "adult": False,
            "backdrop_path": None,
            "genre_ids": [18],
            "id": _TMDB_TV_ID,
            "original_language": "en",
            "original_name": _TMDB_TV_TITLE,
            "overview": _TMDB_TV_OVERVIEW,
            "popularity": 1.0,
            "poster_path": None,
            "first_air_date": _TMDB_TV_FIRST_AIR_DATE,
            "name": _TMDB_TV_TITLE,
            "vote_average": 7.0,
            "vote_count": 42,
        }

    def tmdb_search_movie(self) -> dict:
        return {
            "page": 1,
            "results": [self._movie_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_movie_details(self) -> dict:
        return {
            "adult": False,
            "id": _TMDB_MOVIE_ID,
            "imdb_id": _TMDB_IMDB_ID,
            "original_title": _TMDB_TITLE,
            "overview": _TMDB_OVERVIEW,
            "poster_path": None,
            "release_date": _TMDB_RELEASE_DATE,
            "runtime": _TMDB_RUNTIME,
            "status": "Released",
            "title": _TMDB_TITLE,
            "external_ids": {
                "imdb_id": _TMDB_IMDB_ID,
                "wikidata_id": None,
                "facebook_id": None,
            },
            "release_dates": {
                "results": [
                    {
                        "iso_3166_1": "US",
                        "release_dates": [
                            {
                                "certification": "",
                                "descriptors": [],
                                "iso_639_1": "",
                                "note": "",
                                "release_date": "2020-05-01T00:00:00.000Z",
                                "type": 3,
                            },
                            {
                                "certification": "",
                                "descriptors": [],
                                "iso_639_1": "",
                                "note": "",
                                "release_date": "2020-06-01T00:00:00.000Z",
                                "type": 4,
                            },
                        ],
                    }
                ],
            },
        }

    def tmdb_movie_release_dates(self) -> dict:
        return {
            "id": _TMDB_MOVIE_ID,
            "results": [
                {
                    "iso_3166_1": "US",
                    "release_dates": [
                        {
                            "certification": "",
                            "descriptors": [],
                            "iso_639_1": "",
                            "note": "",
                            "release_date": "2020-05-01T00:00:00.000Z",
                            "type": 3,
                        },
                        {
                            "certification": "",
                            "descriptors": [],
                            "iso_639_1": "",
                            "note": "",
                            "release_date": "2020-06-01T00:00:00.000Z",
                            "type": 4,
                        },
                    ],
                }
            ],
        }

    def caps_xml(self) -> bytes:
        title = _xml_escape("E2EFakes")
        link = _xml_escape(self.public_url)
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="{_TORZNAB_NS}">
  <channel>
    <title>{title}</title>
    <link>{link}</link>
    <description>Fake indexer for all-togetharr end-to-end tests</description>
    <language>en-us</language>
    <pubDate>{_PUB_DATE}</pubDate>
    <torznab:capabilities>
      <search available="yes" supportedParams="q,imdbid,tmdbid"/>
      <movie-search available="yes" supportedParams="q,imdbid,tmdbid"/>
      <tv-search available="yes" supportedParams="q,season,ep,tvdbid"/>
      <categories>
        <category id="2000" name="Movies">
          <category id="2010" name="HD - Movies"/>
        </category>
        <category id="5000" name="TV"/>
      </categories>
    </torznab:capabilities>
  </channel>
</rss>
"""
        return xml.encode("utf-8")

    def search_xml(self) -> bytes:
        attrs = [
            ("imdbid", _TMDB_IMDB_ID[2:]),
            ("tmdbid", str(_TMDB_MOVIE_ID)),
        ]
        xml = self._item_xml(
            RELEASE_NAME, TORRENT_FILE, str(ADVERTISED_SIZE), "2010", attrs,
        )
        return xml.encode("utf-8")

    def empty_search_xml(self) -> bytes:
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="{_TORZNAB_NS}">
  <channel>
    <title>E2EFakes Search</title>
    <link>{_xml_escape(self.public_url)}</link>
    <description>Fake indexer search results</description>
    <language>en-us</language>
    <pubDate>{_PUB_DATE}</pubDate>
  </channel>
</rss>
"""
        return xml.encode("utf-8")

    def _item_xml(self, title: str, torrent_file: str, size: str,
                  category: str, attrs: list[tuple[str, str]]) -> str:
        url = _xml_escape(f"{self.public_url}/torrents/{torrent_file}")
        info_url = _xml_escape(f"{self.public_url}/info/{torrent_file}")
        attr_lines = [
            f'      <torznab:attr name="seeders" value="{_SEEDERS}"/>',
            f'      <torznab:attr name="peers" value="{_PEERS}"/>',
            f'      <torznab:attr name="size" value="{size}"/>',
        ]
        for name, value in attrs:
            attr_lines.append(
                f'      <torznab:attr name="{name}" value="{value}"/>',
            )
        attr_lines += [
            f'      <torznab:attr name="category" value="{category}"/>',
            '      <torznab:attr name="downloadvolumefactor" value="1"/>',
            '      <torznab:attr name="uploadvolumefactor" value="1"/>',
            f'      <torznab:attr name="info_url" value="{info_url}"/>',
        ]
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="{_TORZNAB_NS}">
  <channel>
    <title>E2EFakes Search</title>
    <link>{_xml_escape(self.public_url)}</link>
    <description>Fake indexer search results</description>
    <language>en-us</language>
    <pubDate>{_PUB_DATE}</pubDate>
    <item>
      <title>{_xml_escape(title)}</title>
      <guid>{url}</guid>
      <link>{url}</link>
      <pubDate>{_PUB_DATE}</pubDate>
      <size>{size}</size>
      <enclosure url="{url}" length="{size}" type="application/x-bittorrent"/>
{chr(10).join(attr_lines)}
    </item>
  </channel>
</rss>
"""

    def tmdb_search_tv(self) -> dict:
        return {
            "page": 1,
            "results": [self._show_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_trending(self) -> dict:
        return {
            "page": 1,
            "results": [
                {**self._movie_item(), "media_type": "movie"},
                {**self._show_item(), "media_type": "tv"},
            ],
            "total_pages": 1,
            "total_results": 2,
        }

    def tmdb_movie_popular(self) -> dict:
        return {
            "page": 1,
            "results": [self._movie_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_movie_upcoming(self) -> dict:
        return {
            "page": 1,
            "results": [self._movie_item()],
            "total_pages": 1,
            "total_results": 1,
            "dates": {"maximum": "2020-06-01", "minimum": "2020-05-01"},
        }

    def tmdb_discover_movie(self) -> dict:
        return {
            "page": 1,
            "results": [self._movie_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_tv_popular(self) -> dict:
        return {
            "page": 1,
            "results": [self._show_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_tv_on_the_air(self) -> dict:
        return {
            "page": 1,
            "results": [self._show_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_discover_tv(self) -> dict:
        return {
            "page": 1,
            "results": [self._show_item()],
            "total_pages": 1,
            "total_results": 1,
        }

    def tmdb_genre_movie_list(self) -> dict:
        return {"genres": [{"id": 35, "name": "Comedy"}]}

    def tmdb_genre_tv_list(self) -> dict:
        return {"genres": [{"id": 18, "name": "Drama"}]}

    def tmdb_tv_details(self) -> dict:
        return {
            "adult": False,
            "id": _TMDB_TV_ID,
            "name": _TMDB_TV_TITLE,
            "overview": _TMDB_TV_OVERVIEW,
            "poster_path": None,
            "first_air_date": _TMDB_TV_FIRST_AIR_DATE,
            "runtime": [_TMDB_TV_RUNTIME],
            "status": "Ended",
            "number_of_seasons": 1,
            "number_of_episodes": 2,
            "seasons": [
                {
                    "air_date": _TMDB_TV_FIRST_AIR_DATE,
                    "episode_count": 2,
                    "id": 9000021,
                    "name": "Season 1",
                    "overview": "",
                    "poster_path": None,
                    "season_number": 1,
                }
            ],
            "external_ids": {
                "imdb_id": _TMDB_TV_IMDB_ID,
                "tvdb_id": _TMDB_TV_TVDB_ID,
                "wikidata_id": None,
                "facebook_id": None,
            },
        }

    def tmdb_tv_season_1(self) -> dict:
        return {
            "_id": "ep1",
            "air_date": _TMDB_TV_FIRST_AIR_DATE,
            "episodes": [
                {
                    "air_date": _TMDB_TV_FIRST_AIR_DATE,
                    "episode_number": 1,
                    "id": 9000211,
                    "name": "Pilot",
                    "overview": "The first episode.",
                    "runtime": _TMDB_TV_RUNTIME,
                    "season_number": 1,
                    "still_path": "/still1.jpg",
                },
                {
                    "air_date": "2020-03-08",
                    "episode_number": 2,
                    "id": 9000212,
                    "name": "Second",
                    "overview": "The second episode.",
                    "runtime": _TMDB_TV_RUNTIME,
                    "season_number": 1,
                    "still_path": "/still2.jpg",
                },
            ],
            "id": 9000021,
            "name": "Season 1",
            "overview": "",
            "poster_path": None,
            "season_number": 1,
        }

    def tvsearch_xml(self, query: dict) -> bytes:
        ep = query.get("ep")
        if ep is not None and ep != "1":
            return self.empty_search_xml()
        if not self.search_enabled:
            return self.empty_search_xml()
        attrs = [
            ("tvdbid", str(_TMDB_TV_TVDB_ID)),
            ("imdbid", _TMDB_TV_IMDB_ID[2:]),
        ]
        xml = self._item_xml(
            EPISODE_RELEASE_NAME, EPISODE_TORRENT_FILE,
            str(EPISODE_ADVERTISED_SIZE), "5040", attrs,
        )
        return xml.encode("utf-8")


def make_server(port: int, seed_dir: str, public_url: str) -> FakeServer:
    return FakeServer(port, seed_dir, public_url)


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    seed_dir = os.environ.get("SEED_DIR", "/seed")
    public_url = os.environ.get("PUBLIC_URL", "http://fakes:8000")
    server = make_server(port, seed_dir, public_url)
    print(
        f"fake tmdb+torznab listening on :{server.server_address[1]} "
        f"seed={server.seed_path} public={server.public_url}",
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
