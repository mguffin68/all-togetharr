#!/usr/bin/env bash
# End-to-end test: movie flow through the built-in engine (libtorrent).
# Brings up the e2e stack (fakes + qBittorrent + Jellyfin + app + engine),
# configures the app to use the embedded engine, proves it grabs and imports
# a movie via the engine's torrent client, and asserts hardlinks and history.
# Usage: docker/e2e/test_engine.sh   (KEEP=1 to leave the stack running)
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

# Seed file name (same as used by the fakes server)
SEED_FILE="E2E.Movie.2020.1080p.BluRay.x264-E2E.mkv"

# Step 0: qBittorrent config
setup_qb_config

# Step 1: start stack + health checks (brings up all services including engine)
setup_stack

# Step 1b: wait for the engine health endpoint
echo
echo "=== Waiting for built-in engine ==="
ENGINE_HEALTHY=0
ENGINE_BODY=""
deadline=$((SECONDS + 120))
while [ "$SECONDS" -lt "$deadline" ]; do
  if ENGINE_BODY=$($C exec -T app python -c '
import sys, urllib.request
try:
    with urllib.request.urlopen("http://engine:8081/engine/v1/health", timeout=5) as r:
        sys.stdout.write(r.read().decode())
except Exception as exc:
    print(str(exc))
    sys.exit(1)
' 2>/dev/null) && [ -n "$ENGINE_BODY" ]; then
    ENGINE_HEALTHY=1
    pass "engine health OK: $ENGINE_BODY"
    break
  fi
  sleep 2
done
if [ "$ENGINE_HEALTHY" = "0" ]; then
  fail "engine did not become healthy in 120s (last output: ${ENGINE_BODY:-<none>})"
  $C logs --tail 40 engine || true
  exit 1
fi

# Step 2: prepare media root
setup_media_root

# Steps 3-4: configure the app (auth, settings, indexer, qBittorrent download client)
setup_app_config

# Step 4b: skip Jellyfin wizard (not needed for engine test)
pass "skipped Jellyfin wizard (not needed for engine test)"

# Step 5: switch download client to embedded engine
echo
echo "=== Switching to embedded engine ==="
check_api "download client: embedded" PUT /api/v1/download-client '{"kind":"embedded","base_url":"http://engine:8081","username":"","password":"e2e-engine-token","category":"all-togetharr","enabled":true}'

# Step 6: test the engine connection
echo
echo "=== Testing engine connection ==="
api POST /api/v1/download-client/test
case "$API_CODE" in
  2*)
    OK=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(1 if d.get("ok") else 0)' "$API_BODY" 2>/dev/null || echo 0)
    VERSION=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("version",""))' "$API_BODY" 2>/dev/null || echo "")
    if [ "$OK" -eq 1 ] && [[ "$VERSION" == *"libtorrent"* ]]; then
      pass "engine test OK (ok=true, version: $VERSION)"
    else
      fail "engine test failed (ok=$OK, version='$VERSION'), body: $API_BODY"
    fi
    ;;
  *)
    fail "engine test: HTTP $API_CODE body: $API_BODY"
    ;;
esac

# Step 7: seeding rule first (time_limit=1 min, action=pause)
echo
echo "=== Configuring seeding rules ==="
api PUT /api/v1/seeding-rules '{"ratio_limit": null, "time_limit_minutes": 1, "inactive_time_limit_minutes": null, "match": "any", "action": "pause"}'
if [ "$API_CODE" = "200" ]; then
  pass "seeding rules: PUT (HTTP 200)"
else
  fail "seeding rules: PUT: HTTP $API_CODE body: $API_BODY"
fi
api GET /api/v1/seeding-rules
if [ "$API_CODE" = "200" ]; then
  RULES_TIME=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("time_limit_minutes"))' "$API_BODY" 2>/dev/null || echo "")
  RULES_ACTION=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("action"))' "$API_BODY" 2>/dev/null || echo "")
  if [ "$RULES_TIME" = "1" ] && [ "$RULES_ACTION" = "pause" ]; then
    pass "seeding rules: GET returns time_limit_minutes=1, action=pause (HTTP 200)"
  else
    fail "seeding rules: GET unexpected (time_limit_minutes=$RULES_TIME action=$RULES_ACTION): $API_BODY"
  fi
