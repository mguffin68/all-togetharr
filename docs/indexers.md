# Indexers

All-Togetharr finds torrent releases itself, using Prowlarr's Cardigann YAML
definitions. Prowlarr no longer has to be in your stack for torrent indexers.
Torznab indexers are still supported for compatibility.

## What is covered

- Torrent indexers from Prowlarr's definition catalogue, fetched at runtime
  from `https://indexers.prowlarr.com/{branch}/{version}` and cached under
  `/config/definitions/`.
- Adding an indexer from the catalogue in **Settings > Indexers**, with search
  and Privacy (Public / Semi-private / Private) and Language filters.
- Trackers that need a login, a captcha, or Cloudflare.
- Custom definitions, pasted as YAML or given as a URL.
- Custom Torznab indexers, by base URL and API key.
- FlareSolverr, as an optional sidecar.
- Per-indexer pacing: the definition's `requestDelay` and HTTP 429
  `Retry-After` are honoured.
- Encrypted secrets: passwords, cookies, API keys and passkeys are stored
  encrypted and never returned by the API or written to logs.
- **Settings > Indexers** (admin) and its **Indexer activity** panel: per-indexer
  status, queries, grabs, failure rate and average response, a per-row **Test**
  button, and bulk enable, disable and delete.
- Importing your indexers from an existing Prowlarr.

## What is not covered

- Usenet and Newznab `.nzb` indexers. That is a later phase and needs
  SABnzbd or NZBGet.
- Prowlarr's native C# indexers (HDBits, FileList, MyAnonamouse, AnimeBytes,
  BeyondHD, the AvistaZ, UNIT3D and Gazelle networks, Redacted,
  PassThePopcorn and the rest). They are unsupported unless a Cardigann
  definition exists.
- There is no Torznab or Newznab *server* endpoint: All-Togetharr does not
  serve indexers to other apps. There is also no app sync to Sonarr or
  Radarr, which is not needed because everything runs in-process.
- Indexer flags such as freeleech are parsed but not yet used by the decision
  engine.

## Add an indexer from the catalogue

1. Open **Settings > Indexers**.
2. Click **Add indexer**. The catalogue opens.
3. Search for the tracker, and narrow it with the Privacy and Language
   filters if you like.
4. Click **Add** on the row you want. Rows are tagged with Movies/TV, and with
   "Needs login", "Captcha" or "custom" where they apply.
5. Fill the form. It is generated from the definition and may hold text,
   password, checkbox and select fields.
6. Click **Test**, then **Save**.

If the catalogue looks empty, press **Refresh definitions**. On a first run
with no network the catalogue is empty; Torznab indexers still work.

## Trackers that need a login, a captcha or Cloudflare

**Login.** For a private tracker, fill in your username and password (or
cookie, if the definition asks for one). The definition drives the
form/post/get/cookie login, and the session and cookies are kept per indexer.

**Captcha.** For a definition with a captcha block, the add and test flow
shows the captcha image in a dialog. Type the answer and the test re-runs with
it.

**Cloudflare.** You have two routes:

- Set a **FlareSolverr URL** in Settings > Indexers (Save / Test / Clear) and
  run FlareSolverr as an optional sidecar.
- Or paste your browser's cookies into the indexer's cookie field.

## Custom definitions

Use **Custom definitions** in the catalogue dialog to paste YAML or to give a
URL. Custom definitions are stored in `/config/definitions/custom/<id>.yml`.

A custom definition with the same id as a downloaded one replaces it: its
catalogue row is tagged "custom", and the Custom definitions dialog marks it
"Replaces the catalogue version".

## Definition updates

Definitions are fetched from `https://indexers.prowlarr.com/{branch}/{version}`
(the same channel Prowlarr uses) and cached under `/config/definitions/`.
Nothing is bundled in the image. A daily job refreshes the catalogue, with no
overlapping runs, and you get a health warning when the last successful update
is older than 7 days.

These settings live in the database, not in environment variables:

| Key | Default | Meaning |
| --- | --- | --- |
| `indexers.definitions_branch` | `master` | The definition branch to fetch. |
| `indexers.definitions_version` | `11` | The definition version to fetch. |
| `indexers.definitions_update_hours` | `24` | How often the catalogue is refreshed. |
| `indexers.flaresolverr_url` | unset | FlareSolverr address, if you run it. |
| `indexers.proxy_url` | unset | HTTP, HTTPS or SOCKS5 proxy for all indexer traffic and definition downloads (secret). There is no per-indexer proxy yet. |

You can also refresh on demand with the **Refresh definitions** button, or
`POST /api/v1/indexer-definitions/refresh`.

Other catalogue endpoints: `GET /api/v1/indexer-definitions` (with `q`,
`type`, `language`, `page` and `page_size`), `GET|POST
/api/v1/indexer-definitions/custom`, `DELETE
/api/v1/indexer-definitions/custom/{file}`, and `POST
/api/v1/indexers/flaresolverr/test`.

## Torznab (Jackett, a tracker's API, or Prowlarr)

Torznab is the compatibility path. Use **Add custom Torznab** and give a base
URL and an API key. That works for Jackett, a tracker's own Torznab API, or an
existing Prowlarr.

## Moving from Prowlarr

Open **Settings > Migrate** and find **Indexers from Prowlarr**. Enter your
Prowlarr URL and API key, click **Preview** to see what would be added, then
click **Import**. Preview is a dry run and writes nothing.

The API is an alternative for an admin: `POST /api/v1/indexers/import/prowlarr`.
It takes JSON like
`{"base_url": "http://prowlarr:9696", "api_key": "YOUR_KEY", "dry_run": true}`.
`dry_run` defaults to `true` and writes nothing. The response is
`{dry_run, created, present, unsupported, dropped}`.

Since the API uses your session cookie, you can also run it from the browser
console while signed in as an admin:

```js
fetch('/api/v1/indexers/import/prowlarr',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({base_url:'http://prowlarr:9696',api_key:'YOUR_KEY',dry_run:true})}).then(r=>r.json()).then(console.log)
```

What each Prowlarr row becomes:

- Cardigann indexers are recreated from our catalogue with their settings, and
  their secrets are re-encrypted.
- Torznab rows become custom Torznab indexers. Usenet rows, Newznab included,
  are listed under `unsupported` with reason `usenet`.
- Native Prowlarr indexers (the C# ones, such as HDBits, FileList and
  PassThePopcorn) are reported as `native_unsupported` and never guessed.
- Settings that Prowlarr has and our definition does not are listed under
  `dropped`.

Imported indexers get the categories `[2000, 5000]` (Movies, TV). The import
is idempotent: a second real run creates nothing and reports the indexers as
`present`.

Once the import looks right, you can remove Prowlarr from your compose file
for torrent indexers.
