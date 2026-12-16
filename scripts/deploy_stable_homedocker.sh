#!/usr/bin/env bash
# Reinstall the exact owner-approved v0.5.0 image; also the stable rollback path.
set -Eeuo pipefail
[[ $# == 1 && "$EUID" == 0 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Usage: sudo bash deploy_stable_homedocker.sh <v0.5.0 release commit SHA>" >&2; exit 2;
}
REF="$1"
REPO=https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge
C=homedocker-metadata-bridge
TARGET=homedocker-metadata-bridge:0.5.0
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
   "$OLD_REF" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Unverified existing image/Compose layout; no changes made." >&2; exit 2;
}
cd "$ROOT"
compose() { docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$CF" "$@"; }
blob() {
  python3 -B -c 'import hashlib,sys; b=open(sys.argv[1],"rb").read(); print(hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest())' "$1"
}
fetch() {
  curl -fsSL --retry 2 --max-time 120 "$REPO/$1/$2" -o "$3"
  chmod 0644 "$3"
}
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
trap 'rm -rf "$WORK"' EXIT
mkdir "$WORK/target" "$WORK/old"
# The previous sources come from their pinned GitHub revision, not local backups.
fetch "$OLD_REF" bridge.py "$WORK/old/bridge.py"
fetch "$OLD_REF" compose.yml "$WORK/old/compose.yml"
[[ "$(blob bridge.py)" == "$(blob "$WORK/old/bridge.py")" &&
   "$(blob "$CF")" == "$(blob "$WORK/old/compose.yml")" &&
   "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$OLD_ID")" == "$OLD_REF" ]] || {
  echo "Local source/image provenance mismatch; no changes made." >&2; exit 2;
}
OLD_VERSION="$(python3 -B -c 'import ast,sys; m=ast.parse(open(sys.argv[1]).read()); print(next(ast.literal_eval(n.value) for n in m.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="VERSION" for t in n.targets)))' "$WORK/old/bridge.py")"
[[ "$(compose config --images)" == "$OLD_IMAGE" ]] || {
  echo "Unexpected current Compose image; no changes made." >&2; exit 2;
}
for f in bridge.py compose.yml Dockerfile episode_ratings.py imdb_index_builder.py refresh_scheduler.py imdb_native.cpp; do
  fetch "$REF" "$f" "$WORK/target/$f"
done
# Allow only the frozen stable runtime + packaging, never a moving branch.
while read -r expected f; do
  [[ "$(blob "$WORK/target/$f")" == "$expected" ]] || {
    echo "Stable source hash mismatch: $f" >&2; exit 2;
  }
done <<'HASHES'
93031edd873ad23d4252dc9a11f874e24ac5e2ce bridge.py
a85b950107896e6d2fb1f24121c5804aa2f1ecc8 compose.yml
c337f0fb0a39c9939ddd11efb3bc1a7132b3ba68 Dockerfile
7354f22e14ebdad104ebbf40682bae462eaa8da7 episode_ratings.py
d313cb3d116f418f92e5c345f752297cd0fd019a imdb_index_builder.py
4842b27b1a704f154eb8abc3124d4a2cb28047a3 refresh_scheduler.py
d6ace29cd88fc9aa3395ab6b2956bbc5568102e5 imdb_native.cpp
HASHES
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).glob("*.py")]' "$WORK/target"
docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config -q
DB="$ROOT/ratings-data/imdb-ratings.sqlite"
[[ -s "$DB" && -f "$ROOT/ratings-data/.scheduler.lock" ]] || {
  echo "Existing IMDb database/lock missing; use installation/recovery instructions." >&2; exit 2;
}
# Hold the same advisory lock as the in-image scheduler across recreation.
exec 9<>"$ROOT/ratings-data/.scheduler.lock"
flock -n 9 || { echo "Refresh running; retry deployment after it completes." >&2; exit 2; }
PYTHONPATH="$WORK/target" python3 -B -c 'import sys,json; sys.path.insert(0,sys.argv[1]); import episode_ratings as e; s=e.status(sys.argv[2]); print(json.dumps(s)); assert s["status"]=="ready"' "$WORK/target" "$DB"
DB_BEFORE="$(stat -c '%d:%i:%s:%Y' "$DB")"
ENV_BEFORE="$(sha256sum .env)"
OVERRIDES_BEFORE="$(sha256sum overrides.json)"
# Stable install must preserve existing feature flags, never force-edit .env.
docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config --format json |
  python3 -B -c 'import json,sys; e=json.load(sys.stdin)["services"]["metadata-bridge"]["environment"]; assert str(e["EPISODE_RATINGS_ENABLED"]).lower() in ("1","true","yes","on"), "Existing ratings must be enabled"; assert str(e["IMDB_REFRESH_ENABLED"]).lower() in ("1","true","yes","on"), "Existing refresh must be enabled"'
echo "=== Build/reuse pinned stable image; no database rebuild ==="
if [[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET" 2>/dev/null || true)" != "$REF" ]]; then
  docker build --label "org.opencontainers.image.revision=$REF" -t "$TARGET" "$WORK/target"
fi
SWAPPED=0
restore_previous() {
  echo "Stable activation failed; restoring the previously running verified image." >&2
  docker tag "$OLD_ID" "$OLD_IMAGE" || return 1
  install -m 0644 "$WORK/old/bridge.py" bridge.py.restore || return 1
  install -m 0644 "$WORK/old/compose.yml" "$CF.restore" || return 1
  mv -f bridge.py.restore bridge.py || return 1
  mv -f "$CF.restore" "$CF" || return 1
  compose config -q || return 1
  compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE" || return 1
  health "$OLD_VERSION" || return 1
  echo "Previous verified runtime restored: $OLD_REF. Database and private config retained."
}
on_error() {
  local rc=$?
  trap - ERR
  if [[ "$SWAPPED" == 1 ]]; then
    restore_previous || echo "RESTORE FAILED: inspect the existing container; do not delete data." >&2
  fi
  exit "$rc"
}
trap on_error ERR
SWAPPED=1
install -m 0644 "$WORK/target/bridge.py" bridge.py.stable-new
install -m 0644 "$WORK/target/compose.yml" "$CF.stable-new"
mv -f bridge.py.stable-new bridge.py
mv -f "$CF.stable-new" "$CF"
compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE"
health 0.5.0
[[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")" == "$REF" ]]
docker exec "$C" sh -c 'test -w /data && test -r /data/imdb-ratings.sqlite && test -x /app/imdb-native'
curl -fsS http://127.0.0.1:18123/ratings/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s["status"]=="ready"'
curl -fsS http://127.0.0.1:18123/ratings/refresh/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s.get("phase")!="state_unavailable"'
[[ "$(stat -c '%d:%i:%s:%Y' "$DB")" == "$DB_BEFORE" ]]
[[ "$(sha256sum .env)" == "$ENV_BEFORE" && "$(sha256sum overrides.json)" == "$OVERRIDES_BEFORE" ]]
printf '%s\n' "$REF" > "$ROOT/ratings-data/deployed-ref"
SWAPPED=0
trap - ERR
echo "Stable v0.5.0 activated: $REF"
echo "Database inode/size/mtime and private configuration unchanged."
flock -u 9
