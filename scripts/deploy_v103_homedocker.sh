#!/usr/bin/env bash
# Activate the pinned v1.0.3 hotfix candidate; v1.0.2 stays the stable rollback.
set -Eeuo pipefail
[[ $# -ge 1 && $# -le 2 && "$EUID" == 0 && "$1" =~ ^[0-9a-f]{40}$ ]] || {
  echo "Usage: sudo bash deploy_v103_homedocker.sh <v1.0.3 release commit SHA> [existing public manifest URL]" >&2; exit 2;
}
REF="$1"
MANIFEST="${2:-}"
REPO=https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge
C=homedocker-metadata-bridge
TARGET=homedocker-metadata-bridge:1.0.3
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
mkdir -p "$WORK/target/web" "$WORK/old"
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
for f in bridge.py compose.yml Dockerfile episode_ratings.py imdb_index_builder.py refresh_scheduler.py imdb_native.cpp dashboard.py source_config.py web/index.html web/style.css web/app.js web/icon.svg; do
  fetch "$REF" "$f" "$WORK/target/$f"
done
# Allow only the frozen candidate runtime + packaging, never a moving branch.
while read -r expected f; do
  [[ "$(blob "$WORK/target/$f")" == "$expected" ]] || {
    echo "Candidate source hash mismatch: $f" >&2; exit 2;
  }
done <<'HASHES'
fb5756578e690a542e6c25511734cb9dcacd0b6b bridge.py
b29d046a1cdd8979561d28f97c057bf8e3e6ef29 compose.yml
2b70fe57b34a885434c71787a4f316fc0b1d4fa8 Dockerfile
1628d89b4e5e22639eef39c8ed1e42f639996a89 episode_ratings.py
d313cb3d116f418f92e5c345f752297cd0fd019a imdb_index_builder.py
4842b27b1a704f154eb8abc3124d4a2cb28047a3 refresh_scheduler.py
d6ace29cd88fc9aa3395ab6b2956bbc5568102e5 imdb_native.cpp
2d8e13416fe3476fb3bbdabd57955444dd25f73e dashboard.py
5bc489dfa08d9d6483c33d2d1090859cec982921 source_config.py
e735881c00c68dbc09cf274d0b8efc4670402d23 web/index.html
977db3492a8dba90b4ad03f2a9437bce4e7d11d1 web/style.css
be1dacb934ee165d1192beb8542e493e3a75a640 web/app.js
ca21ec9a747c27843c3550932e15b6eb1b1b9e1e web/icon.svg
HASHES
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).glob("*.py")]' "$WORK/target"
if [[ -n "$MANIFEST" ]]; then
  MANIFEST="$(PYTHONPATH="$WORK/target" python3 -B -c 'import source_config as s,sys; print(s.addon_base(sys.argv[1])+"/manifest.json")' "$MANIFEST")"
  # Confirm the existing route serves this addon before provisioning its copy link.
  curl -fsS --max-time 45 "$MANIFEST" |
    python3 -B -c 'import json,sys; assert json.load(sys.stdin)["id"]=="com.homedocker.metadata-bridge"'
fi
docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config -q
DB="$ROOT/ratings-data/imdb-ratings.sqlite"
[[ -s "$DB" && -f "$ROOT/ratings-data/.scheduler.lock" ]] || {
  echo "Existing IMDb database/lock missing; use installation/recovery instructions." >&2; exit 2;
}
# Hold the same advisory lock as the in-image scheduler across recreation.
exec 9<>"$ROOT/ratings-data/.scheduler.lock"
flock -n 9 || { echo "Refresh running; retry deployment after it completes." >&2; exit 2; }
[[ ! -e "$ROOT/ratings-data/sources.apply.json" ]] || { echo "Source activation pending; finish or discard it before deployment." >&2; exit 2; }
PYTHONPATH="$WORK/target" python3 -B -c 'import sys,json; sys.path.insert(0,sys.argv[1]); import episode_ratings as e; s=e.status(sys.argv[2]); print(json.dumps(s)); assert s["status"]=="ready"' "$WORK/target" "$DB"
DB_BEFORE="$(stat -c '%d:%i:%s:%Y' "$DB")"
ENV_BEFORE="$(sha256sum .env)"
OVERRIDES_BEFORE="$(sha256sum overrides.json)"
# Stable install must preserve existing feature flags, never force-edit .env.
docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$WORK/target/compose.yml" config --format json |
  python3 -B -c 'import json,sys; e=json.load(sys.stdin)["services"]["metadata-bridge"]["environment"]; assert str(e["EPISODE_RATINGS_ENABLED"]).lower() in ("1","true","yes","on"), "Existing ratings must be enabled"; assert str(e["IMDB_REFRESH_ENABLED"]).lower() in ("1","true","yes","on"), "Existing refresh must be enabled"'
