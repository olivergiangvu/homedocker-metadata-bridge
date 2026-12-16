#!/usr/bin/env bash
# Promote accepted beta.4 to managed-config beta.5; restore beta.4 on failure.
set -Eeuo pipefail
umask 077
[[ $# == 1 && "$EUID" == 0 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Usage: sudo bash deploy_config_beta_homedocker.sh <CI-qualified commit SHA>" >&2; exit 2;
}
REF="$1"
BASELINE=e9e123895de4465ce2fa93961c60e7eed2f6c676
C=homedocker-metadata-bridge
TARGET=homedocker-metadata-bridge:1.1.0-beta.5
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
   "$OLD_REF" == "$BASELINE" && "$OLD_IMAGE" == homedocker-metadata-bridge:1.1.0-beta.4 &&
   "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$OLD_ID")" == "$BASELINE" ]] || {
  echo "Expected qualified v1.1.0-beta.4 image and Compose layout; no changes made." >&2; exit 2;
}
cd "$ROOT"
compose() { docker compose --env-file "$ROOT/.env" --project-directory "$ROOT" -p "$PROJECT" -f "$CF" "$@"; }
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
    echo "=== RESTORE VERIFIED V1.1.0-BETA.4 ==="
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
[[ "$(blob "$WORK/old/bridge.py")" == 70539b38d89d7bf70f9f539b6d7db07290ab502a &&
   "$(blob "$WORK/old/compose.yml")" == c492c7f259b2cd0c3ce7db7ce48718632a180222 &&
   "$(blob bridge.py)" == "$(blob "$WORK/old/bridge.py")" &&
   "$(blob "$CF")" == "$(blob "$WORK/old/compose.yml")" &&
   "$(compose config --images)" == "$OLD_IMAGE" ]]
while read -r expected f; do
  fetch "$REF" "$f" "$WORK/target/$f"
  [[ "$(blob "$WORK/target/$f")" == "$expected" ]] || {
    echo "Candidate checksum mismatch: $f" >&2; exit 2;
  }
done <<'HASHES'
ee55fd0e9c525eab23f4ada2f5aba136c03414aa bridge.py
7038a554e5b943c47a0cd342bddd7fddfc201b63 compose.yml
e28a0256a5115cf8a10de21bbbe0e83046ebce7e Dockerfile
1628d89b4e5e22639eef39c8ed1e42f639996a89 episode_ratings.py
d313cb3d116f418f92e5c345f752297cd0fd019a imdb_index_builder.py
4842b27b1a704f154eb8abc3124d4a2cb28047a3 refresh_scheduler.py
d6ace29cd88fc9aa3395ab6b2956bbc5568102e5 imdb_native.cpp
37c3ff86d6614b2bb9bbdab34a81e491fdc32c52 dashboard.py
5bc489dfa08d9d6483c33d2d1090859cec982921 source_config.py
e735881c00c68dbc09cf274d0b8efc4670402d23 web/index.html
977db3492a8dba90b4ad03f2a9437bce4e7d11d1 web/style.css
46935439611a6bd2691f0d6497a124f58b23681e web/app.js
ca21ec9a747c27843c3550932e15b6eb1b1b9e1e web/icon.svg
7e8b71a58ae3d850f7b509bbf24f454370b14331 identity_shadow.py
aab6e5250b1e95afcb539e59c92fe4835966d148 identity_worker.py
fe909e224b9ba8ba63ed5b2d5d6c4a20df7482aa identity_snapshot.py
c44c07a5df0851ecd7b2701331c52456f27536d9 identity_runtime.py
90f0fe8080fb9928574efd23aad4c598d65a75dd scripts/audit_config_runtime.py
d07488cb916c7508a8538a4743338094b0b570b7 provider_ratings.py
c09cc127883f4e3fd5de4b213d0a88cc585229a5 scripts/audit_universal_ratings.py
cc920d7c0a428a44c5e733ebd1b54e5bcbc9ccac scripts/audit_final_cache.py
5f115913dcff52d9e8a945f2d740836fd2e5be89 .dockerignore
9fe53a696cbd4471066cb503b55d115aca483be5 runtime_config.py
HASHES
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).rglob("*.py")]' "$WORK/target"
# Import only the already-running beta's application environment for migration.
# Values stay in process memory and Compose env, never printed or committed.
set +x
BOOTSTRAP="$(python3 -B - "$C" "$WORK/target" <<'PY'
import json, subprocess, sys
sys.path.insert(0,sys.argv[2])
import runtime_config as rc
p=subprocess.run(["docker","inspect",sys.argv[1]],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
env=dict(x.split("=",1) for x in json.loads(p.stdout)[0]["Config"]["Env"] if "=" in x)
values=rc.bootstrap(env)
if not values["PROVIDER_RATINGS_ENABLED"]: raise SystemExit("Active beta provider ratings disabled")
for k,v in sorted(values.items()):
    print(k+"="+("1" if v is True else "0" if v is False else str(v)))
PY
)"
while IFS= read -r pair; do
  [[ "$pair" =~ ^[A-Z_]+= ]] || exit 2
  export "$pair"
