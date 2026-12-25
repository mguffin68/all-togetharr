#!/usr/bin/env bash
# Task 135b end-to-end check: a definition-based (Cardigann) indexer.
# Brings up the e2e stack (fakes + qBittorrent + Jellyfin + app), configures
# the app, then proves that a custom Cardigann definition can search, grab and
# import a movie, and that a login-protected definition logs in, notices an
# expired session, and logs in again by itself.
# Usage: docker/e2e/test_cardigann.sh   (KEEP=1 to leave the stack running)
set -euo pipefail

cd "$(dirname "$0")"

C="docker compose -f compose.yml"
APP=http://127.0.0.1:18090
QB=http://127.0.0.1:18091
JF=http://127.0.0.1:18096
RUN=.run
PROJECT=all-togetharr-e2e

# Movie-specific configuration (Jellyfin vars are unused here: no wizard).
MEDIA_ROOT_PATH=/data/media/movies
INDEXER_CATEGORIES=[2000]
JELLYFIN_LIBRARY_NAME=Movies
JELLYFIN_COLLECTION_TYPE=movies
JELLYFIN_LIBRARY_PATH=/data/media/movies

API_JAR="$RUN/cookies"

RELEASE=E2E.Movie.2020.1080p.BluRay.x264-E2E
IMPORTED_FILE="/data/media/movies/E2E Movie (2020)/E2E Movie (2020) [Bluray-1080p].mkv"
TRACKER_USER=e2e-user
TRACKER_PASS=e2e-tracker-pass
PUBLIC_IDX="E2E Tracker"
LOGIN_IDX="E2E Tracker (login)"

# Source shared library
source lib.sh

# Count assertions: wrap pass() here instead of editing the shared lib.
passes=0
pass() { passes=$((passes + 1)); echo "PASS: $*"; }

# --- helpers -------------------------------------------------------------

# Fake tracker state as JSON, reached from inside the app container.
state_json() {
  $C exec -T app python -c \
    "import urllib.request; print(urllib.request.urlopen('http://fakes:8000/control/tracker/state').read().decode())"
}

# state_num JSON FIELD -> value
state_num() {
  python3 -c 'import json,sys; print(json.loads(sys.argv[1])[sys.argv[2]])' "$1" "$2"
}

# fake_get PATH -> body of a fakes control endpoint
fake_get() {
  $C exec -T app python -c \
    "import urllib.request; print(urllib.request.urlopen('http://fakes:8000$1').read().decode())"
}

# Upload a local fake definition through the custom-definition API.
add_definition() {  # $1 = definition id (file fakes/definitions/<id>.yml)
  local body got
  body=$(python3 -c 'import json,sys; print(json.dumps({"yaml": open(sys.argv[1]).read()}))' \
    "fakes/definitions/$1.yml")
  api POST /api/v1/indexer-definitions/custom "$body"
  if [ "$API_CODE" != 201 ]; then
    fail "custom definition $1: HTTP $API_CODE body: $API_BODY"
    return 0
  fi
  got=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("file"))' "$API_BODY")
  if [ "$got" = "$1" ]; then
    pass "custom definition $1 added"
  else
    fail "custom definition $1: file=$got body: $API_BODY"
  fi
}

# indexer_id NAME -> id on stdout (empty when missing)
indexer_id() {
  api GET /api/v1/indexers
  python3 -c '
import json, sys
for item in json.loads(sys.argv[1]):
    if item.get("name") == sys.argv[2]:
        print(item["id"])
        break
' "$API_BODY" "$1"
}

# set_indexer_enabled NAME true|false
set_indexer_enabled() {  # $1 = name, $2 = true|false
  local id
  id=$(indexer_id "$1")
  if [ -z "$id" ]; then
    fail "indexer $1 not found"
    return 0
  fi
  api PUT "/api/v1/indexers/$id" "{\"enabled\": $2}"
  if [ "$API_CODE" = 200 ]; then
    pass "indexer $1 enabled=$2"
  else
    fail "set indexer $1 enabled=$2: HTTP $API_CODE body: $API_BODY"
  fi
}