else
  fail "seeding rules: GET: HTTP $API_CODE body: $API_BODY"
fi

# Clear the limits again so the rule cannot process the torrent before the
# seeding-list assertions in step 16b; step 17 sets the 1-minute limit back.
api PUT /api/v1/seeding-rules '{"ratio_limit": null, "time_limit_minutes": null, "inactive_time_limit_minutes": null, "match": "any", "action": "pause"}'
if [ "$API_CODE" = "200" ]; then
  pass "seeding rules: cleared (no limits) until the seeding-list assertions"
else
  fail "seeding rules: clear PUT: HTTP $API_CODE body: $API_BODY"
fi

# Engine helpers: read the engine's own JSON from inside the app container.
# They print the body on stdout and exit non-zero on any error, so callers
# test the exit status and never "the output is non-empty".
engine_json() {
  $C exec -T app python -c '
import sys, urllib.request
req = urllib.request.Request("http://engine:8081" + sys.argv[1])
req.add_header("Authorization", "Bearer e2e-engine-token")
with urllib.request.urlopen(req, timeout=10) as resp:
    sys.stdout.write(resp.read().decode())
' "$1"
}

# engine_limits JSON -> "<download_limit_kib> <upload_limit_kib>" or "unparseable".
engine_limits() {
  python3 -c '
import json, sys
data = json.loads(sys.argv[1])
print("%s %s" % (data.get("download_limit_kib"), data.get("upload_limit_kib")))
' "$1" 2>/dev/null || echo "unparseable"
}

# engine_seeding_seconds JSON -> the torrent's seeding_seconds, or a reason.
engine_seeding_seconds() {
  python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
print(items[0].get("seeding_seconds") if items else "no-torrent")
' "$1" 2>/dev/null || echo "unparseable"
}

# Step 8: engine speed-limit round trip
echo
echo "=== Engine speed-limit round trip ==="
# Build a PUT body from the GET response: drop the read-only restart_required
# flag and apply the given overrides, so new engine fields never break this.
# Usage: engine_settings_body <get-body> <overrides-json>
engine_settings_body() {
  python3 -c '
import json, sys
data = json.loads(sys.argv[1])
data.pop("restart_required", None)
data.update(json.loads(sys.argv[2]))
print(json.dumps(data))
' "$1" "$2" 2>/dev/null
}

api GET /api/v1/download-client/engine-settings
SETTINGS_BASE=""
if [ "$API_CODE" = "200" ]; then
  KEYS=$(python3 -c '
import json, sys
expected = ["download_limit_kib", "upload_limit_kib", "max_active_downloads",
            "max_active_seeds", "max_active_torrents", "listen_port", "dht",
            "lsd", "encryption", "pex", "max_active_checking",
            "queueing_enabled", "dont_count_slow_torrents",
            "slow_download_kib", "slow_upload_kib", "inactivity_timer_seconds",
            "restart_required"]
data = json.loads(sys.argv[1])
missing = [k for k in expected if k not in data]
extra = [k for k in data if k not in expected]
print("ok" if not missing and not extra else "missing=%s extra=%s" % (missing, extra))
' "$API_BODY" 2>/dev/null || echo "unparseable")
  if [ "$KEYS" = "ok" ]; then
    pass "engine settings: GET has exactly the 16 contract keys + restart_required (HTTP 200)"
    SETTINGS_BASE=$API_BODY
  else
    fail "engine settings: GET keys: $KEYS body: $API_BODY"
  fi
  RESTART_IS_BOOL=$(python3 -c 'import json,sys; print("yes" if isinstance(json.loads(sys.argv[1]).get("restart_required"), bool) else "no")' "$API_BODY" 2>/dev/null || echo "no")
  if [ "$RESTART_IS_BOOL" = "yes" ]; then
    pass "engine settings: GET restart_required is a boolean"
  else
    fail "engine settings: GET restart_required is not a boolean: $API_BODY"
  fi
else
  fail "engine settings: GET: HTTP $API_CODE body: $API_BODY"
fi

if [ -n "$SETTINGS_BASE" ]; then
  SETTINGS_LIMITED=$(engine_settings_body "$SETTINGS_BASE" '{"download_limit_kib":500,"upload_limit_kib":250}')
  SETTINGS_UNLIMITED=$(engine_settings_body "$SETTINGS_BASE" '{"download_limit_kib":0,"upload_limit_kib":0}')
else
  SETTINGS_LIMITED=""
  SETTINGS_UNLIMITED=""
fi

if [ -z "$SETTINGS_LIMITED" ]; then
  fail "engine settings: could not build the PUT body from the GET response (skipping the PUTs)"
else

api PUT /api/v1/download-client/engine-settings "$SETTINGS_LIMITED"
PUT_LIMITS=""
if [ "$API_CODE" = "200" ]; then
  PUT_DL=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("download_limit_kib"))' "$API_BODY" 2>/dev/null || echo "")
  PUT_UL=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("upload_limit_kib"))' "$API_BODY" 2>/dev/null || echo "")
  PUT_LIMITS="$PUT_DL $PUT_UL"
  if [ "$PUT_LIMITS" = "500 250" ]; then
    pass "engine settings: PUT accepted 500/250 (HTTP 200)"
  else
    fail "engine settings: PUT returned '$PUT_LIMITS', expected '500 250': $API_BODY"
  fi
