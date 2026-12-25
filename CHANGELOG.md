# Changelog

## 1.0.0

First public release of All-Togetharr. The source is licensed under GPL-3.0-only, and a ready-made Docker image is published for `linux/amd64` and `linux/arm64` at `ghcr.io/mguffin68/all-togetharr:1.0.0`.

### Highlights

- **One media pipeline:** one catalog for movies and series with one status per title (`Requested → Approved → Searching → Downloading → Importing → Available`), quality profiles, TRaSH-compatible custom formats, per-grab scoring and rejection reasons, and a per-title activity timeline.
- **Built-in torrent engine:** a libtorrent-backed `engine` service running from the same Docker image, with `/data` mounts that allow hardlinks, queue detail controls for seeding, trackers and per-file priorities, and optional external qBittorrent support.
- **Built-in Cardigann indexers:** definitions fetched from Prowlarr's catalogue, custom YAML or URL definitions, optional FlareSolverr, a Prowlarr import in **Settings > Migrate**, persistent redacted failure history, and custom Torznab support.
- **Discovery and household accounts:** TMDB Discover with region, language and country-of-origin filters, auto-approved movie and per-season series requests, four household roles, and local, Jellyfin or Silo sign-in.
- **Jellyfin or Silo integration:** targeted library scans on import, availability and watched-state sync, "Play in Jellyfin" or "Play in Silo" deep links, and an embedded direct-play browser player with resume and watch-progress sync.
- **Installable Phone PWA (`/m/`):** Discover and Library for phones, with search, requests, status filters, light and dark themes, and offline recovery.
- **Peer country flags:** each peer in the queue shows its country flag, looked up locally from a bundled country database. No peer address leaves your server.
- **Guided first-time setup:** after you create the admin account, the app walks you through the TMDB key, download client, indexers, root folders and an optional media server. Each step can be skipped and finished later from Home.
- **Health checks:** the System page reports all ten checks — Indexers, Download client, Root folders, Hardlinks, Media server, TMDB, Requests, Indexer definitions, FlareSolverr, and Definition updates — with a suggested fix for each problem.
- **Admin protection:** the app refuses to remove the last admin who can sign in, so role or media-server changes cannot lock everyone out.
- **Notifications and calendar:** Discord rich embeds (with an optional global App URL linking back to the title), ntfy, Pushover, generic webhooks, an iCal release-calendar feed, and safe deletion of shared media folders.

To install or upgrade, follow the [quick start](https://github.com/mguffin68/all-togetharr/blob/main/README.md#quick-start-docker) in the README.