# Create an indexer, leaving its id in NEW_ID.
NEW_ID=""
create_indexer() {  # $1 = label, $2 = JSON body
  api POST /api/v1/indexers "$2"
  if [ "$API_CODE" != 201 ]; then
    fail "create indexer $1: HTTP $API_CODE body: $API_BODY"
    NEW_ID=""
    return 0
  fi
  NEW_ID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$API_BODY")
  pass "create indexer $1 (id $NEW_ID)"
}

# Assert the "ok" field of the last API response.
assert_ok() {  # $1 = label, $2 = expected true|false
  local got
  got=$(python3 -c 'import json,sys; print(str(json.loads(sys.argv[1]).get("ok")).lower())' \
    "$API_BODY" 2>/dev/null || echo unparseable)
  if [ "$got" = "$2" ]; then
    pass "$1: ok == $2"
  else
    fail "$1: ok=$got (want $2) body: $API_BODY"
  fi
}

# Refresh the title's releases and assert the expected release/indexer health.
assert_release() {  # $1 label, $2 indexer name, $3 accepted yes|no, $4 indexer ok yes|no
  local label=$1 idx=$2 want_accepted=$3 want_ok=$4 out
  api GET "/api/v1/titles/$TID/releases?refresh=true"
  if [ "$API_CODE" != 200 ]; then
    fail "$label: releases HTTP $API_CODE body: $API_BODY"
    return 0
  fi
  out=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
idx = sys.argv[2]
want_accepted = sys.argv[3] == "yes"
want_ok = sys.argv[4] == "yes"
release = sys.argv[5]
problems = []
matches = [r for r in data.get("releases") or []
           if r.get("name") == release and r.get("indexer_name") == idx]
if not matches:
    seen = [(r.get("indexer_name"), r.get("name")) for r in data.get("releases") or []]
    problems.append("missing release %s from %s (saw %s)" % (release, idx, seen))
elif want_accepted and not any(r.get("accepted") for r in matches):
    problems.append("release from %s not accepted (accepted=%s)"
                    % (idx, [r.get("accepted") for r in matches]))
if want_ok:
    health = [i for i in data.get("indexers") or [] if i.get("name") == idx]
    if not health:
        problems.append("no indexer health entry for %s (saw %s)"
                        % (idx, data.get("indexers")))
    elif not any(i.get("ok") for i in health):
        problems.append("indexer %s not ok: %s" % (idx, health))
print("; ".join(problems))
' "$API_BODY" "$idx" "$want_accepted" "$want_ok" "$RELEASE")
  if [ -z "$out" ]; then
    pass "$label"
  else
    fail "$label: $out"
  fi
}

