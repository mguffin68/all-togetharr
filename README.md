# All-Togetharr

All-Togetharr is a single self-hosted web app, shipped as one Docker image, that replaces the Sonarr, Radarr, Prowlarr, qBittorrent, Seerr and Jellyfin web UIs with one library, one queue and one request flow. It targets a single household server and keeps compatibility with the existing *arr ecosystem so migration is incremental, not a rip-and-replace.

- One canonical media catalog (series, seasons, episodes, movies, files) that every feature reads and writes
- One request-to-playback pipeline with a single status per title: Requested → Approved → Searching → Downloading → Importing → Available
- One queue and one search/grab flow, with quality profiles, custom formats and rejection reasons shown per grab
- One request flow (TMDB discovery with region and language filters, auto-approved movie and per-season series requests, household roles, and local, Jellyfin or Silo sign-in)
- One activity timeline per title (requested by → grabbed from → downloaded → imported → scanned into your media server → watched)
- One installable Phone PWA (`/m/`) for Discover and Library, plus a release calendar with a subscribable iCal feed

All-Togetharr drives your active media server, Jellyfin or Silo, through its API (targeted library scans on import, availability and watched-state sync, and "Play in Jellyfin" or "Play in Silo" deep links for movies, series and episodes) and includes an embedded direct-play browser player for browser-compatible movies with resume and watch-progress sync, Continue Watching and Now Playing. It does not transcode; unsupported formats fall back to opening in your media server.

## Quick start (Docker)

You need a machine with Docker and the Compose plugin. No build is needed: the app and its built-in torrent engine run from the same ready-made image, `ghcr.io/mguffin68/all-togetharr`.

1. Make a folder for the stack, then save [docker/compose.example.yml](docker/compose.example.yml) in it as `compose.yml` and [docker/.env.example](docker/.env.example) as `.env` next to it:

   ```sh
   mkdir all-togetharr
   cd all-togetharr
   curl -fsSL -o compose.yml https://raw.githubusercontent.com/mguffin68/all-togetharr/main/docker/compose.example.yml
   curl -fsSL -o .env https://raw.githubusercontent.com/mguffin68/all-togetharr/main/docker/.env.example
   ```

   Both services in `compose.yml` read `PUID`, `PGID`, `TZ`, `DATA_DIR` and `ENGINE_TOKEN` from this one `.env` file.

2. Generate a secret and put its output in `.env` after `ENGINE_TOKEN=`. Both containers read the same value:

   ```sh
   openssl rand -hex 32
   ```

3. In `.env`, set `PUID` and `PGID` to your own user and group (`id -u` and `id -g`), set `TZ` to your timezone, and set `DATA_DIR` to the folder that will hold torrents and media. The defaults (`1000`, `1000`, `Etc/UTC`, `/srv/data`) match the compose example. You only need to edit this one file.

4. Start the stack, check that both containers are healthy, and open `http://<host>:8080`:

   ```sh
   docker compose up -d
   docker compose ps
   ```

The app serves the web UI and the API on port **8080** (health check at `/api/health`). The app needs two volumes:

- `./config:/config` — the SQLite database and the secret key (settings live in the database; logs go to stdout)
- `${DATA_DIR:-/srv/data}:/data` — one root holding `torrents/` and `media/` on the same filesystem, so imports can hardlink instead of copy

The `engine` service mounts the same `/data` volume plus its own `./engine-config:/config` (engine state and resume files), and publishes **6881** (TCP and UDP) for torrent peers; its 8081 API stays on the compose network. Both services use the same values from `.env`.

On first run no users exist, so the app shows **"Create the admin account"**. Enter a name and a password (at least 8 characters) and create the account. The app signs you in and walks you through a guided setup in order: TMDB key, download client, indexers, root folders, and an optional media server. Each step can be skipped and finished later from Home. Missing media folders inside `/data` can be created from the app.

### Before you open it to others

The first visitor creates the admin account, so finish that step before anyone else reaches the app. Port **8080** serves plain HTTP on every network interface: do not expose it directly to the internet. Put an HTTPS reverse proxy in front of it and set `COOKIE_SECURE=true` in `.env` when you make it reachable beyond your own network.

### Upgrading

1. Stop the stack and copy `config/` and `engine-config/` somewhere safe:

   ```sh
   docker compose down
   cp -a config config.backup-$(date +%F)
   cp -a engine-config engine-config.backup-$(date +%F)
   ```

2. Pull the new image and start the stack:

   ```sh
   docker compose pull
   docker compose up -d
   ```

The database upgrades itself at startup. A newer database may not open in an older image, so going back means stopping the stack and restoring the copies you made. To stay on one version, use for example `:1.0.2` in both `image:` lines.

### Building it yourself

To build the image from source instead of using the published one:

