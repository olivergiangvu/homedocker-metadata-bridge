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
  systemctl disable --now homedocker-imdb-index.timer >/dev/null 2>&1 || true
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
[[ "$OLD_COMPOSE" == 2bfdd971dd20d62f2504a399bc14942fe4bbc16f || "$OLD_COMPOSE" == a6dc6c5fa9a7098da72ca8a721f83d667aeba7da || "$OLD_COMPOSE" == 1e8a8f51f2085addec83406d9f1a1ce27a34f25e || "$OLD_COMPOSE" == 1fe4b505ba6e0987e24a3a523ce904e733d8a2b8 || "$OLD_COMPOSE" == "$NEW_COMPOSE" ]] &&
[[ "$OLD_BRIDGE" == fe7c3046017b2b7aeea4767073dba300b0a101a9 ||
   "$OLD_BRIDGE" == 7382d9f7ea75f8baa2f688f7dccc9c147ec9fc5e ||
   "$OLD_BRIDGE" == 1b9d0fb42991bc93e1558874b258e884cd766f5f ||
   "$OLD_BRIDGE" == 84998baa7793bdecb9858864025128de51cbd9d9 ||
   "$OLD_BRIDGE" == 172c31d19223c31c63ea2312610c06061cb9f722 ||
   "$OLD_BRIDGE" == 972728a1553fa1b6e691e0974fb0f10c2a539c7e ||
   "$OLD_BRIDGE" == "$NEW_BRIDGE" ]] || {
  printf 'Unknown local source; stopped before replacing it. bridge=%s compose=%s\n' "$OLD_BRIDGE" "$OLD_COMPOSE" >&2; exit 2;
}
fetch "$REF" episode_ratings.py episode_ratings.py
fetch "$REF" imdb_index_builder.py imdb_index_builder.py
install -d -o "$OWNER" -g "$(id -gn "$OWNER")" -m 0755 "$ROOT/ratings-data"
runuser -u "$OWNER" -- test -r "$ROOT/imdb_index_builder.py"
runuser -u "$OWNER" -- test -w "$ROOT/ratings-data"
python3 -B -c 'import pathlib,sys; [compile(pathlib.Path(p).read_bytes(),p,"exec") for p in sys.argv[1:]]' bridge.py.beta-new episode_ratings.py imdb_index_builder.py
EPISODE_RATINGS_ENABLED=1 docker compose --project-directory "$ROOT" -p "$PROJECT" -f "$CF.beta-new" config -q
echo "=== Reuse existing IMDb index; deployment never rebuilds it ==="
python3 -B -c 'import episode_ratings as e,sys,json; s=e.status(sys.argv[1]); print(json.dumps(s)); assert s["status"]=="ready", "Initialize/repair the IMDb index separately before deploying to this existing installation"' "$ROOT/ratings-data/imdb-ratings.sqlite"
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
# Update only the feature flag, atomically, preserving owner and permissions.
python3 -B - <<'PY'
import os, re, tempfile
from pathlib import Path
p = Path(".env")
s = p.read_text()
st = p.stat()
pattern = r"(?m)^[ \t]*(?:export[ \t]+)?EPISODE_RATINGS_ENABLED[ \t]*=.*$"
new = re.sub(pattern, "EPISODE_RATINGS_ENABLED=1", s) if re.search(pattern, s) else s.rstrip("\n") + "\nEPISODE_RATINGS_ENABLED=1\n"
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
compose up -d --no-deps --force-recreate "$SERVICE"
health 0.5.0-rc.2
curl -fsS http://127.0.0.1:18123/ratings/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps(s)); assert s["enabled"] and s["status"]=="ready"'
curl -fsS http://127.0.0.1:18123/cache/status | python3 -B -c 'import json,sys; print(json.dumps(json.load(sys.stdin)))'
printf '%s\n' "$REF" > "$ROOT/ratings-data/deployed-ref"
SWAPPED=0
trap - ERR
printf 'Deployed commit=%s\nbridge blob=%s\ncompose blob=%s\n' "$REF" "$(blob bridge.py)" "$(blob "$CF")"
echo "Release candidate health passed; live rating, catalog, latency and client acceptance still required."