echo "=== Build/reuse pinned v1.0.3 candidate image; no database rebuild ==="
if [[ "$(docker image inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$TARGET" 2>/dev/null || true)" != "$REF" ]]; then
  docker build --label "org.opencontainers.image.revision=$REF" -t "$TARGET" "$WORK/target"
fi
SWAPPED=0
restore_previous() {
  echo "v1.0.3 activation failed; restoring the previously running verified image." >&2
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
health 1.0.3
[[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$C")" == "$REF" ]]
docker exec "$C" sh -c 'test -w /data && test -r /data/imdb-ratings.sqlite && test -x /app/imdb-native'
# The private console is deliberately absent on the public addon port.
curl -fsS --max-time 6 http://127.0.0.1:18124/ui/ >/dev/null
curl -fsS --max-time 6 http://127.0.0.1:18124/ui/api/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert s["version"]=="1.0.3" and s["health"]=="ok" and s["ratings"]["status"]=="ready"; print("Private console OK")'
curl -fsS --max-time 6 http://127.0.0.1:18124/ui/api/sources |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert s["active_primary"]["id"]=="sh" and s["active_primary"]["enabled"] and not s["applying"] and not s["activation_error"]; print("Source management OK")'
[[ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18123/ui/api/status)" == 404 ]]
[[ "$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:18123/ui/api/sources)" == 404 ]]
curl -fsS http://127.0.0.1:18123/ratings/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s["status"]=="ready" and s["min_votes"]==20'
curl -fsS http://127.0.0.1:18123/ratings/refresh/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s.get("phase")!="state_unavailable"'
# Confirm the exact reported regression on this HomeDocker installation.
curl -fsS --max-time 30 http://127.0.0.1:18123/meta/series/tt39328047.json |
  python3 -B -c 'import json,sys; v=json.load(sys.stdin)["meta"]["videos"]; rows=[x for x in v if x.get("season")==1]; assert len(rows)==12 and {x.get("episode") for x in rows}==set(range(1,13)); assert all(isinstance(x.get("rating"),(int,float)) and 0<x["rating"]<=10 for x in rows); print("Doctor X: 12/12 ratings")'
# Verify the reported localized anime on the actual HomeDocker route.
curl -fsS --max-time 30 http://127.0.0.1:18123/meta/series/tt43691353.json |
  python3 -B -c 'import json,sys; v=json.load(sys.stdin)["meta"]["videos"]; rows=[x for x in v if x.get("season")==1 and x.get("episode") in range(1,12)]; assert len(rows)==11 and {x["episode"] for x in rows}==set(range(1,12)); assert all(isinstance(x.get("rating"),(int,float)) and 0<x["rating"]<=10 and x.get("ratingSource")=="imdb" for x in rows); print("Overgeared: 11/11 known aired slots rated")'
[[ "$(stat -c '%d:%i:%s:%Y' "$DB")" == "$DB_BEFORE" ]]
[[ "$(sha256sum .env)" == "$ENV_BEFORE" && "$(sha256sum overrides.json)" == "$OVERRIDES_BEFORE" ]]
if [[ -n "$MANIFEST" ]]; then
  docker exec "$C" python3 -B -c 'import os,sys; from pathlib import Path; import source_config as s; store=s.Store(Path(os.environ["EPISODE_RATINGS_PATH"]).parent,os.environ["SH_MANIFEST_URL"],os.environ["SH2_MANIFEST_URL"]); print("Manifest configured:",store.seed_manifest(sys.argv[1])+"/manifest.json")' "$MANIFEST"
fi
printf '%s\n' "$REF" > "$ROOT/ratings-data/deployed-ref"
SWAPPED=0
trap - ERR
echo "v1.0.3 anime/localized ratings candidate activated: $REF"
echo "Database inode/size/mtime and private configuration unchanged."
flock -u 9