```sh
git clone https://github.com/mguffin68/all-togetharr.git
cd all-togetharr
docker build --build-arg GIT_SHA=$(git rev-parse --short HEAD) -f docker/Dockerfile -t all-togetharr:local .
```

Then set `image: all-togetharr:local` in both services of `compose.yml`. `GIT_SHA` is baked into the image and shown on the System page, under About.

## Configuration

Key environment variables for the app and built-in engine are listed below. Everything else (indexers, quality profiles, root folders, the download client, your media server, notifications, requests, users) is set in the UI under **Settings**.

Torrent indexers are built in: add them from **Settings > Indexers > Add indexer**, and Prowlarr is not required. Torznab stays available for Jackett or an existing Prowlarr. See [docs/indexers.md](docs/indexers.md) for the catalogue, custom definitions, FlareSolverr and the Prowlarr import.

| Variable | Default | Purpose |
| --- | --- | --- |
| `PUID` | `1000` | UID the app runs as inside the container |
| `PGID` | `1000` | GID the app runs as inside the container |
| `UMASK` | `022` | Octal umask applied to files the app creates |
| `TZ` | `Etc/UTC` | Timezone for logs and scheduling (set it in `.env` next to `compose.yml`) |
| `ENGINE_TOKEN` | — | Shared secret for the built-in engine and the app (set it in `.env` next to `compose.yml`). Both containers read the same value, so the Download client page offers it and there is nothing to paste for the built-in engine; enter it by hand only for an engine that runs elsewhere or an app without this variable. Existing installs keep their saved token and need no change |
| `ENGINE_DOWNLOAD_DIR` | `/data/torrents` | Where the built-in engine downloads to |
| `ENGINE_LISTEN_INTERFACES` | `0.0.0.0:6881` | Optional listen host and initial torrent peer port for the built-in engine (the host stays as configured; once Engine settings are saved in the UI, the saved port takes precedence) |
| `COOKIE_SECURE` | `false` | Set to `true` when serving the app behind HTTPS so session cookies carry the `Secure` flag |
| `LOG_LEVEL` | `INFO` | Log verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`) for both the app and the engine (the engine also accepts `ENGINE_LOG_LEVEL`) |

### Peer country flags

The Peers tab shows each peer's country flag. The country database is downloaded when the Docker image is built (set `GEOIP_PATH` to use another `.mmdb` file), so rebuilding the image refreshes it. Peer addresses are looked up locally and never leave the server. Country data is approximate, and a peer behind a VPN shows the VPN's country. Country data comes from [ip-location-db](https://github.com/sapics/ip-location-db) (`user-country`, Public Domain Dedication and License 1.0), and flags come from [flag-icons](https://github.com/lipis/flag-icons) (MIT).

### Shared media folders

If you run All-Togetharr and another app (e.g. Jellyfin) against the same media library, that app may write files next to your media — Jellyfin, for example, can store trickplay thumbnails in a `<movie>.trickplay/` sub-folder next to the video file. When you delete a title with "Delete files from disk", All-Togetharr removes the title's media files and then the title folder on a best-effort basis; anything it cannot remove (e.g. a `.trickplay/` tree owned by another app) is left behind and reported as a warning with the leftover paths, not an error.

To let either app delete the other's files, run both with the same `PUID`/`PGID` and `UMASK=002` (so files and folders are group-writable). Alternatively, turn off Jellyfin's "Save trickplay images next to media" option.

## Indexers

All-Togetharr finds torrent releases itself, using Prowlarr's Cardigann definition catalogue, so Prowlarr does not have to be in your stack. Add indexers from **Settings > Indexers > Add indexer**, supply custom YAML or URL definitions, connect an optional FlareSolverr sidecar for Cloudflare-protected trackers, or use **Add custom Torznab** for Jackett or an existing Prowlarr. **Settings > Indexers** also tracks per-indexer activity and persistent, redacted failure history (stripping tracker keys and secrets).

To move from an existing stack, **Settings > Migrate** provides one-step dry-run preview and import for Prowlarr indexers, Radarr/Sonarr root folders, and existing library files (see [docs/indexers.md](docs/indexers.md) for catalogue details and the Prowlarr import API). It is torrent only: Usenet indexers are not supported, and Prowlarr's native C# trackers work only where a Cardigann definition exists.

## Built-in torrent engine

The built-in libtorrent engine is the default download client. [docker/compose.example.yml](docker/compose.example.yml) runs the `engine` service next to the app, and the engine shares the `/data` volume with the app so imports can hardlink the downloaded torrent file into the media library.

Set `ENGINE_TOKEN` in `.env` next to `compose.yml` before starting the stack (generate one with `openssl rand -hex 32`; see [docker/.env.example](docker/.env.example)). Both containers read the same values from `.env`, so there is nothing to paste for the built-in engine. The app reaches the engine at `http://engine:8081` on the compose network (the engine's 8081 API is not published), and 6881 (TCP and UDP) is published for torrent peers.