else
  fail "engine settings: PUT (500/250): HTTP $API_CODE body: $API_BODY"
fi

# The engine itself must report the new limits.
if ENGINE_JSON=$(engine_json /engine/v1/settings 2>/dev/null); then
  ENGINE_LIMITS=$(engine_limits "$ENGINE_JSON")
  if [ "$ENGINE_LIMITS" = "500 250" ]; then
    pass "engine reports download_limit_kib=500, upload_limit_kib=250"
  else
    fail "engine limits are '$ENGINE_LIMITS', expected '500 250' (engine body: $ENGINE_JSON)"
  fi
else
  fail "could not read the engine's own settings"
fi

# Restore limits to 0 (unlimited) so the download below is not throttled,
# then prove the engine itself is back to 0/0.
if [ -z "$SETTINGS_UNLIMITED" ]; then
  fail "engine settings: no base settings to restore from"
else
api PUT /api/v1/download-client/engine-settings "$SETTINGS_UNLIMITED"
if [ "$API_CODE" = "200" ]; then
  pass "engine settings: restore accepted (HTTP 200)"
else
  fail "engine settings: restore: HTTP $API_CODE body: $API_BODY"
fi
fi
fi

if ENGINE_JSON=$(engine_json /engine/v1/settings 2>/dev/null); then
  ENGINE_LIMITS=$(engine_limits "$ENGINE_JSON")
  if [ "$ENGINE_LIMITS" = "0 0" ]; then
    pass "engine limits restored to 0/0"
  else
    fail "engine limits are '$ENGINE_LIMITS' after restore, expected '0 0' (engine body: $ENGINE_JSON)"
  fi
else
  fail "could not read the engine's own settings after restore"
fi

# Step 9: create the movie title (before placing seed file)
echo
echo "=== Creating movie title ==="
check_api "create title" POST /api/v1/titles '{"tmdb_id":900001,"type":"movie"}'
TID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$API_BODY" 2>/dev/null || true)
if [ -z "$TID" ]; then
  fail "could not read title id: $API_BODY"
  exit 1
fi
pass "title created (id=$TID)"

# Poll for the download id (the engine grabs within 60 s). The monitor fills
# client_hash within 60 s but the actions route backfills it, so wait only for
# an id. Stops early, and reports error_kind, when the download already failed.
echo
echo "=== Waiting for download id ==="
DID=""
DL_STATE="none"
DL_ERROR=""
deadline=$((SECONDS + 60))
while [ "$SECONDS" -lt "$deadline" ]; do
  api GET "/api/v1/titles/$TID/downloads"
  ID_LINE=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
