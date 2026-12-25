#!/usr/bin/env bash
# Task 65b end-to-end check for a TV series.
# Brings up the e2e stack, configures the app for TV (series monitor=all),
# proves automatic search grabs S01E01, and asserts the file lands in the TV root,
# the import is recorded, and the episode appears in the Jellyfin library.
# Usage: docker/e2e/test_series.sh   (KEEP=1 to leave the stack running)
set -euo pipefail

cd "$(dirname "$0")"

C="docker compose -f compose.yml"
APP=http://127.0.0.1:18090
QB=http://127.0.0.1:18091
JF=http://127.0.0.1:18096
RUN=.run
PROJECT=all-togetharr-e2e

# Series-specific configuration
MEDIA_ROOT_PATH=/data/media/tv
INDEXER_CATEGORIES=[5000]
JELLYFIN_LIBRARY_NAME=Shows
JELLYFIN_COLLECTION_TYPE=tvshows
JELLYFIN_LIBRARY_PATH=/data/media/tv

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

# Step 6 (partial): add the series (monitored=all triggers automatic search)
check_api "create series" POST /api/v1/titles '{"tmdb_id":900002,"type":"series","monitor":"all"}'
TID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["id"])' "$API_BODY" 2>/dev/null || true)
if [ -z "$TID" ]; then
  fail "could not read title id: $API_BODY"
  exit 1
fi
pass "created series (id=$TID)"

# Verify season 1 has 2 episodes
api GET "/api/v1/titles/$TID"
SEASON1_EP=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        print(len(s.get("episodes", [])))
        break
' "$API_BODY" 2>/dev/null || echo "0")
if [ "$SEASON1_EP" = "2" ]; then
  pass "season 1 has 2 episodes"
else
  fail "season 1 has $SEASON1_EP episodes (expected 2)"
fi

# Automatic search handles the rest — wait for import
wait_for_import "$TID"

# Step 7: assert downloads list one item with episode_label S01E01
api GET "/api/v1/titles/$TID/downloads"
DL_EPISODE=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
for d in items:
    if d.get("episode_label") == "S01E01":
        print("yes")
        break
else:
    print("no")
' "$API_BODY" 2>/dev/null || echo "no")
if [ "$DL_EPISODE" = "yes" ]; then
  pass "downloads list has S01E01 item"
else
  fail "downloads list missing S01E01 episode_label"
fi

# Step 7b: file on disk
IMPORTED_FILE="/data/media/tv/E2E Show (2020)/Season 01/E2E Show (2020) - S01E01 - Pilot [WEBDL-1080p].mkv"
if $C exec -T app test -f "$IMPORTED_FILE" >/dev/null 2>&1; then
  pass "imported file on disk: $IMPORTED_FILE"
else
  fail "imported file missing (expected: $IMPORTED_FILE)"
  $C exec -T app sh -c 'find /data/media -maxdepth 5' 2>&1 | head -50 || true
fi

# Step 7c: title detail — E01 has file_id, E02 has null
api GET "/api/v1/titles/$TID"
E01_FILE_ID=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        for e in s.get("episodes", []):
            if e.get("episode_number") == 1:
                print("yes" if e.get("file_id") is not None else "no")
                break
        break
' "$API_BODY" 2>/dev/null || echo "no")
E02_FILE_ID=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        for e in s.get("episodes", []):
            if e.get("episode_number") == 2:
                print("yes" if e.get("file_id") is None else "no")
                break
        break
' "$API_BODY" 2>/dev/null || echo "no")
if [ "$E01_FILE_ID" = "yes" ]; then
  pass "E01 has non-null file_id"
else
  fail "E01 file_id should be non-null"
fi
if [ "$E02_FILE_ID" = "yes" ]; then
  pass "E02 has null file_id"
else
  fail "E02 file_id should be null"
fi

# Step 7d: history has an imported entry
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
  fail "history has no imported entry"
fi

# Step 7e: Phase 2b checks (wanted, calendar, iCal feed)

# 7e-1: wanted/episodes — should list S01E02 (missing, not yet downloaded)
api GET "/api/v1/wanted/episodes?page_size=100"
WANTED_EP=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items", [])
tid = int(sys.argv[2])
found_e02 = False
found_e01 = False
for i in items:
    if i.get("title_id") == tid and i.get("season_number") == 1 and i.get("episode_number") == 2:
        found_e02 = True
    if i.get("title_id") == tid and i.get("season_number") == 1 and i.get("episode_number") == 1:
        found_e01 = True
print("yes" if found_e02 else "no", "no" if found_e01 else "yes")
' "$API_BODY" "$TID" 2>/dev/null || echo "no no")
read -r WANTED_E02 WANTED_E01 <<< "$WANTED_EP"
if [ "$WANTED_E02" = "yes" ]; then
  pass "wanted lists S01E02"
