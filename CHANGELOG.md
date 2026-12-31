# Changelog

## 1.0.1

Fixes for shared browsers, deleting titles, forms, and the Home and Library pages.

### Signing in and out

- **Shared browser tabs:** when you sign out, or someone else signs in, everything the last person loaded is cleared from that tab, and the next person begins on the start page.
- **Failed sign-out:** if signing out doesn't work, the app now says that you are still signed in and offers **Try again**. Before, it said nothing. **Finish later** in the guided setup also keeps working after a failed sign-out.
- **Two people, two tabs:** if someone else has signed in in another tab of the same browser, linking or unlinking a media server account, requesting a title, or saving a personal ntfy topic from your old tab is refused. Before, it was carried out for the other person.
- **Sign-in page:** the desktop sign-in page no longer shows the app menu and search box.

### Home

- **Next episode:** after you finish an episode, Continue watching shows the next one, marked "Next episode". This works with Jellyfin and Silo.
- **Arrows:** Now playing and Continue watching have the same arrows as Discover when their titles don't fit, so you can reach all of them. The System link in the Watching panel is gone; System is still in the menu.
- **Posters:** Now playing shows posters when Silo is your media server.

### Library and deleting

- **Your view stays:** after you delete a title you opened from the Library, the Library comes back with the same filters, search, sorting and page. Back and Forward return to the page you were on.
- **Delete messages stay until you close them:** a warning about files that were left behind no longer disappears when you switch browser tabs. If a delete fails after you opened another page, the app tells you there.

### Forms

- **Typed text stays:** coming back to the browser tab no longer replaces what you typed in Download client, Delay profile, the FlareSolverr address, the ntfy server and App URL, the Requests defaults, or your personal ntfy topic.
- **Short connection problems:** on the desktop pages, if the server can't be reached for a moment, a message appears and the page you are working on stays open. Before, an error replaced the whole page. Text in the guided setup, or in a new notification channel you haven't saved, can still be lost.

### Phone app

- **TMDB messages:** without a TMDB key, Discover says so once and explains what to do. For other TMDB problems it gives the reason and a **Retry** button.

### Upgrading from 1.0.0

Follow the [upgrade steps](https://github.com/mguffin68/all-togetharr/blob/main/README.md#upgrading) in the README. There are no new settings, and `compose.yml`, `.env` and the database stay as they are. If your `compose.yml` names `:1.0.0`, change it to `:1.0.1` in both `image:` lines first.

After the upgrade, reload every browser tab that still has All-Togetharr open once, and close and reopen the phone app. Until then they keep running the old version.

The changes were tested in Google Chrome. Firefox and Safari were not tested.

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