state = "none"
for d in items:
    state = str(d.get("state") or state)
    if d.get("error_kind"):
        print("ERROR %s %s" % (d["error_kind"], state))
        sys.exit(0)
    if d.get("id"):
        print("ID %s %s" % (d["id"], state))
        sys.exit(0)
print("WAIT %s" % state)
' "$API_BODY" 2>/dev/null || echo "WAIT unparseable")
  read -r ID_VERDICT ID_ARG ID_STATE <<<"$ID_LINE"
  case "$ID_VERDICT" in
    ID)
      DID=$ID_ARG
      DL_STATE=$ID_STATE
      break
      ;;
    ERROR)
      DL_ERROR=$ID_ARG
      DL_STATE=$ID_STATE
      break
      ;;
    *)
      DL_STATE=${ID_ARG:-unknown}
      ;;
  esac
  sleep 1
done
if [ -n "$DID" ]; then
  pass "download id found: $DID (state: $DL_STATE)"
elif [ -n "$DL_ERROR" ]; then
  fail "download id not found: the download failed (error_kind=$DL_ERROR, state=$DL_STATE)"
  exit 1
else
  fail "download id not found after 60s (last state: $DL_STATE, last body: $API_BODY)"
  exit 1
fi

# Step 10: detail endpoint — 200 with trackers/peers/files, and the single
# file is the seeded release. Stops early when the download errored.
echo
echo "=== Download detail ==="
DETAIL="none"
DETAIL_BODY=""
deadline=$((SECONDS + 60))
while [ "$SECONDS" -lt "$deadline" ]; do
  api GET "/api/v1/titles/$TID/downloads"
  DL_ERROR=""
  if [ "$API_CODE" = "200" ]; then
    DL_ERROR=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
for d in items:
    if d.get("error_kind"):
        print(d["error_kind"])
        sys.exit(0)
print("")
' "$API_BODY" 2>/dev/null || echo "")
  fi
  if [ -n "$DL_ERROR" ]; then
    DETAIL="error $DL_ERROR"
    break
  fi
  api GET "/api/v1/downloads/$DID/detail"
  DETAIL_BODY=$API_BODY
  if [ "$API_CODE" != "200" ]; then
    DETAIL="http $API_CODE"
  else
    DETAIL=$(python3 -c '
import json, sys
try:
    data = json.loads(sys.argv[1])
except ValueError:
    print("badjson")
    sys.exit(0)
if not isinstance(data, dict):
    print("badjson")
    sys.exit(0)
missing = [k for k in ("trackers", "peers", "files") if k not in data]
if missing:
    print("keys %s" % ",".join(missing))
    sys.exit(0)
files = data["files"] or []
if not files:
    print("empty")
    sys.exit(0)
print("ok %s" % files[0].get("path", ""))
' "$DETAIL_BODY" 2>/dev/null || echo "badjson")
    case "$DETAIL" in
      ok\ *) break ;;
    esac
  fi
  sleep 1
done
read -r DETAIL_VERDICT DETAIL_ARG <<<"$DETAIL"
case "$DETAIL_VERDICT" in
  ok)
    if [[ "$DETAIL_ARG" == *"$SEED_FILE" ]]; then
      pass "detail has trackers/peers/files, single file path: $DETAIL_ARG"
    else
      fail "detail file path '$DETAIL_ARG' does not end with $SEED_FILE (body: $DETAIL_BODY)"
    fi
    ;;
  keys)
    fail "detail body is missing keys: $DETAIL_ARG (body: $DETAIL_BODY)"
    ;;
  error)
    fail "download failed with error_kind $DETAIL_ARG before the detail could be read"
    exit 1
    ;;
  http)
    fail "detail returned HTTP $DETAIL_ARG (body: $DETAIL_BODY)"
    ;;
  *)
    fail "detail has no files after 60s ($DETAIL, body: ${DETAIL_BODY:-<none>})"
    ;;
esac

