#!/usr/bin/env bash
# End-to-end check of the request system and role-based access control.
# Creates an admin, configures request defaults, sets up notification
# channels, creates a Jellyfin requester user, submits a request, waits
# for import, verifies availability and notification delivery, and
# confirms the requester is gated from the downloads API.
# Usage: docker/e2e/test_requests.sh   (KEEP=1 to leave the stack running)
set -euo pipefail

cd "$(dirname "$0")"

C="docker compose -f compose.yml"
APP=http://127.0.0.1:18090
QB=http://127.0.0.1:18091
JF=http://127.0.0.1:18096
RUN=.run
PROJECT=all-togetharr-e2e

# Request-specific configuration
MEDIA_ROOT_PATH=/data/media/movies
INDEXER_CATEGORIES=[2000]
JELLYFIN_LIBRARY_NAME=Movies
JELLYFIN_COLLECTION_TYPE=movies
JELLYFIN_LIBRARY_PATH=/data/media/movies

API_JAR="$RUN/cookies"
REQ_JAR="$RUN/req_cookies"

# Source shared library
source lib.sh

# ── Setup (same as test_movies.sh) ──────────────────────────────────────

setup_qb_config
setup_stack
setup_media_root
setup_app_config
run_jellyfin_wizard

# ── Step 1: Request defaults (admin) ────────────────────────────────────

# Read the first quality profile id and root folder id.
api GET /api/v1/quality-profiles
QPID=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["items"][0]["id"])' "$API_BODY" 2>/dev/null || true)
if [ -z "$QPID" ]; then
  fail "could not read quality profile id: $API_BODY"
  exit 1
fi

api GET /api/v1/root-folders
RID=$(python3 -c 'import json,sys; d=json.loads(sys.argv[1]); print(d["items"][0]["id"])' "$API_BODY" 2>/dev/null || true)
if [ -z "$RID" ]; then
  fail "could not read root folder id: $API_BODY"
  exit 1
fi

# Set request defaults with movie ids, series ids null, series_monitor=all.
check_api "request defaults" PUT /api/v1/requests/settings \
  "{\"movie_quality_profile_id\":$QPID,\"movie_root_folder_id\":$RID,\"series_quality_profile_id\":null,\"series_root_folder_id\":null,\"series_monitor\":\"all\"}"

# ── Step 2: Notifications (admin) ───────────────────────────────────────

# Reset the catcher.
$C exec -T app python -c "import urllib.request; urllib.request.urlopen('http://fakes:8000/control/reset-caught').read()"
pass "catcher reset"

# Set ntfy base URL.
check_api "ntfy settings" PUT /api/v1/notifications/settings \
  '{"ntfy_base_url":"http://fakes:8000/catch/ntfy"}'

# Create a webhook channel.
check_api "webhook channel" POST /api/v1/notifications/channels \
  '{"type":"webhook","name":"e2e-webhook","enabled":true,"events":["requested","grabbed","imported","available"],"settings":{"url":"http://fakes:8000/catch/webhook"}}'

# ── Step 3: Jellyfin user ───────────────────────────────────────────────

jf POST /Users/New '{"Name":"jfkid","Password":"e2e-kid-password"}'
if [[ "$JF_CODE" =~ ^2[0-9][0-9]$ ]]; then
  JF_USER_ID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["Id"])' "$JF_BODY" 2>/dev/null || true)
  if [ -n "$JF_USER_ID" ]; then
    pass "jellyfin user created (id=$JF_USER_ID)"
  else
    fail "jellyfin user created but no Id in response: $JF_BODY"
  fi
else
  fail "jellyfin user creation: HTTP $JF_CODE body: $JF_BODY"
  JF_USER_ID=""
fi

# ── Step 4: Sign in as requester ────────────────────────────────────────

# req_api METHOD PATH [JSON_BODY] -> sets REQ_CODE / REQ_BODY (uses REQ_JAR).
req_api() {
  local method=$1 path=$2 body=${3:-} resp attempt
  for attempt in 1 2 3; do
    if [ -n "$body" ]; then
      resp=$(curl -sS -m 30 -X "$method" -b "$REQ_JAR" -c "$REQ_JAR" \
        -H 'Content-Type: application/json' -d "$body" \
        -w $'\n%{http_code}' "$APP$path" 2>/dev/null || true)
    else
      resp=$(curl -sS -m 30 -X "$method" -b "$REQ_JAR" -c "$REQ_JAR" \
        -H 'Content-Type: application/json' \
        -w $'\n%{http_code}' "$APP$path" 2>/dev/null || true)
    fi
    REQ_CODE=${resp##*$'\n'}
    case "$REQ_CODE" in
      000|'') sleep 2; continue ;;
    esac
    break
  done
  REQ_BODY=${resp%$'\n'*}
}

req_api POST /api/v1/auth/jellyfin '{"username":"jfkid","password":"e2e-kid-password"}'
if [ "$REQ_CODE" = 200 ]; then
  ROLE=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["role"])' "$REQ_BODY" 2>/dev/null || true)
  if [ "$ROLE" = "requester" ]; then
    pass "sign-in as requester (HTTP $REQ_CODE, role=$ROLE)"
  else
    fail "sign-in role=$ROLE (expected requester): $REQ_BODY"
    exit 1
  fi
else
  fail "sign-in: HTTP $REQ_CODE body: $REQ_BODY"
  exit 1
fi

# ── Step 5: Requester ntfy topic ────────────────────────────────────────

req_api PATCH /api/v1/auth/me/ntfy-topic '{"ntfy_topic":"kid-topic"}'
if [ "$REQ_CODE" = 200 ]; then
  pass "ntfy topic set (HTTP $REQ_CODE)"
