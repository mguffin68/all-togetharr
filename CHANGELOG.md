# Changelog

## 1.0.2

Cast, crew and trailers on title pages, phones that open the mobile site by themselves, and fixes for forms and buttons.

### Title pages and Discover previews

- **Cast, crew and trailers:** title pages and Discover previews on the desktop site now show the cast and crew, trailers that open on YouTube in a new tab, and the age rating, length, genres, TMDB score and tagline, as far as TMDB has them. The phone app doesn't show them yet.
- **Trailer pictures:** your server now fetches these from YouTube (`i.ytimg.com`). Your browser contacts YouTube only when you open a trailer. If your server can't reach YouTube, the trailers are listed without pictures.
- **Description:** on desktop title pages it uses the full width.
- **Season choices stay:** in a Discover preview, a failed reload no longer clears the seasons you chose.

### Phones and the installed app

- **Phones open the mobile site:** in a phone's browser, the start page, Discover and Library now open the mobile site. Other pages, such as title pages and Settings, still open on the desktop site. **Open full desktop site** in the account menu shows the desktop site until you close the tab or tap **Open mobile site**. Tablets are not moved.
- **Installed app on a computer:** it now opens the desktop site, also if you installed it with an older version. If it still shows the phone site, close all its windows and open it again. Phones and tablets keep the phone site.
- **Requests in the phone app:** an open title keeps its request section and your season choices when a reload fails.

### Forms and buttons

- **Typed text stays:** if the server can't be reached for a moment, what you typed in a notification channel or an indexer form is kept, also in the guided setup.
- **Switched-off buttons:** you can now read the label of a main button that is switched off, on the desktop site and in the phone app.
- **Indexer form:** if it can't be loaded, it offers **Retry** and **Cancel**.
- **Notification channels:** if deleting one fails, the app says why.
- **Reduced motion:** the arrows next to a row of titles no longer slide it if your device is set to reduce motion.

### Upgrading from 1.0.1

Follow the [upgrade steps](https://github.com/mguffin68/all-togetharr/blob/main/README.md#upgrading) in the README. There are no new settings, and `compose.yml`, `.env` and the database stay as they are. If your `compose.yml` names `:1.0.1`, change it to `:1.0.2` in both `image:` lines first.

The commands for the copies now put the date in their name. With the old commands, a second copy ended up inside the first one.

After the upgrade, reload every browser tab that still has All-Togetharr open once, and close and reopen the phone app. Until then they keep running the old version.

The changes were tested in Google Chrome, with simulated phones. Real phones, Firefox and Safari were not tested.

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