# Step 11: pause/resume through the actions route
# wait_for_engine_state WANT LABEL: poll the engine's torrent list until the
# single torrent's state matches WANT, up to 30 s. WANT "!paused" means any
# state except paused. Sets ENGINE_STATE / ENGINE_TORRENTS for the fail message.
wait_for_engine_state() {
  local want=$1 label=$2 parsed
  ENGINE_STATE="unread"
  ENGINE_TORRENTS=""
  local deadline=$((SECONDS + 30))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ENGINE_TORRENTS=$(engine_json /engine/v1/torrents 2>/dev/null); then
      parsed=$(python3 -c '
import json, sys
want = sys.argv[2]
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
states = [str(i.get("state")) for i in items]
if want.startswith("!"):
    ok = len(states) == 1 and states[0] != want[1:]
else:
    ok = states == [want]
print("%s %s" % ("match" if ok else "wait", ",".join(states) or "no-torrent"))
' "$ENGINE_TORRENTS" "$want" 2>/dev/null || echo "wait unparseable")
      read -r ENGINE_MATCH ENGINE_STATE <<<"$parsed"
      if [ "$ENGINE_MATCH" = "match" ]; then
        pass "$label (engine state: $ENGINE_STATE)"
        return 0
      fi
    else
      ENGINE_STATE="unreadable"
    fi
    sleep 2
  done
  fail "$label: engine state is '$ENGINE_STATE', expected '$want' (last body: ${ENGINE_TORRENTS:-<none>})"
  return 1
}

echo
echo "=== Pause/resume ==="
api POST "/api/v1/downloads/$DID/actions" '{"action": "pause"}'
if [ "$API_CODE" = "204" ]; then
  pass "download: pause (HTTP 204)"
  wait_for_engine_state paused "torrent paused in engine" || true
else
  fail "download: pause: HTTP $API_CODE body: $API_BODY (skipping the paused poll)"
fi

api POST "/api/v1/downloads/$DID/actions" '{"action": "resume"}'
if [ "$API_CODE" = "204" ]; then
  pass "download: resume (HTTP 204)"
  wait_for_engine_state '!paused' "torrent resumed in engine" || true
else
  fail "download: resume: HTTP $API_CODE body: $API_BODY (skipping the resume poll)"
fi

# Step 12: place the seed file in the engine's download dir
echo
echo "=== Placing seed file ==="
if ENGINE_PLACE=$($C exec -T -u 0 fakes sh -c "mkdir -p /data/torrents/all-togetharr && cp /data/torrents/$SEED_FILE /data/torrents/all-togetharr/$SEED_FILE && chown -R 1000:1000 /data/torrents/all-togetharr" 2>&1); then
  pass "seed file placed: /data/torrents/all-togetharr/$SEED_FILE"
else
  fail "seed file placement failed: $ENGINE_PLACE"
  exit 1
fi

# Recheck so the engine finds the data
api POST "/api/v1/downloads/$DID/actions" '{"action": "recheck"}'
if [ "$API_CODE" = "204" ]; then
  pass "download: recheck (HTTP 204)"
else
  fail "download: recheck: HTTP $API_CODE body: $API_BODY"
fi

# Step 13: wait for the download to complete and be imported
wait_for_import "$TID"

# Step 14: assert the imported file exists
echo
echo "=== Asserting imported file ==="
IMPORTED_FILE="/data/media/movies/E2E Movie (2020)/E2E Movie (2020) [Bluray-1080p].mkv"
if $C exec -T app test -f "$IMPORTED_FILE" >/dev/null 2>&1; then
  pass "imported file on disk: $IMPORTED_FILE"
else
  fail "imported file missing (expected: $IMPORTED_FILE)"
  $C exec -T app sh -c 'find /data/torrents /data/media -maxdepth 4' 2>&1 | head -80 || true
fi

# Step 15: assert hardlink (imported file shares inode with engine's file)
echo
echo "=== Asserting hardlink ==="
ENGINE_FILE="/data/torrents/all-togetharr/$SEED_FILE"
IMPORTED_INODE=$($C exec -T app stat -c %i "$IMPORTED_FILE" 2>/dev/null || echo "")
ENGINE_INODE=$($C exec -T app stat -c %i "$ENGINE_FILE" 2>/dev/null || echo "")
IMPORTED_LINKS=$($C exec -T app stat -c %h "$IMPORTED_FILE" 2>/dev/null || echo "")
if [ -n "$IMPORTED_INODE" ] && [ -n "$ENGINE_INODE" ] && [ "$IMPORTED_INODE" = "$ENGINE_INODE" ]; then
  pass "hardlink confirmed (inode=$IMPORTED_INODE, links=$IMPORTED_LINKS)"
elif [ -n "$IMPORTED_LINKS" ] && [ "$IMPORTED_LINKS" -ge 2 ] 2>/dev/null; then
  pass "hardlink confirmed (links=$IMPORTED_LINKS, inodes: imported=$IMPORTED_INODE engine=$ENGINE_INODE)"
else
  fail "hardlink not confirmed (imported inode=$IMPORTED_INODE, engine inode=$ENGINE_INODE, links=$IMPORTED_LINKS)"
fi

# Step 16: assert the history has an imported entry
echo
echo "=== Asserting history ==="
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

# Step 16b: seeding list — after import the monitor snapshot fills the row
# and ?state=seeding serves it. The seeding rule was cleared after step 7 so
# this row cannot be processed until step 17 sets it again.
echo
echo "=== Seeding list ==="

# seeding_verdict JSON DID WANT_PAUSED -> "ok" when the seeding list has
# client_kind=embedded and lists DID with the snapshot fields and types
# (WANT_PAUSED is "any", "true" or "false").
seeding_verdict() {
  python3 -c '
import json, sys
raw, did, want = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    data = json.loads(raw)
except ValueError:
    print("badjson")
    sys.exit(0)
if not isinstance(data, dict):
    print("badjson")
    sys.exit(0)
if data.get("client_kind") != "embedded":
    print("client_kind=%r" % (data.get("client_kind"),))
    sys.exit(0)
items = data.get("items")
if not isinstance(items, list):
    print("no-items")
    sys.exit(0)
item = next((d for d in items if isinstance(d, dict) and str(d.get("id")) == did), None)
if item is None:
    print("absent")
    sys.exit(0)
required = ("ratio", "seeding_seconds", "upload_bps", "uploaded_bytes",
            "num_peers", "paused", "rule")
missing = [k for k in required if k not in item]
if missing:
    print("missing=%s" % ",".join(missing))
    sys.exit(0)
def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)
if isinstance(item["ratio"], bool) or not isinstance(item["ratio"], (int, float)):
    print("ratio=%r" % (item["ratio"],))
    sys.exit(0)
if not is_int(item["seeding_seconds"]) or item["seeding_seconds"] < 0:
    print("seeding_seconds=%r" % (item["seeding_seconds"],))
    sys.exit(0)
if not isinstance(item["paused"], bool):
    print("paused=%r" % (item["paused"],))
    sys.exit(0)
if not is_int(item["uploaded_bytes"]):
    print("uploaded_bytes=%r" % (item["uploaded_bytes"],))
    sys.exit(0)
if not is_int(item["num_peers"]):
    print("num_peers=%r" % (item["num_peers"],))
    sys.exit(0)
if item["upload_bps"] is not None and not is_int(item["upload_bps"]):
    print("upload_bps=%r" % (item["upload_bps"],))
    sys.exit(0)
rule = item["rule"]
rule_keys = ("ratio", "seeding_time", "inactive_time", "reached", "action",
             "ratio_limit", "time_limit_minutes", "inactive_time_limit_minutes")
if not isinstance(rule, dict) or [k for k in rule_keys if k not in rule]:
    print("rule=%r" % (rule,))
    sys.exit(0)
if want != "any" and item["paused"] is not (want == "true"):
    print("paused=%r (want %s)" % (item["paused"], want))
    sys.exit(0)
print("ok")
' "$1" "$2" "$3" 2>/dev/null || echo "unparseable"
}