done <<< "$BOOTSTRAP"
unset BOOTSTRAP pair
# Preexisting config after a prior attempt is reusable only if it exactly matches
# the running beta; never overwrite a user's existing managed settings.
PYTHONPATH="$WORK/target" python3 -B - "$ROOT/ratings-data" <<'PY'
import json,os,sys
from pathlib import Path
import runtime_config as rc
import source_config as sc
root=Path(sys.argv[1])
path=root/"runtime-config.json"
if path.exists():
    s=json.loads(sc.read_private(path))
    if s.get("draft") is not None or s.get("approved") is not None or rc.validate_record(s["active"])["values"]!=rc.bootstrap(os.environ):
        raise SystemExit("Existing managed configuration differs; retain it and stop before deployment.")
elif (root/"runtime.env").exists():
    raise SystemExit("Orphan managed ENV exists; no changes made.")
print("BOOTSTRAP FROM ACTIVE BETA PASS (keys hidden)")
PY
# Validate effective Compose flags/keys without emitting values.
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
  health 1.1.0-beta.4 || return 1
  [[ "$(docker inspect -f '{{.Image}}' "$C")" == "$OLD_ID" ]] || return 1
  set_ref "$BASELINE" || return 1
  verify_private || return 1
}
echo "=== BASELINE V1.1.0-BETA.4 ==="
timeout 360 python3 -B "$WORK/target/scripts/audit_config_runtime.py" baseline "$WORK/baseline.json"
verify_private
echo "=== BUILD PINNED CONFIG BETA.5 ==="
docker build --label "org.opencontainers.image.revision=$REF" -t "$TARGET" "$WORK/target"
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET")" == "$REF" ]]
SWAPPED=1
install -m 0644 "$WORK/target/bridge.py" bridge.py.stable-new
install -m 0644 "$WORK/target/compose.yml" "$CF.stable-new"
mv -f bridge.py.stable-new bridge.py
mv -f "$CF.stable-new" "$CF"
compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE"
health 1.1.0-beta.5
[[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")" == "$REF" ]]
set_ref "$REF"
docker exec "$C" python3 -B -c 'import json,os,stat; from pathlib import Path; import runtime_config as rc; p=Path("/data/runtime-config.json"); e=Path("/data/runtime.env"); s=json.loads(p.read_bytes()); assert s["active"]["values"]==rc.bootstrap(os.environ); assert e.read_bytes()==rc.render_env(s["active"]["values"]); assert all(stat.S_IMODE(x.stat().st_mode)==0o600 for x in (p,e)); print("PERSISTENT CONFIG AND GENERATED ENV PASS")'
curl -fsS --max-time 5 http://127.0.0.1:18124/ui/api/config | python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert s["env_synced"] and not s["pending_restart"] and not s["activation_error"] and s["active"]["PROVIDER_RATINGS_ENABLED"] and s["active"]["TRAKT_CLIENT_ID_CONFIGURED"]; print("PRIVATE CONFIG API PASS; keys masked")'
[[ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18123/ui/api/status)" == 404 ]]
timeout 360 python3 -B "$WORK/target/scripts/audit_config_runtime.py" candidate "$WORK/baseline.json"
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
echo "CONFIG BETA.5 ACCEPTED BY LIVE AUDIT; candidate remains active: $REF"
echo "Private runtime-config.json and runtime.env synchronized; host .env preserved."
echo "Private .env, overrides and IMDb database unchanged."