else
  fail "wanted missing S01E02 (HTTP $API_CODE)"
fi
if [ "$WANTED_E01" = "yes" ]; then
  pass "wanted does not list S01E01"
else
  fail "wanted should not list S01E01 (already downloaded) (HTTP $API_CODE)"
fi

# 7e-2: calendar for March 2020
api GET "/api/v1/calendar?start=2020-03-01&end=2020-03-31"
CAL_EP=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items", [])
tid = int(sys.argv[2])
found = 0
e01_status = ""
e01_date = ""
e02_status = ""
e02_date = ""
for i in items:
    if i.get("title_id") == tid:
        found += 1
        if i.get("season_number") == 1 and i.get("episode_number") == 1:
            e01_status = i.get("status", "")
            e01_date = i.get("date", "")
        if i.get("season_number") == 1 and i.get("episode_number") == 2:
            e02_status = i.get("status", "")
            e02_date = i.get("date", "")
print(found, e01_status, e01_date, e02_status, e02_date)
' "$API_BODY" "$TID" 2>/dev/null || echo "0")
read -r CAL_COUNT CAL_E01_STATUS CAL_E01_DATE CAL_E02_STATUS CAL_E02_DATE <<< "$CAL_EP"
if [ "$CAL_COUNT" = "2" ]; then
  pass "calendar has 2 episodes for the title"
else
  fail "calendar has $CAL_COUNT episodes for the title (expected 2) (HTTP $API_CODE)"
fi
if [ "$CAL_E01_STATUS" = "downloaded" ] && [ "$CAL_E01_DATE" = "2020-03-01" ]; then
  pass "calendar E01: status=downloaded, date=2020-03-01"
else
  fail "calendar E01: status=$CAL_E01_STATUS date=$CAL_E01_DATE (expected downloaded/2020-03-01) (HTTP $API_CODE)"
fi
if [ "$CAL_E02_STATUS" = "missing" ] && [ "$CAL_E02_DATE" = "2020-03-08" ]; then
  pass "calendar E02: status=missing, date=2020-03-08"
else
  fail "calendar E02: status=$CAL_E02_STATUS date=$CAL_E02_DATE (expected missing/2020-03-08) (HTTP $API_CODE)"
fi

# 7e-3: get iCal feed path (session required)
api GET "/api/v1/calendar/feed"
PATH_VAL=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
print(data.get("path") or "")
' "$API_BODY" 2>/dev/null || echo "")
if [ -z "$PATH_VAL" ]; then
  fail "calendar feed: no path in response (HTTP $API_CODE)"
else
  pass "calendar feed: got path"
fi

# 7e-4: fetch iCal feed without session (no cookie jar)
if [ -n "$PATH_VAL" ]; then
  rm -f "$RUN/ical_body"
  FETCH_CODE_CT=$(curl -sS -m 30 -o "$RUN/ical_body" -w '%{http_code} %{content_type}' "$APP$PATH_VAL" 2>/dev/null || true)
  FETCH_CODE="${FETCH_CODE_CT%% *}"
  FETCH_CT="${FETCH_CODE_CT#* }"
  FETCH_FIRSTLINE=$(head -1 "$RUN/ical_body" 2>/dev/null | tr -d '\r' || true)

  # Prints "<valid> <noevent>": valid = starts BEGIN:VCALENDAR, ends END:VCALENDAR,
  # has VERSION:2.0; noevent = no BEGIN:VEVENT (show aired in 2020, outside window)
  VALID_ICAL=$(python3 -c '
import sys
body = sys.stdin.read().replace("\r", "")
lines = body.strip().split("\n")
start_ok = lines[0] == "BEGIN:VCALENDAR"
end_ok = lines[-1] == "END:VCALENDAR"
ver_ok = "VERSION:2.0" in lines
no_event = "BEGIN:VEVENT" not in body
print("yes" if (start_ok and end_ok and ver_ok) else "no", "yes" if no_event else "no")
' 2>/dev/null < "$RUN/ical_body" || echo "no no")
  read -r VALID_OK NO_EVENTS <<< "$VALID_ICAL"
  if [ "$FETCH_CODE" = "200" ] && [[ "$FETCH_CT" == text/calendar* ]] && [ "$VALID_OK" = "yes" ]; then
    pass "iCal feed is a valid VCALENDAR without a session (HTTP $FETCH_CODE, CT=$FETCH_CT)"
  else
    fail "iCal feed invalid: HTTP $FETCH_CODE CT=$FETCH_CT first_line=\"$FETCH_FIRSTLINE\" valid=$VALID_OK"
  fi

  # 7e-4b: feed has no events (separate pass/fail)
  if [ "$FETCH_CODE" = "200" ] && [ "$NO_EVENTS" = "yes" ]; then
    pass "iCal feed has no events (2020 show outside window)"
  else
    fail "iCal feed should have no events (HTTP $FETCH_CODE)"
  fi
fi

# 7e-5: wrong token -> 401, missing token -> 401
WRONG_CODE=$(curl -sS -m 30 -o /dev/null -w '%{http_code}' "$APP/api/v1/calendar/feed.ics?token=wrong-token" 2>/dev/null || echo "000")
if [ "$WRONG_CODE" = "401" ]; then
  pass "iCal feed: wrong token -> 401"
else
  fail "iCal feed: wrong token -> HTTP $WRONG_CODE (expected 401)"
fi
MISSING_CODE=$(curl -sS -m 30 -o /dev/null -w '%{http_code}' "$APP/api/v1/calendar/feed.ics" 2>/dev/null || echo "000")
if [ "$MISSING_CODE" = "401" ]; then
  pass "iCal feed: missing token -> 401"
else
  fail "iCal feed: missing token -> HTTP $MISSING_CODE (expected 401)"
fi

# Step 8: Jellyfin — poll for episode, mark played, sync
deadline=$((SECONDS + 120))
jf_count=0
while [ "$SECONDS" -lt "$deadline" ]; do
  jf GET '/Items?Recursive=true&IncludeItemTypes=Episode&Fields=Path'
  jf_count=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("TotalRecordCount", 0))' "$JF_BODY" 2>/dev/null || echo 0)
  if [ "$jf_count" -ge 1 ] 2>/dev/null; then
    break
  fi
  sleep 5