In the app, **Settings > Download client** (or the guided setup) offers the token the app already has; keep Type `Built-in engine` (selected by default), Base URL `http://engine:8081` (pre-filled automatically) and Category `all-togetharr` (or your preferred category). Enter the token by hand only for an engine that runs elsewhere, or an app without `ENGINE_TOKEN`. Existing installs keep their saved token and need no change.

The engine service runs the same image with `command: ["engine"]` and needs `ENGINE_TOKEN` and `ENGINE_DOWNLOAD_DIR` (plus `PUID`/`PGID`/`UMASK`/`TZ`); see [docker/compose.example.yml](docker/compose.example.yml) for the full service.

qBittorrent is optional: the compose example has a commented qBittorrent snippet if you would rather use an external client (choose `qBittorrent` in Settings > Download client, which also enables username and remote path mappings).

## Discovery, requests & household accounts

- **TMDB Discover** — browse trending, popular, upcoming, and on-the-air rows (or search TMDB) with configurable **Discover Region** and **Discover Language** filters under **Settings > Media > TMDB**. Country of origin is shown on previews and title pages. Title pages and previews also show cast and crew, trailers, age rating, length, genres and the TMDB score; the server fetches the trailer pictures from YouTube.
- **Auto-approved requests** — movie and per-season series requests are auto-approved using admin-configured defaults under **Settings > Requests**.
- **Household accounts & roles** — four roles (`admin`, `manager`, `requester`, `viewer`), 30-day persistent sessions, local accounts, and **Jellyfin or Silo sign-in**. The first sign-in through either server creates a `requester` account automatically; local accounts can also link their Jellyfin or Silo account under **Account**.

## Media server & playback

Settings > Media Server lets an admin save Jellyfin, Silo or both, and make one of them active. Only the active server is used. With either server, All-Togetharr runs targeted library scans on import, periodic availability and watched-state sync, and `"Play in Jellyfin"` or `"Play in Silo"` deep links for movies, series, and individual episodes. It also offers sign-in, Continue Watching, Now Playing, and in-app playback with resume and progress sync.

Movie pages also include an embedded direct-play browser player for browser-compatible files (`mp4`/`m4v`/`webm`/`mov` with `h264`/`vp8`/`vp9`/`av1` video and `aac`/`mp3`/`opus`/`vorbis`/`flac` audio), with resume and watch-progress sync back to the active server for linked accounts. All-Togetharr does not transcode; unsupported formats explain why and link straight to the active server.

### Setting up Silo

- Enter the Silo address (port 8090 by default) for Play links and Now Playing, and its Jellyfin-compatible address (port 8098 by default) for everything else.
- Add an API key with no scopes, made by a Silo admin account.
- Each person links their own Silo account under **Account** for in-app playback and Continue Watching. Watched marks cover only people who have linked. Silo sign-ins expire, and the app then asks the person to reconnect.
- A person with several Silo profiles signs in as `name#Profile`, and adds `#PIN` to the password for a profile with a PIN.

### Switching servers

- Save the new server, ask people to link it under **Account**, then choose **Make active**.
- The confirmation names anyone who could not sign in afterwards.
- After a switch, only the active server's accounts and local passwords can sign in.
- Jellyfin favourites import lists are paused while Silo is active.

## Phone PWA (/m/)

Open `/m/` on a phone to install All-Togetharr as a standalone home-screen PWA (`start_url: /m/discover`, `scope: /m/`). Its service worker is strictly scoped to `/m/` and caches only the app shell (never API data), keeping desktop `/` routes isolated.

On a computer, installing All-Togetharr opens the desktop site (`start_url: /`, `scope: /`) as a standalone app. An app already installed on a computer updates to the desktop site on its next online launch; if it still shows the phone site, close all its windows and open it again. On a phone, installing still opens the phone site.

In a phone's browser, the start page, Discover and Library open the mobile site automatically. Other pages, such as title pages, Settings and Setup, open on the desktop site. To use the desktop site on a phone, choose **Open full desktop site** in the account menu. That lasts until you close the browser tab or tap **Open mobile site**. Tablets, computers and phone browsers set to "desktop site" are not moved.

- Persistent local, Jellyfin or Silo sign-in, light and dark themes, offline/unreachable banners, and a shortcut to the desktop site
- **Discover (`/m/discover`)** — browse TMDB rows, search movies and series, view ratings and country of origin, and submit movie or per-season series requests
- **Library (`/m/library`)** — paginated poster grid with search, Movies/Series toggle, status filters (`All`, `Available`, `Downloading`, `Missing`, `Requested`), viewer-safe sanitized live activity and download progress, and movie/series `"Play in Jellyfin"` or `"Play in Silo"` deep links

