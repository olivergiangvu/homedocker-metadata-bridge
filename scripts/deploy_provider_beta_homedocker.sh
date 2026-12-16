#!/usr/bin/env bash
# One-service on-demand beta deployment; restore v1.0.3 on failed acceptance.
set -Eeuo pipefail
umask 077
[[ $# == 1 && "$EUID" == 0 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Usage: sudo bash deploy_provider_beta_homedocker.sh <CI-qualified commit SHA>" >&2; exit 2;
}
REF="$1"
BASELINE=d5725082abea7379e5f3a51553f21e7f951af478
C=homedocker-metadata-bridge
TARGET=homedocker-metadata-bridge:1.1.0-beta.4
REPO=https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge
ROOT="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$C")"
CF="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$C")"
PROJECT="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$C")"
SERVICE="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$C")"
OLD_REF="$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")"
OLD_IMAGE="$(docker inspect -f '{{.Config.Image}}' "$C")"
OLD_ID="$(docker inspect -f '{{.Image}}' "$C")"
[[ "$ROOT" =~ ^/[A-Za-z0-9_./-]+$ && "$CF" == "$ROOT/"* && "$CF" != *,* &&
   -f "$CF" && -f "$ROOT/bridge.py" && -f "$ROOT/.env" &&
   -f "$ROOT/overrides.json" && -n "$PROJECT" && "$SERVICE" == metadata-bridge &&
   "$OLD_REF" == "$BASELINE" && "$OLD_IMAGE" == homedocker-metadata-bridge:1.0.3 &&
   "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$OLD_ID")" == "$BASELINE" ]] || {
  echo "Expected qualified v1.0.3 image and Compose layout; no changes made." >&2; exit 2;
}
cd "$ROOT"
compose() { docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$CF" "$@"; }
blob() { git hash-object "$1"; }
fetch() { curl -fsSL --retry 2 --max-time 120 "$REPO/$1/$2" -o "$3"; chmod 0644 "$3"; }
health() {
  local version="$1"
  for _ in $(seq 1 45); do
    if curl -fsS --max-time 2 http://127.0.0.1:18123/health 2>/dev/null |
       python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert s["status"]=="ok" and s["version"]==sys.argv[1]' "$version" 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}
WORK="$(mktemp -d)"
SWAPPED=0
cleanup() {
  local rc=$?
  trap - EXIT INT TERM HUP
  if [[ "$SWAPPED" == 1 ]]; then
    echo "=== SANITIZED RESOLVER DIAGNOSTICS ==="
    docker logs --tail 400 "$C" 2>&1 | grep -E "Provider resolver (event|result)=|Provider rating additions" | tail -n 50 || true
    echo "=== RESTORE VERIFIED V1.0.3 ==="
    if restore; then
      echo "Previous verified runtime restored: $BASELINE"
    else
      echo "RESTORE FAILED: retain persistent data and inspect the service. Diagnostic source: $WORK" >&2
      exit 1
    fi
  fi
  rm -rf -- "$WORK"
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
mkdir -p "$WORK/target/web" "$WORK/target/scripts" "$WORK/old"
chmod 0755 "$WORK/target" "$WORK/target/web" "$WORK/target/scripts"
fetch "$BASELINE" bridge.py "$WORK/old/bridge.py"
fetch "$BASELINE" compose.yml "$WORK/old/compose.yml"
[[ "$(blob "$WORK/old/bridge.py")" == fb5756578e690a542e6c25511734cb9dcacd0b6b &&
   "$(blob "$WORK/old/compose.yml")" == b29d046a1cdd8979561d28f97c057bf8e3e6ef29 &&
   "$(blob bridge.py)" == "$(blob "$WORK/old/bridge.py")" &&
   "$(blob "$CF")" == "$(blob "$WORK/old/compose.yml")" &&
   "$(compose config --images)" == "$OLD_IMAGE" ]]
while read -r expected f; do
  fetch "$REF" "$f" "$WORK/target/$f"
  [[ "$(blob "$WORK/target/$f")" == "$expected" ]] || {
    echo "Candidate checksum mismatch: $f" >&2; exit 2;
  }
done <<'HASHES'
70539b38d89d7bf70f9f539b6d7db07290ab502a bridge.py
c492c7f259b2cd0c3ce7db7ce48718632a180222 compose.yml
15a867152997073a8dba0997a3dc39e485fbc821 Dockerfile
1628d89b4e5e22639eef39c8ed1e42f639996a89 episode_ratings.py
d313cb3d116f418f92e5c345f752297cd0fd019a imdb_index_builder.py
4842b27b1a704f154eb8abc3124d4a2cb28047a3 refresh_scheduler.py
d6ace29cd88fc9aa3395ab6b2956bbc5568102e5 imdb_native.cpp
d82be0e554237ab3c4229bc8aa04f2ee3faa4f4b dashboard.py
5bc489dfa08d9d6483c33d2d1090859cec982921 source_config.py
e735881c00c68dbc09cf274d0b8efc4670402d23 web/index.html
977db3492a8dba90b4ad03f2a9437bce4e7d11d1 web/style.css
7d299c2b2c9a53bc755a865d3931756dacca40a8 web/app.js
ca21ec9a747c27843c3550932e15b6eb1b1b9e1e web/icon.svg
7e8b71a58ae3d850f7b509bbf24f454370b14331 identity_shadow.py
aab6e5250b1e95afcb539e59c92fe4835966d148 identity_worker.py
fe909e224b9ba8ba63ed5b2d5d6c4a20df7482aa identity_snapshot.py
c44c07a5df0851ecd7b2701331c52456f27536d9 identity_runtime.py
e218b7984b362f084f794cd42b3e7e60e833a371 scripts/audit_provider_runtime.py
d07488cb916c7508a8538a4743338094b0b570b7 provider_ratings.py
c09cc127883f4e3fd5de4b213d0a88cc585229a5 scripts/audit_universal_ratings.py
cc920d7c0a428a44c5e733ebd1b54e5bcbc9ccac scripts/audit_final_cache.py
435f315c2ebaddf8bd77297fa19c0e9dbcd3d20b .dockerignore
HASHES
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).rglob("*.py")]' "$WORK/target"
# Accept the same own application Client ID as the successful fast probe.
# Strip accidental surrounding whitespace; verify the actual API rather than
# assuming a fixed hexadecimal credential format. Never print credentials.
IFS= read -r -s -p "Trakt Client ID (same as Fast Path probe): " TRAKT_CLIENT_ID </dev/tty; echo
TRAKT_CLIENT_ID="$(printf '%s' "$TRAKT_CLIENT_ID" | python3 -B -c 'import sys; print(sys.stdin.read().strip(),end="")')"
export TRAKT_CLIENT_ID
python3 -B - <<'PY'
import json, os, urllib.request, urllib.error
key = os.environ["TRAKT_CLIENT_ID"]
if not 1 <= len(key) <= 512 or not all(33 <= ord(c) <= 126 for c in key):
    raise SystemExit("Invalid Trakt Client ID: empty or contains internal whitespace/control characters")
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
try:
    request = urllib.request.Request(
        "https://api.trakt.tv/shows/tt22248376",
        headers={"trakt-api-key": key, "trakt-api-version": "2",
                 "Accept": "application/json", "User-Agent": "HomeDocker-Metadata/1.1"})
    with urllib.request.build_opener(NoRedirect).open(request, timeout=12) as response:
        data = response.read(65537)
        if len(data) > 65536:
            raise ValueError("payload bound")
        ids = json.loads(data)["ids"]
        if ids.get("imdb") != "tt22248376" or type(ids.get("trakt")) is not int or ids["trakt"] <= 0:
            raise ValueError("parent mismatch")
except urllib.error.HTTPError as exc:
    raise SystemExit("Trakt credential preflight failed: HTTP %d; no deployment changes" % exc.code) from None
except Exception as exc:
    raise SystemExit("Trakt credential preflight failed: " + type(exc).__name__ + "; no deployment changes") from None
print("Trakt credential preflight PASS")
PY
IFS= read -r -s -p "TMDB API key or token (optional): " TMDB_API_KEY </dev/tty; echo
TMDB_API_KEY="$(printf '%s' "$TMDB_API_KEY" | python3 -B -c 'import sys; s=sys.stdin.read().strip(); print(s[7:].strip() if s.lower().startswith("bearer ") else s,end="")')"
export TRAKT_CLIENT_ID TMDB_API_KEY PROVIDER_RATINGS_ENABLED=1
docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config -q
DB="$ROOT/ratings-data/imdb-ratings.sqlite"
DEPLOYED="$ROOT/ratings-data/deployed-ref"
[[ -s "$DB" && -f "$ROOT/ratings-data/.scheduler.lock" && -f "$DEPLOYED" &&
   "$(cat "$DEPLOYED")" == "$BASELINE" ]]
exec 9<>"$ROOT/ratings-data/.scheduler.lock"
flock -n 9 || { echo "Refresh or source activation running; no changes made." >&2; exit 2; }
[[ ! -e "$ROOT/ratings-data/sources.apply.json" ]]
DB_BEFORE="$(stat -c '%d:%i:%s:%y' "$DB")"
ENV_BEFORE="$(sha256sum .env)"
OVERRIDES_BEFORE="$(sha256sum overrides.json)"
source_state() {
  curl -fsS --max-time 5 http://127.0.0.1:18124/ui/api/sources |
    python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert not s["pending_restart"] and not s["applying"] and not s["activation_error"]; print(s["active_revision"])'
}
SOURCE_BEFORE="$(source_state)"
verify_private() {
  [[ "$(stat -c '%d:%i:%s:%y' "$DB")" == "$DB_BEFORE" &&
     "$(sha256sum .env)" == "$ENV_BEFORE" &&
     "$(sha256sum overrides.json)" == "$OVERRIDES_BEFORE" &&
     "$(source_state)" == "$SOURCE_BEFORE" ]]
}
set_ref() {
  printf '%s\n' "$1" > "$DEPLOYED"
}
restore() {
  docker tag "$OLD_ID" "$OLD_IMAGE" || return 1
  install -m 0644 "$WORK/old/bridge.py" bridge.py.restore || return 1
  install -m 0644 "$WORK/old/compose.yml" "$CF.restore" || return 1
  mv -f bridge.py.restore bridge.py || return 1
  mv -f "$CF.restore" "$CF" || return 1
  compose config -q || return 1
  compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE" || return 1
  health 1.0.3 || return 1
  [[ "$(docker inspect -f '{{.Image}}' "$C")" == "$OLD_ID" ]] || return 1
  set_ref "$BASELINE" || return 1
  verify_private || return 1
}
echo "=== BASELINE V1.0.3 ==="
timeout 120 python3 -B "$WORK/target/scripts/audit_provider_runtime.py" baseline "$WORK/baseline.json"
verify_private
echo "=== BUILD PINNED ON-DEMAND BETA ==="
docker build --label "org.opencontainers.image.revision=$REF" -t "$TARGET" "$WORK/target"
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET")" == "$REF" ]]
SWAPPED=1
install -m 0644 "$WORK/target/bridge.py" bridge.py.beta-new
install -m 0644 "$WORK/target/compose.yml" "$CF.beta-new"
mv -f bridge.py.beta-new bridge.py
mv -f "$CF.beta-new" "$CF"
compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE"
health 1.1.0-beta.4
[[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")" == "$REF" ]]
set_ref "$REF"
[[ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18123/ui/api/status)" == 404 ]]
timeout 360 python3 -B "$WORK/target/scripts/audit_provider_runtime.py" candidate "$WORK/baseline.json"
timeout 300 docker exec -i "$C" python3 -B - < "$WORK/target/scripts/audit_universal_ratings.py" | tee "$WORK/generic.log"
python3 -B - "$WORK/generic.log" <<'PY'
import json,sys
lines=[x for x in open(sys.argv[1]) if x.startswith("SUMMARY ")]
assert len(lines)==1
s=json.loads(lines[0][8:])
assert s["checked"]==336 and s["series_checked"]==24 and not any(s.get(k,0) for k in ("missing","mismatch","upstream_unavailable")), s
PY
timeout 180 python3 -B "$WORK/target/scripts/audit_final_cache.py" | tee "$WORK/core.log"
python3 -B - "$WORK/core.log" <<'PY'
import re,sys,statistics
rows=re.findall(r"regular=(\d+) expected=(\d+) rated=(\d+) first=[\d.]+ms warm=([\d.]+)ms max=[\d.]+ms prior=[\d.]+ms parity=(True|False) final_hit_delta=(\d+)",open(sys.argv[1]).read())
assert len(rows)==8, "core audit incomplete"
assert all(int(a)>=int(b) and int(c)>=int(b) and p=="True" and int(h)>=7 for a,b,c,w,p,h in rows), "core rating/cache regression"
assert sum(int(r[1]) for r in rows)==474
print("CORE PASS: 474 baseline ratings; warm median",statistics.median(float(r[3]) for r in rows),"ms")
PY
verify_private
docker stats --no-stream "$C"
[[ "$(docker inspect -f '{{.State.OOMKilled}}:{{.RestartCount}}' "$C")" == false:0 ]]
curl -fsS --max-time 5 http://127.0.0.1:18124/ui/api/status |
python3 -B -c 'import json,sys; s=json.load(sys.stdin); print("SYSTEM",json.dumps(s["system"])); assert s["health"]=="ok" and s["ratings"]["status"]=="ready"'
SWAPPED=0
echo "ON-DEMAND BETA ACCEPTED BY LIVE AUDIT; candidate remains active: $REF"
echo "Credentials are in current container environment only; future Compose recreation requires re-supplying keys."
echo "Private .env, overrides and IMDb database unchanged."