done
if [ "$jf_count" -ge 1 ] 2>/dev/null; then
  pass "jellyfin library has $jf_count episode(s)"
else
  fail "jellyfin library empty after 120s (last: $JF_BODY)"
fi

# Mark played and sync
if [ "$jf_count" -ge 1 ] 2>/dev/null && [ -n "${JF_TOKEN:-}" ] && [ -n "${JF_USER_ID:-}" ] && [ -n "${JF_KEY:-}" ]; then
  jf GET '/Items?Recursive=true&IncludeItemTypes=Episode&Fields=Path'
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
    EPISODES_SYNCED=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1]).get("episodes", -1))' "$API_BODY" 2>/dev/null || echo -1)
    if [ "$API_CODE" = 200 ] && [ "$MATCHED" = "1" ] && [ "$EPISODES_SYNCED" = "1" ]; then
      pass "media-server sync (matched=1, episodes=1)"
    else
      fail "media-server sync: HTTP $API_CODE body: $API_BODY"
    fi
    api GET "/api/v1/titles/$TID"
    E01_JF_URL=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        for e in s.get("episodes", []):
            if e.get("episode_number") == 1:
                u = e.get("jellyfin_url", "")
                print("yes" if u and u.endswith("/web/#/details?id=" + sys.argv[2]) else "no")
                break
        break
' "$API_BODY" "$JF_ITEM_ID" 2>/dev/null || echo "no")
    if [ "$E01_JF_URL" = "yes" ]; then
      pass "E01 jellyfin_url points at the item"
    else
      fail "E01 jellyfin_url: $API_BODY"
    fi
    E01_WATCHED=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        for e in s.get("episodes", []):
            if e.get("episode_number") == 1:
                print("yes" if e.get("watched_by") == ["admin"] else "no")
                break
        break
' "$API_BODY" 2>/dev/null || echo "no")
    if [ "$E01_WATCHED" = "yes" ]; then
      pass "E01 watched_by admin"
    else
      fail "E01 watched_by: $API_BODY"
    fi
    E02_JF_URL=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
for s in data.get("seasons", []):
    if s.get("season_number") == 1:
        for e in s.get("episodes", []):
            if e.get("episode_number") == 2:
                print("yes" if e.get("jellyfin_url") is None else "no")
                break
        break
' "$API_BODY" 2>/dev/null || echo "no")
    if [ "$E02_JF_URL" = "yes" ]; then
      pass "E02 jellyfin_url is null"
    else
      fail "E02 jellyfin_url should be null: $API_BODY"
    fi
    SERIES_WATCHED=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
print("yes" if data.get("watched_by") == ["admin"] else "no")
' "$API_BODY" 2>/dev/null || echo "no")
    if [ "$SERIES_WATCHED" = "yes" ]; then
      pass "series watched_by admin"
    else
      fail "series watched_by: $API_BODY"
    fi
  fi
else
  fail "jellyfin sync skipped (library check failed or jellyfin token/user id missing)"
fi

# Step 9: summary
echo
if [ "$failures" -eq 0 ]; then
  echo "ALL PASS"
else
  echo "$failures FAILURE(S)"
  exit 1
fi
