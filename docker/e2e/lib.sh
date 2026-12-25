#!/usr/bin/env bash
# Shared library for docker/e2e test scripts.
# Source this from your test script after declaring shared variables.
#
# Required variables (declare before sourcing):
#   RUN                    - .run directory (e.g. ".run")
#   PROJECT                - docker compose project name (e.g. "all-togetharr-e2e")
#   C                      - docker compose command (e.g. "docker compose -f compose.yml")
#   APP                    - app base URL (e.g. "http://127.0.0.1:18090")
#   QB                     - qBittorrent WebUI URL (e.g. "http://127.0.0.1:18091")
#   JF                     - Jellyfin URL (e.g. "http://127.0.0.1:18096")
#   API_JAR                - cookie jar path for app API calls
#   MEDIA_ROOT_PATH        - media root directory (e.g. "/data/media/movies")
#   INDEXER_CATEGORIES     - indexer categories array string (e.g. "[2000]")
#   JELLYFIN_LIBRARY_NAME  - Jellyfin virtual library name (e.g. "Movies")
#   JELLYFIN_COLLECTION_TYPE - Jellyfin collection type (e.g. "movies" or "tvshows")
#   JELLYFIN_LIBRARY_PATH  - Jellyfin library scan path (e.g. "/data/media/movies")

failures=0

pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; failures=$((failures + 1)); }

cleanup() {
  if [ "${KEEP:-0}" != "1" ]; then
    $C down -v --remove-orphans >/dev/null 2>&1 || true
    docker volume rm -f $(docker volume ls -q --filter "label=com.docker.compose.project=$PROJECT") >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

# Step 0: stage a fresh qBittorrent config with a known WebUI password.
setup_qb_config() {
  rm -rf "$RUN/qbittorrent"
  mkdir -p "$RUN/qbittorrent"
  cp qbittorrent/qBittorrent.conf "$RUN/qbittorrent/qBittorrent.conf"
  python3 - "$RUN/qbittorrent/qBittorrent.conf" <<'PY'
import base64, hashlib, re, sys
path = sys.argv[1]
text = open(path).read()
m = re.search(r'WebUI\\Password_PBKDF2=@ByteArray\(([A-Za-z0-9+/=]+):([A-Za-z0-9+/=]+)\)', text)
salt = base64.b64decode(m.group(1)) if m else base64.b64decode("cuYEJoKpU9BPrce0EoVFeA==")
digest = hashlib.pbkdf2_hmac("sha256", b"e2e-password", salt, 100000)
value = f"@ByteArray({base64.b64encode(salt).decode()}:{base64.b64encode(digest).decode()})"
if m:
    text = re.sub(r'WebUI\\Password_PBKDF2=.*', f'WebUI\\Password_PBKDF2={value}', text)
else:
    text = text.replace('[Preferences]', f'[Preferences]\nWebUI\\Password_PBKDF2={value}', 1)
if not re.search(r'(?m)^WebUI\\Address=', text):
    text = text.replace('[Preferences]', '[Preferences]\nWebUI\\Address=*', 1)
open(path, "w").write(text)
PY
  pass "qBittorrent config staged in $RUN/qbittorrent"
}

# Step 1: start the stack and wait for each service.
setup_stack() {
  $C down -v --remove-orphans >/dev/null 2>&1 || true
  docker volume rm -f \
    "${PROJECT}_config" "${PROJECT}_data" "${PROJECT}_jellyfin-cache" \
    "${PROJECT}_jellyfin-data" "${PROJECT}_qbittorrent-config" >/dev/null 2>&1 || true
  $C up -d --build

  wait_for() {
    local name=$1 expect=$2; shift 2
    local i out
    for i in $(seq 1 60); do
      out=$(curl -fsS -m 5 "$@" 2>/dev/null || true)
      if [ -z "$expect" ] || [[ "$out" == *"$expect"* ]]; then
        pass "$name"
        return 0
      fi
      sleep 2
    done
    fail "$name (expected body containing '$expect', last: ${out:-<no response>})"
    return 1
  }

  wait_for "app /api/health" "" "$APP/api/health" \
    || { $C logs --tail 40 app; exit 1; }
  wait_for "qbittorrent WebUI login" "Ok." -X POST -d 'username=admin&password=e2e-password' "$QB/api/v2/auth/login" \
    || { $C logs --tail 40 qbittorrent; exit 1; }
  wait_for "jellyfin /health" "Healthy" "$JF/health" \
    || { $C logs --tail 40 jellyfin; exit 1; }
}

# Step 2: make sure the media root exists and is owned by the app user.
setup_media_root() {
  if ! $C exec -T app sh -c "mkdir -p $MEDIA_ROOT_PATH && chown -R 1000:1000 /data" >/dev/null 2>&1; then
    $C exec -T -u 0 app sh -c "mkdir -p $MEDIA_ROOT_PATH && chown -R 1000:1000 /data"
  fi
  pass "media root prepared"
}

# Steps 3-4: configure the app (auth, settings, indexer, download client)
# and run the Jellyfin wizard (library + API key).
setup_app_config() {
  : > "$API_JAR"

  # api METHOD PATH [JSON_BODY] -> sets API_CODE / API_BODY
  api() {
    local method=$1 path=$2 body=${3:-} resp attempt
    for attempt in 1 2 3; do
      if [ -n "$body" ]; then
        resp=$(curl -sS -m 30 -X "$method" -b "$API_JAR" -c "$API_JAR" \
          -H 'Content-Type: application/json' -d "$body" \
          -w $'\n%{http_code}' "$APP$path" 2>/dev/null || true)
      else
        resp=$(curl -sS -m 30 -X "$method" -b "$API_JAR" -c "$API_JAR" \
          -H 'Content-Type: application/json' \
          -w $'\n%{http_code}' "$APP$path" 2>/dev/null || true)
      fi
      API_CODE=${resp##*$'\n'}
      case "$API_CODE" in
        000|'') sleep 2; continue ;;
      esac
      break
    done
    API_BODY=${resp%$'\n'*}
  }

  check_api() {
    local label=$1 method=$2 path=$3 body=${4:-}
    api "$method" "$path" "$body"
    case "$API_CODE" in
      2*) pass "$label (HTTP $API_CODE)" ;;
      *) fail "$label: HTTP $API_CODE body: $API_BODY" ;;
    esac
  }

  api POST /api/v1/auth/setup '{"name":"admin","password":"e2e-admin-password"}'
  if [ "$API_CODE" = 201 ] || [ "$API_CODE" = 200 ]; then
    pass "auth setup (HTTP $API_CODE)"
  elif [ "$API_CODE" = 409 ]; then
    api POST /api/v1/auth/login '{"name":"admin","password":"e2e-admin-password"}'
    if [ "$API_CODE" = 200 ] || [ "$API_CODE" = 201 ]; then
      pass "auth login (account already exists)"
    else
      fail "auth: setup 409 then login HTTP $API_CODE body: $API_BODY"
    fi
  else
    fail "auth setup: HTTP $API_CODE body: $API_BODY"
  fi

  check_api "settings tmdb.api_key" PUT /api/v1/settings/tmdb.api_key '{"value":"e2e"}'
  check_api "root folder" POST /api/v1/root-folders '{"path":"'"$MEDIA_ROOT_PATH"'"}'
  check_api "indexer" POST /api/v1/indexers '{"name":"Fakes","base_url":"http://fakes:8000/api","api_key":"e2e","categories":'"$INDEXER_CATEGORIES"',"priority":25,"enabled":true}'
  check_api "download client" PUT /api/v1/download-client '{"kind":"qbittorrent","base_url":"http://qbittorrent:8080","username":"admin","password":"e2e-password","category":"all-togetharr","enabled":true}'
}