SEEDING_VERDICT="none"
SEEDING_BODY=""
deadline=$((SECONDS + 180))
while [ "$SECONDS" -lt "$deadline" ]; do
  api GET "/api/v1/downloads?state=seeding"
  SEEDING_BODY=$API_BODY
  if [ "$API_CODE" != "200" ]; then
    SEEDING_VERDICT="http $API_CODE"
  else
    SEEDING_VERDICT=$(seeding_verdict "$API_BODY" "$DID" any)
  fi
  if [ "$SEEDING_VERDICT" = "ok" ]; then
    break
  fi
  sleep 5
done
if [ "$SEEDING_VERDICT" = "ok" ]; then
  pass "seeding list: client_kind=embedded, torrent $DID present with ratio/seeding_seconds/upload_bps/uploaded_bytes/num_peers/paused/rule fields"
else
  fail "seeding list: torrent $DID not ready after 180s ($SEEDING_VERDICT, last body: ${SEEDING_BODY:-<none>})"
fi

# A finished, paused torrent still maps to state "completed" in the engine
# (session._map_state), so poll the engine torrents' own paused flag.
wait_for_engine_paused() {
  local want=$1 label=$2 parsed
  ENGINE_PAUSED="unread"
  ENGINE_TORRENTS=""
  local deadline=$((SECONDS + 30))
  while [ "$SECONDS" -lt "$deadline" ]; do
    if ENGINE_TORRENTS=$(engine_json /engine/v1/torrents 2>/dev/null); then
      parsed=$(python3 -c '
import json, sys
want = sys.argv[2] == "true"
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
flags = [i.get("paused") for i in items]
ok = len(flags) == 1 and flags[0] is want
print("%s %s" % ("match" if ok else "wait", ",".join(str(f) for f in flags) or "no-torrent"))
' "$ENGINE_TORRENTS" "$want" 2>/dev/null || echo "wait unparseable")
      read -r ENGINE_MATCH ENGINE_PAUSED <<<"$parsed"
      if [ "$ENGINE_MATCH" = "match" ]; then
        pass "$label (engine paused: $ENGINE_PAUSED)"
        return 0
      fi
    else
      ENGINE_PAUSED="unreadable"
    fi
    sleep 2
  done
  fail "$label: engine paused is '$ENGINE_PAUSED' (body: ${ENGINE_TORRENTS:-<none>})"
  return 1
}

echo
echo "=== Pause/resume while seeding ==="
api POST "/api/v1/downloads/$DID/actions" '{"action": "pause"}'
if [ "$API_CODE" = "204" ]; then
  pass "seeding torrent: pause (HTTP 204)"
  wait_for_engine_paused true "seeding torrent paused in engine" || true
  api GET "/api/v1/downloads?state=seeding"
  PAUSED_VERDICT=$(seeding_verdict "$API_BODY" "$DID" true)
  if [ "$PAUSED_VERDICT" = "ok" ]; then
    pass "seeding list: paused=true after pause"
  else
    fail "seeding list: expected paused=true after pause ($PAUSED_VERDICT, body: $API_BODY)"
  fi
else
  fail "seeding torrent: pause: HTTP $API_CODE body: $API_BODY"
fi

api POST "/api/v1/downloads/$DID/actions" '{"action": "resume"}'
if [ "$API_CODE" = "204" ]; then
  pass "seeding torrent: resume (HTTP 204)"
  wait_for_engine_paused false "seeding torrent resumed in engine" || true
  api GET "/api/v1/downloads?state=seeding"
  RESUMED_VERDICT=$(seeding_verdict "$API_BODY" "$DID" false)
  if [ "$RESUMED_VERDICT" = "ok" ]; then
    pass "seeding list: paused=false after resume"
  else
    fail "seeding list: expected paused=false after resume ($RESUMED_VERDICT, body: $API_BODY)"
  fi
else
  fail "seeding torrent: resume: HTTP $API_CODE body: $API_BODY"
fi

# Step 17: the seeding rule fires (60 s of seeding, monitor every 60 s).
echo
echo "=== Waiting for seeding rule ==="
api PUT /api/v1/seeding-rules '{"ratio_limit": null, "time_limit_minutes": 1, "inactive_time_limit_minutes": null, "match": "any", "action": "pause"}'
if [ "$API_CODE" = "200" ]; then
  pass "seeding rules: time limit set to 1 min, action=pause"
else
  fail "seeding rules: PUT (1 min): HTTP $API_CODE body: $API_BODY"
fi
SD_ACTION=""
SD_BODY=""
deadline=$((SECONDS + 240))
while [ "$SECONDS" -lt "$deadline" ]; do
  api GET "/api/v1/titles/$TID/history"
  SD_BODY=$API_BODY
  SD_ACTION=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data["items"] if isinstance(data, dict) and "items" in data else data
for item in items or []:
    if item.get("type") == "seeding_done":
        print(str((item.get("payload") or {}).get("action")))
        sys.exit(0)
print("none")
' "$SD_BODY" 2>/dev/null || echo "unparseable")
  case "$SD_ACTION" in
    none|unparseable) ;;
    *) break ;;
  esac
  sleep 10