## Notifications

Channels are configured under **Settings > Notifications**, each with the set of
events it fires on (requested, grabbed, imported, upgrade, available, download
failed, download warning, import failed, deleted, health issue) and a test button.
The **App URL** is one global setting, not a per-channel field; when set, it adds
a link back to the title in the embeds of title events, so health-issue posts
carry no link.

- **Discord** — posts to a Discord webhook (`webhook_url`, must start with `https://discord.com/api/webhooks/` or `https://discordapp.com/api/webhooks/`). Each post is a rich embed with the event label, title, and structured fields (quality, indexer, source); for title events, when an **App URL** is set the embed title links back to `/titles/<id>`.
- **ntfy** — posts to an ntfy topic (`topic`, optional access token). The base URL defaults to `https://ntfy.sh` and is set in the ntfy server settings; self-hosted servers need their own base URL.
- **Pushover** — posts to a Pushover account (`user_key` and `app_token`, both required, plus optional `device`, `priority`, and `sound`).
- **Webhook** — posts to a generic URL (`url`, must start with `http://` or `https://`).

Household requesters can also set a personal ntfy topic under **Account** to get notified when their requests become available or fail.

Self-hosted ntfy server and iPhone? iOS push needs two settings in your ntfy server.yml: `base-url` set to this server's public URL, and `upstream-base-url: "https://ntfy.sh"`. Without them, messages only appear when the ntfy app is open.

## Calendar

The built-in release calendar (`/calendar`) shows upcoming episodes alongside movie cinema, digital, and physical release dates. It also exposes a tokenized iCal feed (`/api/v1/calendar/feed.ics`) for Google Calendar, Apple Calendar, or Outlook — managers and admins can copy the feed address under **Calendar > Subscribe**, and admins can rotate the token at any time.

## Roadmap

- **Planned for v1.1:** Gluetun VPN integration and leak guard, 4K quality profiles, Radarr/Sonarr v3 API compatibility shims, and Anime support.
- **Later:** Newznab and Usenet support.

## License

All-Togetharr is free software by Mike Guffin, licensed under the [GNU General Public License, version 3 only](LICENSE) (`GPL-3.0-only`). You may use it, change it and redistribute it under that license, with no warranty.

Reused third-party code and its license texts are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The built web app also serves `/third-party-licenses.txt` with the licenses of its bundled JavaScript and font packages. The complete source for this version is in the [public repository](https://github.com/mguffin68/all-togetharr) and in the image's `org.opencontainers.image.source` label.

## Problems and contributions

Bugs, questions and feature ideas are welcome as issues in the [public repository](https://github.com/mguffin68/all-togetharr). Please include the version shown on the System page under About, what you did, and what happened.

Code changes are applied in a separate development repository and arrive with the next release, so pull requests are not accepted here. See [CHANGELOG.md](CHANGELOG.md) for what changed in each release.

## Development

Backend (Python 3.12, FastAPI, SQLAlchemy, Alembic):

```sh
cd backend
uv sync --frozen
uv run ruff check .
uv run pytest -q
```

`ffmpeg` (`ffprobe`) is needed locally for backend media-probing tests.

To run the API locally, from `backend/`:

```sh
CONFIG_DIR=./.config DATA_DIR=./.data uv run uvicorn all_togetharr.main:create_app --factory --port 8000
```

`CONFIG_DIR` and `DATA_DIR` point at local folders (`backend/.config/` and `backend/.data/`, gitignored) that hold the local database and secret key, so you do not need the container's `/config` and `/data` paths. Delete these folders to start fresh.

(`python -m all_togetharr.serve` is the container's entry point and assumes the container's `/config` and `/data` paths; it listens on port 8080.)

Frontend (Node 24, React, TypeScript, Vite, Tailwind, pnpm 10.34.6):

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
pnpm build
pnpm test
```

The Vite dev server runs on port `5173` and proxies `/api` to `http://localhost:8000`. `pnpm build` runs `tsc --noEmit && vite build` and must run before `pnpm test` because PWA build tests check `dist/`.

Migrations are Alembic and run automatically at startup (the app upgrades the database to the latest head when it boots), so no manual migration step is needed.

## Project layout

- [backend/](backend/) — FastAPI app (`src/all_togetharr/`), tests, `alembic.ini`
- [frontend/](frontend/) — React/TypeScript SPA (`src/`), Vite config, `mise.toml` (pins pnpm)
- [docker/](docker/) — `Dockerfile`, `entrypoint.sh`, `compose.example.yml`, `.env.example`, and [docker/e2e/](docker/e2e/) (end-to-end compose stack and test scripts)

More detail: [DESIGN.md](DESIGN.md) (design system) and [docs/indexers.md](docs/indexers.md) (indexer catalogue, custom definitions and the Prowlarr import).
