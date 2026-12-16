#!/usr/bin/env bash
# One-service, reversible OFF/ON qualification; always return to v1.0.3.
set -Eeuo pipefail
umask 077
[[ $# == 1 && "$EUID" == 0 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Usage: sudo bash qualify_beta2_homedocker.sh <CI-qualified commit SHA>" >&2; exit 2;
}
REF="$1"
BASELINE=d5725082abea7379e5f3a51553f21e7f951af478
C=homedocker-metadata-bridge
TARGET=homedocker-metadata-bridge:1.1.0-beta.2a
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
ef1e1ef74b37deb27fe710671441a0328de3bc71 bridge.py
bb3915be72f3fbd2ee92b700d782842d8cff7bfc compose.yml
3f067dd9649db52228d24aa6dd85dad8bcc913f6 Dockerfile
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
c20f10a2ee671d42d4f9bfb3cbabe3edef4f2874 scripts/audit_beta2_runtime.py
c09cc127883f4e3fd5de4b213d0a88cc585229a5 scripts/audit_universal_ratings.py
73917eb1c4af5a984e087326986a4db2a45257ed scripts/audit_beta2_anime.py
0d87c9bd21f9811f1faedec53006ee90df091c04 .dockerignore
HASHES
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).rglob("*.py")]' "$WORK/target"
for flag in 0 1; do
  IDENTITY_SHADOW_ENABLED="$flag" docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config -q
done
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
timeout 300 python3 -B "$WORK/target/scripts/audit_beta2_runtime.py" baseline "$WORK/baseline.json"
verify_private
echo "=== BUILD PINNED BETA IMAGE ==="
docker build --label "org.opencontainers.image.revision=$REF" -t "$TARGET" "$WORK/target"
[[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET")" == "$REF" ]]
SWAPPED=1
install -m 0644 "$WORK/target/bridge.py" bridge.py.beta-new
install -m 0644 "$WORK/target/compose.yml" "$CF.beta-new"
mv -f bridge.py.beta-new bridge.py
mv -f "$CF.beta-new" "$CF"
for mode in off on; do
  flag=0
  [[ "$mode" == off ]] || flag=1
  echo "=== BETA 2A SHADOW $mode ==="
  IDENTITY_SHADOW_ENABLED="$flag" compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE"
  health 1.1.0-beta.2a
  [[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")" == "$REF" ]]
  set_ref "$REF"
  [[ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18123/ui/api/status)" == 404 ]]
  timeout 300 python3 -B "$WORK/target/scripts/audit_beta2_runtime.py" "$mode" "$WORK/$mode.json" --baseline "$WORK/baseline.json"
  timeout 300 docker exec -i "$C" python3 -B - < "$WORK/target/scripts/audit_universal_ratings.py" | tee "$WORK/$mode-generic.log"
  python3 -B - "$WORK/$mode-generic.log" <<'PY'
import json,sys
lines=[x for x in open(sys.argv[1]) if x.startswith("SUMMARY ")]
assert len(lines)==1
s=json.loads(lines[0][8:])
assert s["checked"]==336 and s["series_checked"]==24 and not any(s.get(k,0) for k in ("missing","mismatch","upstream_unavailable")), s
PY
  timeout 300 docker exec -i "$C" python3 -B - 1.1.0-beta.2a < "$WORK/target/scripts/audit_beta2_anime.py"
  verify_private
  docker stats --no-stream "$C"
  [[ "$(docker inspect -f '{{.State.OOMKilled}}:{{.RestartCount}}' "$C")" == false:0 ]]
done
echo "=== SHADOW OFF/ON FUNCTIONAL CHECKS PASS ==="
PERF_RC=0
python3 -B - "$WORK/off.json" "$WORK/on.json" <<'PY' || PERF_RC=$?
import json,sys
results=[json.load(open(p)) for p in sys.argv[1:]]
for r in results:
    print("PERFORMANCE",r["mode"],"repeated median",r["warm_median_ms"],
          "core median",r["core_warm_median_ms"],"confirmed cache hit median",r["confirmed_hit_median_ms"])
latency_ok=all(r["warm_median_ms"]<10 for r in results)
large_ok=all(r["series"]["tt0388629"]["repeat_hits"]==7 and
             r["series"]["tt0388629"]["repeat_misses"]==0 for r in results)
print("LARGE SERIES CACHE", "PASS" if large_ok else "REVIEW (global counters may include other clients)")
if not latency_ok or not large_ok:
    print("PERFORMANCE REVIEW REQUIRED; target unchanged (<10ms); large-series cache confirmation required")
    raise SystemExit(3)
PY
if [[ "$PERF_RC" == 0 ]]; then
  echo "=== SHADOW OFF/ON QUALIFICATION PASS ==="
fi
# Restore even on success; never leave an unapproved shadow worker enabled.
restore
SWAPPED=0
curl -fsS --max-time 5 http://127.0.0.1:18123/health
echo
echo "=== TRIAL COMPLETE; V1.0.3 RESTORED ==="
exit "$PERF_RC"