done
case "$SD_ACTION" in
  none|unparseable|"")
    fail "no seeding_done history item after 240s ($SD_ACTION, last body: ${SD_BODY:-<none>})"
    ;;
  pause)
    pass "seeding_done recorded with payload action=pause"
    ;;
  *)
    fail "seeding_done payload action is '$SD_ACTION', expected 'pause' (last body: $SD_BODY)"
    ;;
esac

# The seeding rule has stamped seeding_done_at, so the torrent must no longer
# be listed by ?state=seeding.
api GET "/api/v1/downloads?state=seeding"
GONE_VERDICT=$(seeding_verdict "$API_BODY" "$DID" any)
if [ "$GONE_VERDICT" = "absent" ]; then
  pass "seeding list: torrent $DID removed after the seeding rule acted"
else
  fail "seeding list: expected torrent $DID absent after the seeding rule ($GONE_VERDICT, body: $API_BODY)"
fi

# Step 18: the engine reports a seeding-paused torrent as "completed"
# (session._map_state: finished wins over paused), so assert the real pause
# instead: seeding_seconds must stop counting. libtorrent freezes
# seeding_duration while the torrent is paused.
echo
echo "=== Checking engine torrents ==="
if ENGINE_TORRENTS=$(engine_json /engine/v1/torrents 2>/dev/null); then
  ENGINE_STATES=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