else
  fail "ntfy topic: HTTP $REQ_CODE body: $REQ_BODY"
fi

# ── Step 6: Discover and request ────────────────────────────────────────

# Trending items.
req_api GET /api/v1/discover/trending
HAS_900K=$(python3 -c '
import json, sys
items = json.loads(sys.argv[1]).get("items", [])
print("yes" if any(i.get("tmdb_id") == 900001 for i in items) else "no")
' "$REQ_BODY" 2>/dev/null || echo "no")
if [ "$HAS_900K" = "yes" ]; then
  pass "trending contains tmdb_id 900001"
else
  fail "trending missing tmdb_id 900001: $REQ_BODY"
fi

# Submit the request.
req_api POST /api/v1/requests '{"tmdb_id":900001,"type":"movie"}'
if [ "$REQ_CODE" = 201 ]; then
  TID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["request"]["title_id"])' "$REQ_BODY" 2>/dev/null || true)
  REQ_ID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["request"]["id"])' "$REQ_BODY" 2>/dev/null || true)
  if [ -z "$TID" ] || [ -z "$REQ_ID" ]; then
    fail "could not read title/request ids from response: $REQ_BODY"
    exit 1
  fi
  pass "request created (HTTP $REQ_CODE, title_id=$TID, request_id=$REQ_ID)"
else
  fail "request: HTTP $REQ_CODE body: $REQ_BODY"
  exit 1
fi

# ── Step 7: Wait for the import ─────────────────────────────────────────

wait_for_import "$TID"

# ── Step 8: Requester sees available ────────────────────────────────────

deadline=$((SECONDS + 60))
while [ "$SECONDS" -lt "$deadline" ]; do
  req_api GET /api/v1/requests
  STATUS=$(python3 -c '
import json, sys
items = json.loads(sys.argv[1]).get("items", [])
for r in items:
    if r.get("id") == int(sys.argv[2]):
        print(r.get("status", ""))
        break
' "$REQ_BODY" "$REQ_ID" 2>/dev/null || echo "")
  if [ "$STATUS" = "available" ]; then
    pass "request is available (HTTP $REQ_CODE)"
    break
  fi
  sleep 5
done
if [ "$STATUS" != "available" ]; then
  fail "request not available after 60s (status=$STATUS, last: $REQ_BODY)"
fi

# ── Step 9: Notifications arrived (poll up to 90 s) ─────────────────────

WEBHOOK_OK="no"
NTFY_OK="no"
WEBHOOK_SEEN=""
NTFY_SEEN=""

notif_deadline=$((SECONDS + 90))
while [ "$SECONDS" -lt "$notif_deadline" ]; do
  # Webhook catcher (guard against transient docker exec failure).
  WEBHOOK_ENTRIES=$($C exec -T app python -c "import urllib.request,sys; print(urllib.request.urlopen('http://fakes:8000/caught?prefix=/catch/webhook').read().decode())" 2>/dev/null || true)
  WEBHOOK_CHECK=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
events = []
for entry in data.get("items", []):
    body = entry.get("body", "")
    try:
        obj = json.loads(body)
        events.append(obj.get("event", ""))
    except (json.JSONDecodeError, TypeError):
        pass
missing = {"requested","grabbed","imported","available"} - set(events)
if missing:
    seen = sorted(set(events))
    print("no|missing=" + ",".join(sorted(missing)) + "|seen=" + str(seen))
else:
    print("yes")
' "$WEBHOOK_ENTRIES" 2>/dev/null || echo "no|missing=none|seen=[]")
  case "$WEBHOOK_CHECK" in
    yes) WEBHOOK_OK="yes" ;;
    *)
      WEBHOOK_SEEN="$WEBHOOK_CHECK"
      ;;
  esac

  # ntfy kid-topic catcher.
  NTFY_ENTRIES=$($C exec -T app python -c "import urllib.request,sys; print(urllib.request.urlopen('http://fakes:8000/caught?prefix=/catch/ntfy/kid-topic').read().decode())" 2>/dev/null || true)
  NTFY_CHECK=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for entry in data.get("items", []):
    title = entry.get("title", "") or ""
    if title.startswith("Ready to watch:"):
        print("yes")
        break
else:
    print("no")
' "$NTFY_ENTRIES" 2>/dev/null || echo "no")
  if [ "$NTFY_CHECK" = "yes" ]; then
    NTFY_OK="yes"
  else
    NTFY_SEEN="$NTFY_ENTRIES"
  fi

  if [ "$WEBHOOK_OK" = "yes" ] && [ "$NTFY_OK" = "yes" ]; then
    break
  fi
  sleep 3
done

if [ "$WEBHOOK_OK" = "yes" ]; then
  pass "webhook events: requested, grabbed, imported, available"
else
  fail "webhook events after 90s: $WEBHOOK_SEEN"
fi

if [ "$NTFY_OK" = "yes" ]; then
  pass "ntfy kid-topic has Ready to watch: message"
else
  fail "ntfy kid-topic after 90s: no Ready to watch: title found"
fi

# ── Step 10: Gating ─────────────────────────────────────────────────────

req_api GET /api/v1/downloads
if [ "$REQ_CODE" = 403 ]; then
  pass "requester gets 403 on downloads"
else
  fail "requester downloads: HTTP $REQ_CODE (expected 403), body: $REQ_BODY"
fi

# ── Summary ─────────────────────────────────────────────────────────────

echo
if [ "$failures" -eq 0 ]; then
  echo "ALL PASS"
else
  echo "$failures FAILURE(S)"
  exit 1
fi