# Wait up to 30 s for the title to have at least one download row.
wait_for_download_item() {
  local deadline=$((SECONDS + 30)) n
  while [ "$SECONDS" -lt "$deadline" ]; do
    api GET "/api/v1/titles/$TID/downloads"
    n=$(python3 -c 'import json,sys; print(len(json.loads(sys.argv[1]).get("items") or []))' \
      "$API_BODY" 2>/dev/null || echo 0)
    if [ "$n" -ge 1 ]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# --- setup ---------------------------------------------------------------

setup_qb_config
setup_stack
setup_media_root
setup_app_config

# =========================================================================
# Case 1: public definition, search -> grab -> import
# =========================================================================
echo
echo "== Case 1: public definition, search -> grab -> import =="

# Only the Cardigann indexer may find releases.
set_indexer_enabled "Fakes" false

add_definition e2etracker

create_indexer "$PUBLIC_IDX" '{"name":"E2E Tracker","kind":"cardigann","definition_file":"e2etracker","url":"http://fakes:8000/tracker/","settings":{},"categories":[2000],"priority":25,"enabled":true}'
PUBLIC_ID=$NEW_ID
api POST "/api/v1/indexers/$PUBLIC_ID/test"
assert_ok "saved public indexer test" true

check_api "create title" POST /api/v1/titles '{"tmdb_id":900001,"type":"movie"}'
TID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$API_BODY")
pass "title id $TID"

if wait_for_download_item; then
  pass "automatic search produced a download"
else
  echo "NOTE: no download after 30 s, grabbing an accepted release manually"
  api GET "/api/v1/titles/$TID/releases?refresh=true"
  RID=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for r in data.get("releases") or []:
    if r.get("indexer_name") == sys.argv[2] and r.get("accepted"):
        print(r["id"])
        break
' "$API_BODY" "$PUBLIC_IDX")
  if [ -z "$RID" ]; then
    fail "no accepted release from $PUBLIC_IDX to grab: $API_BODY"
  else
    api POST "/api/v1/releases/$RID/grab"
    if [ "$API_CODE" = 201 ]; then
      pass "grab release $RID"
    else
      fail "grab release $RID: HTTP $API_CODE body: $API_BODY"
    fi
  fi
fi

assert_release "releases list has the movie from $PUBLIC_IDX (accepted)" "$PUBLIC_IDX" yes no

wait_for_import "$TID"

if $C exec -T app test -f "$IMPORTED_FILE" >/dev/null 2>&1; then
  pass "imported file on disk: $IMPORTED_FILE"
else
  fail "imported file missing (expected: $IMPORTED_FILE)"
  $C exec -T app sh -c 'find /data/media /data/downloads -maxdepth 4' 2>&1 | head -50 || true
fi

api GET "/api/v1/titles/$TID/downloads"
DL_NAME=$(python3 -c '
import json, sys
for d in json.loads(sys.argv[1]).get("items") or []:
    name = d.get("release_name") or d.get("name") or ""
    if name.startswith(sys.argv[2]):
        print(name)
        break
' "$API_BODY" "$RELEASE")
if [ "$DL_NAME" = "$RELEASE" ] || [ "$DL_NAME" = "$RELEASE.mkv" ]; then
  pass "download item name matches the release ($DL_NAME)"
else
  fail "download item name: got '$DL_NAME', expected '$RELEASE' (with or without .mkv): $API_BODY"
fi

ST=$(state_json)
DOWNLOADS=$(state_num "$ST" downloads)
if [ "$DOWNLOADS" -ge 1 ]; then
  pass "fake tracker served the .torrent (downloads=$DOWNLOADS)"
else
  fail "fake tracker downloads=$DOWNLOADS (expected >= 1)"
fi

# =========================================================================
# Case 2: login-protected definition, wrong password, expiry, re-login
# =========================================================================
echo
echo "== Case 2: login, wrong password, expiry, re-login =="

add_definition e2etracker-login

DRAFT_WRONG=$(python3 -c '
import json
print(json.dumps({
    "kind": "cardigann",
    "definition_file": "e2etracker-login",
    "url": "http://fakes:8000/tracker-login/",
    "settings": {"username": "e2e-user", "password": "wrong-password"},
}))
')
api POST /api/v1/indexers/test "$DRAFT_WRONG"
assert_ok "draft test with wrong password" false
ST=$(state_json)
FAILED=$(state_num "$ST" failed_logins)
if [ "$FAILED" -ge 1 ]; then
  pass "fake tracker recorded the failed login (failed_logins=$FAILED)"
else
  fail "fake tracker failed_logins=$FAILED (expected >= 1)"
fi

create_indexer "$LOGIN_IDX" '{"name":"E2E Tracker (login)","kind":"cardigann","definition_file":"e2etracker-login","url":"http://fakes:8000/tracker-login/","settings":{"username":"e2e-user","password":"e2e-tracker-pass"},"categories":[2000],"priority":25,"enabled":true}'
LOGIN_ID=$NEW_ID
api POST "/api/v1/indexers/$LOGIN_ID/test"
assert_ok "saved login indexer test" true
set_indexer_enabled "$PUBLIC_IDX" false

ST=$(state_json)
L1=$(state_num "$ST" logins)
if [ "$L1" -ge 1 ]; then
  pass "logins before expiry: $L1"
else
  fail "logins before expiry: $L1 (expected >= 1)"
fi

assert_release "login indexer returns the movie" "$LOGIN_IDX" no yes

fake_get /control/tracker/expire >/dev/null
ST=$(state_json)
SESSIONS=$(state_num "$ST" sessions)
if [ "$SESSIONS" -eq 0 ]; then
  pass "sessions expired (sessions=0)"
else
  fail "sessions after expiry: $SESSIONS (expected 0)"
fi

assert_release "login indexer returns the movie after expiry (re-login)" "$LOGIN_IDX" no yes

ST=$(state_json)
L2=$(state_num "$ST" logins)
if [ "$L2" -eq "$((L1 + 1))" ]; then
  pass "exactly one re-login (logins $L1 -> $L2)"
else
  fail "logins after expiry: $L2 (expected $((L1 + 1)))"
fi

# Case 3: the login session survives an app restart
ST=$(state_json)
L3=$(state_num "$ST" logins)
S3=$(state_num "$ST" sessions)
if [ "$S3" -ge 1 ]; then
  pass "live sessions on the fake tracker after expiry: $S3"
else
  fail "no live sessions on the fake tracker after expiry"
fi
if ! $C restart app; then
  fail "compose restart app failed"
  exit 1
fi
healthy=0
for _ in $(seq 1 60); do
  curl -fsS -m 5 "$APP/api/health" >/dev/null 2>&1 && healthy=1 && break
  sleep 2
done
if [ "$healthy" -eq 1 ]; then
  pass "app healthy after restart"
else
  fail "app unhealthy after restart"
  $C logs --tail 40 app
  exit 1
fi
api POST /api/v1/auth/login '{"name":"admin","password":"e2e-admin-password"}'
if [ "$API_CODE" -eq 200 ]; then
  pass "app login works after the restart"
else
  fail "app login after restart: HTTP $API_CODE"
fi
assert_release "login indexer returns the movie after an app restart" "$LOGIN_IDX" no yes
ST=$(state_json)
L4=$(state_num "$ST" logins)
if [ "$L4" -eq "$L3" ]; then
  pass "no new login after the restart (logins stay $L3)"
else
  fail "logins after restart: $L4 (expected $L3): the session was not persisted"
fi
api GET /api/v1/indexers
if [ "$API_CODE" -eq 200 ] && ! printf '%s' "$API_BODY" | grep -q session_encrypted; then
  pass "indexer list does not expose session_encrypted"
else
  fail "session_encrypted exposed via the indexers API (HTTP $API_CODE)"
fi

# Secrets must not leak through the API or the logs.
api GET /api/v1/indexers
if [ "$API_CODE" != 200 ] || ! printf '%s' "$API_BODY" | grep -qF "$LOGIN_IDX"; then
  fail "indexers list unusable for the secret check: HTTP $API_CODE body: $API_BODY"
elif printf '%s' "$API_BODY" | grep -qF "$TRACKER_PASS"; then
  fail "indexers API leaks the tracker password"
else
  pass "indexers API hides the tracker password"
fi

# A failed or empty logs call must fail, never pass vacuously: the app's
# uvicorn logger always writes "Application startup complete." at boot.
if ! APP_LOGS=$($C logs app 2>&1); then
  fail "docker compose logs app failed: $APP_LOGS"
elif ! printf '%s' "$APP_LOGS" | grep -qF 'Application startup complete'; then
  fail "app logs unusable (no startup line): $(printf '%s' "$APP_LOGS" | head -5)"
else
  if printf '%s' "$APP_LOGS" | grep -qF "$TRACKER_PASS"; then
    fail "app logs contain the tracker password"
  else
    pass "app logs hide the tracker password"
  fi
  if printf '%s' "$APP_LOGS" | grep -qF 'wrong-password'; then
    fail "app logs contain the wrong password"
  else
    pass "app logs hide the wrong password"
  fi
fi

# --- summary -------------------------------------------------------------
echo
echo "$passes assertion(s) passed"
if [ "$failures" -eq 0 ]; then
  echo "ALL PASS"
else
  echo "$failures FAILURE(S)"
  exit 1
fi
