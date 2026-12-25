# E2E test

`test_movies.sh` runs a full end-to-end check of the stack in `compose.yml`:

1. Stages a fresh qBittorrent config (known WebUI password) into `.run/qbittorrent/`
   and starts the stack: `fakes` (fake indexer + fake TMDB), `qbittorrent`,
   `jellyfin`, `app` (built from the repo root).
2. Waits for the app health endpoint, a successful qBittorrent WebUI login, and
   the Jellyfin health endpoint.
3. Configures the app: first user, TMDB API key, movie root folder
   (`/data/media/movies`), the `Fakes` indexer, and the qBittorrent download
   client.
4. Runs the Jellyfin first-boot wizard, creates a Movies library on
   `/data/media/movies`, and issues an API key for the app.
5. Disables the fake indexer's normal search, creates the fake movie (TMDB id
   900001), runs RSS sync (which is the only remaining way to find the release),
   and asserts it grabbed. Then re-enables search for the remaining steps.
6. Asserts: the `.mkv` is on disk in the root folder, the title history has an
   `imported` entry, and the movie appears in the Jellyfin library.
7. Runs the Jellyfin sync: marks the imported movie played for the admin user,
   POSTs `/api/v1/media-server/sync`, and asserts the title's `jellyfin_url`
   points at the item and `watched_by` contains `admin`.

`test_series.sh` follows the same setup but for a TV series (TMDB id 900002
"E2E Show"):

1. Uses TV root `/data/media/tv`, indexer category `[5000]`, and a Jellyfin
   `Shows` library (`collectionType=tvshows`).
2. Creates the series with `monitor=all` (triggers automatic search).
3. Waits for S01E01 download to complete and import (300 s budget).
4. Asserts: one download item with `episode_label == "S01E01"`, the `.mkv` is
   on disk, E01 has a non-null `file_id` while E02 is null, history has an
   `imported` entry.
5. Wanted lists S01E02 (not yet downloaded); calendar for March 2020 shows
   E01 with status `downloaded` and E02 with status `missing`; the iCal feed
   is a valid VCALENDAR with no events (2020 aired dates outside the default
   window) and works without a session; wrong or missing token returns 401.
6. Polls Jellyfin for the episode, marks it played, runs sync
   (`matched=1, episodes=1`), and asserts E01 has a `jellyfin_url` pointing at
   the Jellyfin item, `watched_by` contains `admin` for both E01 and the series,
   while E02 has no `jellyfin_url`.

`test_requests.sh` tests the request system and role-based access control:

1. Uses the same movie setup as `test_movies.sh` (`/data/media/movies`,
   category `[2000]`, `Movies` library).
2. Configures request defaults: quality profile and root folder for movies,
   series settings with null ids and `series_monitor=all`.
3. Sets up notifications: resets the fake catcher, sets `ntfy_base_url` to
   the fakes server, and creates a webhook channel for
   `requested, grabbed, imported, available` events.
4. Creates a Jellyfin user (`jfkid`), signs in via
   `POST /api/v1/auth/jellyfin`, and asserts `role == "requester"`.
5. Sets the requester's ntfy topic to `kid-topic` via
   `PATCH /api/v1/auth/me/ntfy-topic`.
6. The requester calls `GET /api/v1/discover/trending`, asserts tmdb_id
   900001 is present, then submits a request via
   `POST /api/v1/requests` with `{tmdb_id: 900001, type: "movie"}`.
7. Waits for the download to complete and import (admin-only downloads API).
8. Polls the requester's `GET /api/v1/requests` up to 60 s until the
   request status is `available`.
9. Polls the fake catcher up to 90 s: verifies the webhook received all
   four events (`requested, grabbed, imported, available`) and that
   `kid-topic` received a `Ready to watch:` ntfy notification.
10. Asserts the requester gets 403 on `GET /api/v1/downloads` (manager-only).
11. Prints the same ALL PASS / FAILURE(S) summary.

The scripts tear the stack down (`docker compose down -v`) on exit, so runs are
repeatable.

`test_engine.sh` tests the built-in torrent engine (libtorrent) instead of
qBittorrent:

