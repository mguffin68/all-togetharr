#!/usr/bin/env bash
# Task 38c-2 / 41b-1 end-to-end check.
# Brings up the e2e stack (fakes + qBittorrent + Jellyfin + app), configures
# the app and Jellyfin, proves RSS sync grabs a wanted movie by disabling the
# fake indexer's normal search (so only RSS can find the release), and asserts
# the file lands in the root folder, the import is recorded, and the movie
# appears in the Jellyfin library.
# Usage: docker/e2e/test_movies.sh   (KEEP=1 to leave the stack running)
set -euo pipefail

cd "$(dirname "$0")"

C="docker compose -f compose.yml"
APP=http://127.0.0.1:18090
QB=http://127.0.0.1:18091
JF=http://127.0.0.1:18096
RUN=.run
PROJECT=all-togetharr-e2e

# Movie-specific configuration
MEDIA_ROOT_PATH=/data/media/movies
INDEXER_CATEGORIES=[2000]
JELLYFIN_LIBRARY_NAME=Movies
JELLYFIN_COLLECTION_TYPE=movies
JELLYFIN_LIBRARY_PATH=/data/media/movies

API_JAR="$RUN/cookies"

# Source shared library
source lib.sh

# Step 0: qBittorrent config
setup_qb_config

# Step 1: start stack + health checks
setup_stack

# Step 2: prepare media root
setup_media_root

# Steps 3-5: app config + Jellyfin wizard
setup_app_config
run_jellyfin_wizard

# Step 6 (partial): disable search, create movie title, run RSS sync, re-enable
$C exec -T app python -c "import urllib.request; urllib.request.urlopen('http://fakes:8000/control/search?enabled=0').read()"
pass "search disabled on fake"

check_api "create title" POST /api/v1/titles '{"tmdb_id":900001,"type":"movie"}'
TID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$API_BODY" 2>/dev/null || true)
if [ -z "$TID" ]; then
  fail "could not read title id: $API_BODY"
  exit 1
fi

# Call RSS sync — it should find the release via RSS and grab it.
api POST /api/v1/indexers/rss-sync '{}'
case "$API_CODE" in
  2*)
    grabbed=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("grabbed",0))' "$API_BODY")
    if [ "$grabbed" = "1" ]; then
      pass "rss-sync grabbed 1 release (body: $API_BODY)"
    else
      fail "rss-sync grabbed=$grabbed (expected 1), body: $API_BODY"
    fi
    ;;
  *)
    fail "rss-sync: HTTP $API_CODE body: $API_BODY"
    ;;
esac

# Re-enable search on the fake so later steps behave as before.
$C exec -T app python -c "import urllib.request; urllib.request.urlopen('http://fakes:8000/control/search?enabled=1').read()"
pass "search re-enabled on fake"
[ $failures -eq 0 ] || exit 1

# Step 6 (continued): wait for the download to complete and be imported.
wait_for_import "$TID"

# Step 7: assert the file, the history entry, and the Jellyfin library.
IMPORTED_FILE="/data/media/movies/E2E Movie (2020)/E2E Movie (2020) [Bluray-1080p].mkv"
if $C exec -T app test -f "$IMPORTED_FILE" >/dev/null 2>&1; then
  pass "imported file on disk: $IMPORTED_FILE"
else
  fail "imported file missing (expected: $IMPORTED_FILE)"
  $C exec -T app sh -c 'find /data/media /data/downloads -maxdepth 4' 2>&1 | head -50 || true
fi

api GET "/api/v1/titles/$TID/history"
HAS_IMPORT=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data["items"] if isinstance(data, dict) and "items" in data else data
types = [str(i.get("type", "")) for i in items]
print("yes" if any("import" in t and "fail" not in t and "error" not in t for t in types) else "no")
' "$API_BODY" 2>/dev/null || echo "no")
if [ "$HAS_IMPORT" = "yes" ]; then
  pass "history has imported entry"
else
  fail "history has no imported entry: $API_BODY"
fi

deadline=$((SECONDS + 120))
count=0
while [ "$SECONDS" -lt "$deadline" ]; do
  jf GET '/Items?Recursive=true&IncludeItemTypes=Movie'
  count=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("TotalRecordCount", 0))' "$JF_BODY" 2>/dev/null || echo 0)
  if [ "$count" -ge 1 ] 2>/dev/null; then
    break
  fi
  sleep 5
done
if [ "$count" -ge 1 ] 2>/dev/null; then
  pass "jellyfin library has $count movie(s)"
else
  fail "jellyfin library empty after 120s (last: $JF_BODY)"
fi

# Step 7b: Jellyfin sync.
if [ "$count" -ge 1 ] 2>/dev/null && [ -n "${JF_TOKEN:-}" ] && [ -n "${JF_USER_ID:-}" ]; then
  jf GET '/Items?Recursive=true&IncludeItemTypes=Movie&Fields=Path'
  JF_ITEM_ID=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for item in data.get("Items", []):
    if item.get("Path") == sys.argv[2]:
        print(item["Id"])
        break
' "$JF_BODY" "$IMPORTED_FILE" 2>/dev/null || true)
  if [ -z "$JF_ITEM_ID" ]; then
    fail "jellyfin sync: no item with Path $IMPORTED_FILE: $JF_BODY"
  else
    check_jf "jellyfin mark played" POST "/UserPlayedItems/$JF_ITEM_ID?userId=$JF_USER_ID"
    api POST /api/v1/media-server/sync
    MATCHED=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("matched", -1))' "$API_BODY" 2>/dev/null || echo -1)
    if [ "$API_CODE" = 200 ] && [ "$MATCHED" = "1" ]; then
      pass "media-server sync (matched=1)"
    else
      fail "media-server sync: HTTP $API_CODE body: $API_BODY"
    fi
    api GET "/api/v1/titles/$TID"
    JF_URL_OK=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); u=d.get("jellyfin_url"); print("yes" if u and u.endswith("/web/#/details?id=" + sys.argv[2]) else "no")' "$API_BODY" "$JF_ITEM_ID" 2>/dev/null || echo "no")
    if [ "$JF_URL_OK" = "yes" ]; then
      pass "title jellyfin_url points at the item"
    else
      fail "title jellyfin_url: $API_BODY"
    fi
    WATCHED_OK=$(python3 -c 'import json,sys; print("yes" if json.loads(sys.argv[1]).get("watched_by") == ["admin"] else "no")' "$API_BODY" 2>/dev/null || echo "no")
    if [ "$WATCHED_OK" = "yes" ]; then
      pass "title watched_by admin"
    else
      fail "title watched_by: $API_BODY"
    fi
  fi
else
  fail "jellyfin sync skipped (library check failed or jellyfin token/user id missing)"
fi

# Step 8: summary.
echo
if [ "$failures" -eq 0 ]; then
  echo "ALL PASS"
else
  echo "$failures FAILURE(S)"
  exit 1
fi