# Steps 4-5: Jellyfin wizard, user token, library, API key, media server config.
JF_TOKEN=""
JF_USER_ID=""
JF_KEY=""

run_jellyfin_wizard() {
  JF_AUTH='MediaBrowser Client="e2e", Device="e2e", DeviceId="e2e", Version="1.0"'

  # jf METHOD PATH [JSON_BODY] -> sets JF_CODE / JF_BODY
  jf() {
    local method=$1 path=$2 body=${3:-} header resp
    if [[ "$path" == /Startup/* ]]; then
      header="X-Emby-Authorization: $JF_AUTH"
    else
      local auth="$JF_AUTH"
      [ -n "${JF_TOKEN:-}" ] && auth="$JF_AUTH, Token=\"$JF_TOKEN\""
      header="Authorization: $auth"
    fi
    if [ -n "$body" ]; then
      resp=$(curl -sS -X "$method" -H "$header" -H 'Content-Type: application/json' -d "$body" \
        -w $'\n%{http_code}' "$JF$path" || true)
    else
      resp=$(curl -sS -X "$method" -H "$header" \
        -w $'\n%{http_code}' "$JF$path" || true)
    fi
    JF_CODE=${resp##*$'\n'}
    JF_BODY=${resp%$'\n'*}
  }

  check_jf() {
    local label=$1 method=$2 path=$3 body=${4:-}
    jf "$method" "$path" "$body"
    case "$JF_CODE" in
      2*) pass "$label (HTTP $JF_CODE)" ;;
      *) fail "$label: HTTP $JF_CODE body: $JF_BODY" ;;
    esac
  }

  check_jf "jellyfin wizard: configuration" POST /Startup/Configuration '{"UICulture":"en-US","MetadataCountryCode":"US","PreferredMetadataLanguage":"en"}'
  check_jf "jellyfin wizard: read user" GET /Startup/User
  check_jf "jellyfin wizard: create user" POST /Startup/User '{"Name":"admin","Password":"e2e-jf-password"}'
  check_jf "jellyfin wizard: remote access" POST /Startup/RemoteAccess '{"EnableRemoteAccess":true,"EnableAutomaticPortMapping":false}'
  check_jf "jellyfin wizard: complete" POST /Startup/Complete

  jf POST /Users/AuthenticateByName '{"Username":"admin","Pw":"e2e-jf-password"}'
  if [ "$JF_CODE" = 200 ]; then
    JF_TOKEN=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["AccessToken"])' "$JF_BODY")
    JF_USER_ID=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["User"]["Id"])' "$JF_BODY" 2>/dev/null || true)
    pass "jellyfin user token"
  else
    fail "jellyfin authenticate: HTTP $JF_CODE body: $JF_BODY"
    JF_TOKEN=""
  fi

  if [ -n "$JF_TOKEN" ]; then
    local escaped_path
    escaped_path=$(python3 -c 'import sys; from urllib.parse import quote; print(quote(sys.argv[1], safe=""))' "$JELLYFIN_LIBRARY_PATH")
    check_jf "jellyfin library $JELLYFIN_LIBRARY_NAME" POST "/Library/VirtualFolders?name=$JELLYFIN_LIBRARY_NAME&collectionType=$JELLYFIN_COLLECTION_TYPE&paths=$escaped_path&refreshLibrary=false" '{"LibraryOptions":{}}'
    check_jf "jellyfin api key" POST '/Auth/Keys?app=all-togetharr'
    jf GET /Auth/Keys
    JF_KEY=$(python3 -c 'import json,sys; print(json.loads(sys.argv[1])["Items"][0]["AccessToken"])' "$JF_BODY" 2>/dev/null || true)
    if [ -n "$JF_KEY" ]; then
      pass "jellyfin api key"
    else
      fail "could not read jellyfin api key: $JF_BODY"
      JF_KEY=""
    fi
  else
    JF_KEY=""
    fail "skipping jellyfin library and api key (no user token)"
  fi

  if [ -n "$JF_KEY" ]; then
    check_api "media server" PUT /api/v1/media-server "{\"base_url\":\"http://jellyfin:8096\",\"api_key\":\"$JF_KEY\",\"enabled\":true}"
  else
    fail "skipping app media server config (no jellyfin key)"
  fi
}

# Step 6: wait for the download to complete and be imported.
# Poll the title's downloads for a "completed" item with a non-null imported_at.
wait_for_import() {
  local title_id=$1
  local deadline=$((SECONDS + 300))
  local done_flag=0 last_state=""
  while [ "$SECONDS" -lt "$deadline" ]; do
    api GET "/api/v1/titles/$title_id/downloads"
    local VERDICT
    VERDICT=$(python3 -c '
import json, sys
data = json.loads(sys.argv[1])
items = data.get("items") if isinstance(data, dict) else data
items = items or []
last = ""
err = ""
done = False
for d in items:
    s = d.get("state")
    if s:
        last = s
    if d.get("error_kind"):
        err = d.get("error_kind")
        break
    if s == "completed" and d.get("imported_at") is not None:
        done = True
if err:
    print("ERROR " + err)
elif done:
    print("DONE " + (last or "completed"))
else:
    print("WAIT " + (last or "unknown"))
' "$API_BODY" 2>/dev/null || echo "WAIT unknown")
    last_state=${VERDICT#* }
    case "$VERDICT" in
      ERROR\ *)
        fail "download failed: ${VERDICT#ERROR } (last state: $last_state)"
        $C logs --tail 40 app qbittorrent || true
        break
        ;;
      DONE\ *)
        done_flag=1
        break
        ;;
    esac
    sleep 5
  done
  if [ "$done_flag" = 1 ]; then
    pass "download completed and imported (state: $last_state)"
  elif [ "${VERDICT%% *}" != "ERROR" ]; then
    fail "download did not finish in 300s (last state: $last_state)"
    $C logs --tail 40 app qbittorrent || true
  fi
}