print("%d:%s" % (len(items), ",".join(str(i.get("state")) for i in items)))
' "$ENGINE_TORRENTS" 2>/dev/null || echo "unparseable")
  if [ "$ENGINE_STATES" = "1:completed" ]; then
    pass "engine has exactly one torrent, state completed (seeding, paused)"
  else
    fail "engine torrents are '$ENGINE_STATES', expected '1:completed' (body: $ENGINE_TORRENTS)"
  fi

  SEEDING_A=$(engine_seeding_seconds "$ENGINE_TORRENTS")
  echo "seeding_seconds now: $SEEDING_A (waiting 15s to prove the pause holds it)"
  sleep 15
  if ENGINE_TORRENTS2=$(engine_json /engine/v1/torrents 2>/dev/null); then
    SEEDING_B=$(engine_seeding_seconds "$ENGINE_TORRENTS2")
    echo "seeding_seconds after 15s: $SEEDING_B"
    case "$SEEDING_A:$SEEDING_B" in
      *[!0-9:]*)
        fail "engine seeding_seconds is '$SEEDING_A -> $SEEDING_B', expected integers (body: $ENGINE_TORRENTS2)"
        ;;
      *)
        if [ "$SEEDING_A" = "$SEEDING_B" ]; then
          pass "seeding_seconds did not increase while paused ($SEEDING_A -> $SEEDING_B)"
        else
          fail "seeding_seconds increased ($SEEDING_A -> $SEEDING_B), the pause did not stop seeding"
        fi
        ;;
    esac
  else
    fail "could not re-read the engine torrents after 15s"
  fi
else
  fail "could not read the engine torrents"
fi

# Step 19: summary
echo
if [ "$failures" -eq 0 ]; then
  echo "ALL PASS"
else
  echo "$failures FAILURE(S)"
  exit 1
fi
