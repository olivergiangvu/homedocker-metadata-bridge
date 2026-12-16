#!/usr/bin/env bash
# Pinned beta, existing Compose service only.
set -Eeuo pipefail
[[ $# == 1 && "$EUID" == 0 ]] || { echo "Usage: sudo bash script <commit SHA|--rollback>"; exit 2; }
REF="$1"
[[ "$REF" =~ ^[0-9a-f]{40}$ || "$REF" == --rollback ]] || exit 2
CONTAINER=homedocker-metadata-bridge
REPO=https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge
STABLE=v0.4.6
OWNER="$(printenv SUDO_USER || true)"
ROOT="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' "$CONTAINER")"
CF="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$CONTAINER")"
PROJECT="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project"}}' "$CONTAINER")"
SERVICE="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.service"}}' "$CONTAINER")"
[[ "$ROOT" =~ ^/[A-Za-z0-9_./-]+$ && "$CF" == "$ROOT/"* && "$CF" != *,* &&
   -f "$CF" && -f "$ROOT/bridge.py" && -f "$ROOT/.env" &&
   -n "$PROJECT" && "$SERVICE" == metadata-bridge ]] || {
  echo "Unexpected Compose layout; no files changed." >&2; exit 2;
}
cd "$ROOT"
compose() { docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$CF" "$@"; }
blob() {
  python3 -B -c 'import hashlib,sys; b=open(sys.argv[1],"rb").read(); print(hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest())' "$1"
}
fetch() {
  local ref="$1" path="$2" dest="$3"
  curl -fsSL --retry 2 --max-time 120 "$REPO/$ref/$path" -o "$dest.part" || return 1
  chmod 0644 "$dest.part" || return 1
  mv -f "$dest.part" "$dest"
}
health() {
  local version="$1"
  for _ in $(seq 1 45); do
    if curl -fsS --max-time 2 http://127.0.0.1:18123/health 2>/dev/null |
       python3 -B -c 'import json,sys; j=json.load(sys.stdin); assert j["status"]=="ok" and j["version"]==sys.argv[1]' "$version" 2>/dev/null; then
      curl -fsS http://127.0.0.1:18123/health; echo; return 0
    fi
    sleep 2
  done
  return 1
}
rollback() {
  echo "Restoring stable source and Compose: $STABLE"
  fetch "$STABLE" bridge.py bridge.py.restore || return 1
  fetch "$STABLE" compose.yml "$CF.restore" || return 1
  [[ "$(blob bridge.py.restore)" == fe7c3046017b2b7aeea4767073dba300b0a101a9 &&
     "$(blob "$CF.restore")" == 2bfdd971dd20d62f2504a399bc14942fe4bbc16f ]] || return 1
  mv -f bridge.py.restore bridge.py || return 1
  mv -f "$CF.restore" "$CF" || return 1
  if command -v systemctl >/dev/null; then
    systemctl disable --now homedocker-imdb-index.timer >/dev/null 2>&1 || true
    systemctl stop homedocker-imdb-index.service >/dev/null 2>&1 || true
  fi
  compose config -q || return 1
  compose up -d --no-deps --force-recreate "$SERVICE" || return 1
  health 0.4.6 || return 1
  echo "Stable restored. Private .env, overrides and IMDb data retained."
}
if [[ "$REF" == --rollback ]]; then
  rollback
  exit
fi
[[ -n "$OWNER" && "$OWNER" != root ]] || { echo "Invoke sudo from the regular SSH account." >&2; exit 2; }
OLD_BRIDGE="$(blob bridge.py)"
OLD_COMPOSE="$(blob "$CF")"
fetch "$REF" bridge.py bridge.py.beta-new
fetch "$REF" compose.yml "$CF.beta-new"
NEW_BRIDGE="$(blob bridge.py.beta-new)"
NEW_COMPOSE="$(blob "$CF.beta-new")"
[[ "$OLD_COMPOSE" == 2bfdd971dd20d62f2504a399bc14942fe4bbc16f || "$OLD_COMPOSE" == a6dc6c5fa9a7098da72ca8a721f83d667aeba7da || "$OLD_COMPOSE" == 1e8a8f51f2085addec83406d9f1a1ce27a34f25e || "$OLD_COMPOSE" == 1fe4b505ba6e0987e24a3a523ce904e733d8a2b8 || "$OLD_COMPOSE" == 44ad1718fceb8320aba7eeb98128cd87ac5984e9 || "$OLD_COMPOSE" == aba56e1e160ebeef45242c94f0292f24f8281fbc || "$OLD_COMPOSE" == 998848e4c11dee343817808b4bd9d72deced2ccc || "$OLD_COMPOSE" == "$NEW_COMPOSE" ]] &&
[[ "$OLD_BRIDGE" == fe7c3046017b2b7aeea4767073dba300b0a101a9 ||
   "$OLD_BRIDGE" == 7382d9f7ea75f8baa2f688f7dccc9c147ec9fc5e ||
   "$OLD_BRIDGE" == 1b9d0fb42991bc93e1558874b258e884cd766f5f ||
   "$OLD_BRIDGE" == 84998baa7793bdecb9858864025128de51cbd9d9 ||
   "$OLD_BRIDGE" == 172c31d19223c31c63ea2312610c06061cb9f722 ||
   "$OLD_BRIDGE" == 972728a1553fa1b6e691e0974fb0f10c2a539c7e ||
   "$OLD_BRIDGE" == db079147f292d71cd721c40baf1f1a7a079dce7b ||
   "$OLD_BRIDGE" == a13193073565f4c2adfb435738d166fa66e96136 ||
   "$OLD_BRIDGE" == 2c82521862ea59320cff59ba58b535dea4843a74 ||
   "$OLD_BRIDGE" == "$NEW_BRIDGE" ]] || {
  printf 'Unknown local source; stopped before replacing it. bridge=%s compose=%s\n' "$OLD_BRIDGE" "$OLD_COMPOSE" >&2; exit 2;
}
echo "=== Build immutable application image from pinned GitHub commit ==="
BUILD_DIR="$(mktemp -d)"
trap 'rm -rf "$BUILD_DIR"' EXIT
for file in Dockerfile episode_ratings.py imdb_index_builder.py refresh_scheduler.py imdb_native.cpp; do
  fetch "$REF" "$file" "$BUILD_DIR/$file"
done
cp bridge.py.beta-new "$BUILD_DIR/bridge.py"
python3 -B -c 'import pathlib,sys; [compile(p.read_bytes(),str(p),"exec") for p in pathlib.Path(sys.argv[1]).glob("*.py")]' "$BUILD_DIR"
EPISODE_RATINGS_ENABLED=1 docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$CF.beta-new" config -q
IMAGE=homedocker-metadata-bridge:0.5.0-rc.5
docker build --label "org.opencontainers.image.revision=$REF" -t "$IMAGE" "$BUILD_DIR"
echo "=== Preserve existing compact database; no rebuild during deploy ==="
[[ -s "$ROOT/ratings-data/imdb-ratings.sqlite" ]] || { echo "Existing snapshot missing; use fresh install procedure instead."; exit 2; }
PYTHONPATH="$BUILD_DIR" python3 -B -c 'import sys,json; sys.path.insert(0,sys.argv[1]); import episode_ratings as e; s=e.status(sys.argv[2]); print(json.dumps(s)); assert s["status"]=="ready"' "$BUILD_DIR" "$ROOT/ratings-data/imdb-ratings.sqlite"
# Migrate only if an earlier optional host timer was installed. No host runtime dependency.
if command -v systemctl >/dev/null && systemctl cat homedocker-imdb-index.timer >/dev/null 2>&1; then
  systemctl disable --now homedocker-imdb-index.timer
fi
if command -v systemctl >/dev/null && systemctl cat homedocker-imdb-index.service >/dev/null 2>&1; then
  systemctl stop homedocker-imdb-index.service
fi
# Only the dedicated data directory must be writable by the non-root container.
install -d -o 65534 -g 65534 -m 0755 "$ROOT/ratings-data"
for file in .refresh.lock .scheduler.lock refresh-state.json; do
  if [[ -f "$ROOT/ratings-data/$file" && ! -L "$ROOT/ratings-data/$file" ]]; then
    chown 65534:65534 "$ROOT/ratings-data/$file"
  fi
done
SWAPPED=0
on_error() {
  local rc=$?
  trap - ERR
  if [[ "$SWAPPED" == 1 ]]; then
    echo "Beta health/deployment failed; attempting stable rollback." >&2
    rollback || echo "ROLLBACK FAILED: inspect the Bridge container immediately." >&2
  fi
  exit "$rc"
}
trap on_error ERR
SWAPPED=1
mv -f bridge.py.beta-new bridge.py
mv -f "$CF.beta-new" "$CF"
# Update the two owner-approved feature flags, preserving all other private config.
python3 -B - <<'PY'
import os, re, tempfile
from pathlib import Path
p = Path(".env")
s = p.read_text()
st = p.stat()
new = s
for key in ("EPISODE_RATINGS_ENABLED", "IMDB_REFRESH_ENABLED"):
    pattern = r"(?m)^[ \t]*(?:export[ \t]+)?" + key + r"[ \t]*=.*$"
    new = re.sub(pattern, key + "=1", new) if re.search(pattern, new) else new.rstrip("\n") + "\n" + key + "=1\n"
if new != s:
    fd, name = tempfile.mkstemp(prefix=".env-rating-", dir=".")
    try:
        with os.fdopen(fd, "w") as f:
            os.fchown(f.fileno(), st.st_uid, st.st_gid)
            os.fchmod(f.fileno(), st.st_mode & 0o777)
            f.write(new)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, p)
    finally:
        Path(name).unlink(missing_ok=True)
PY
compose config -q
compose up -d --no-deps --force-recreate --no-build --pull never "$SERVICE"
health 0.5.0-rc.5
curl -fsS http://127.0.0.1:18123/ratings/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s["status"]=="ready"'
[[ "$(docker inspect -f '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$CONTAINER")" == "$REF" ]] || { echo "Image revision mismatch"; false; }
docker exec "$CONTAINER" sh -c 'test -w /data && test -r /data/imdb-ratings.sqlite && test -x /app/imdb-native'
curl -fsS http://127.0.0.1:18123/ratings/refresh/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s.get("phase") != "state_unavailable"'
curl -fsS http://127.0.0.1:18123/cache/status | python3 -B -c 'import json,sys; print(json.dumps(json.load(sys.stdin)))'
printf '%s\n' "$REF" > "$ROOT/ratings-data/deployed-ref"
SWAPPED=0
trap - ERR
printf 'Deployed image revision=%s\nbridge blob=%s\ncompose blob=%s\n' "$REF" "$(blob bridge.py)" "$(blob "$CF")"
echo "Release candidate health passed; live rating, catalog, latency and client acceptance still required."