1. Starts the same stack (fakes + qBittorrent + Jellyfin + app) plus the
   `engine` service, and waits for the engine's health endpoint.
2. Configures the app: first user, TMDB API key, movie root folder, the
   `Fakes` indexer, and the qBittorrent download client (as baseline).
3. Switches the download client to the embedded engine
   (`kind: "embedded"`, base URL `http://engine:8081`).
4. Tests the engine connection and asserts the version contains `libtorrent`.
5. Copies the seed file into the engine's download directory
   (`/data/torrents/all-togetharr/`).
6. Creates the fake movie (TMDB id 900001), which triggers automatic search
   and grab via the engine.
7. Waits for the download to complete and be imported.
8. Asserts: the `.mkv` is on disk, it is a hardlink of the engine's torrent
   file (same inode), the title history has an `imported` entry, and the
   engine still reports the torrent as `completed`.
9. Prints the same ALL PASS / FAILURE(S) summary.

Note: qBittorrent and Jellyfin are still started in the stack for the engine
test (the app config step sets up qBittorrent as the download client first,
then switches to the engine). Jellyfin's wizard is skipped since it is not
needed to validate the engine flow.

`test_cardigann.sh` exercises definition-based (Cardigann) indexers against
the fake trackers in the `fakes` service (custom definitions uploaded through
the API; the Jellyfin wizard is skipped):

1. Starts the stack and configures the app as in `test_movies.sh`, then
   disables the built-in Torznab `Fakes` indexer so only Cardigann definitions
   can find releases.
2. Case 1 (public definition): uploads `e2etracker.yml` as a custom definition,
   creates the `E2E Tracker` indexer and asserts its saved test passes. Creates
   the movie (TMDB 900001); the automatic search grabs a release (if none
   appears in 30 s it grabs the accepted release manually), and a refreshed
   releases list contains `E2E.Movie.2020.1080p.BluRay.x264-E2E` from
   `E2E Tracker` with `accepted == true`.
3. Waits for the import, then asserts the `.mkv` is on disk, the download item
   name is the release name, and the fake tracker served the `.torrent`.
4. Case 2 (login-protected definition): uploads `e2etracker-login.yml`. A draft
   test with a wrong password returns `ok == false` and the fake tracker
   records a failed login.
5. Creates `E2E Tracker (login)` with the right credentials, asserts its saved
   test passes, disables the public indexer, and remembers the fake tracker's
   login count `L1`.
6. A refreshed search returns the movie from the login indexer with
   `ok == true`; after `GET /control/tracker/expire` (`sessions == 0`) the next
   search still returns it with `ok == true`, and the login count is exactly
   `L1 + 1` (one automatic re-login).
7. Asserts the tracker password is absent from the indexers API and the app
   logs, and the wrong password is absent from the app logs, then prints the
   assertion count and the same ALL PASS / FAILURE(S) summary.

## Requirements

- Docker with the compose plugin
- ~1.5 GB of images on first run (qBittorrent, Jellyfin, and the app build
  stages); subsequent runs reuse the local images

## Usage

```sh
docker/e2e/test_movies.sh
docker/e2e/test_series.sh
docker/e2e/test_cardigann.sh
```

`test_movies.sh` and `test_series.sh` share a common setup library (`lib.sh`).
Both scripts follow the same initial steps — qBittorrent config staging, stack
start, health checks, app configuration (auth, TMDB key, indexer, download
client), and Jellyfin wizard (first-boot, library, API key) — then diverge on
the title-specific assertions.

The Jellyfin image is configurable via `JELLYFIN_IMAGE` (default
`jellyfin/jellyfin:10.10.7`). To run against Jellyfin 12.x:

```sh
JELLYFIN_IMAGE=jellyfin/jellyfin:latest docker/e2e/test_movies.sh
```

- `KEEP=1 docker/e2e/test_movies.sh` leaves the stack running afterwards
  (ports: app `127.0.0.1:18090`, qBittorrent `127.0.0.1:18091`,
  Jellyfin `127.0.0.1:18096`).
- Scratch files live in `docker/e2e/.run/` (gitignored).
- Typical duration: a few minutes (the download itself is a 1 MiB seed; most of
  the time is image pulls/build and the Jellyfin scan).
