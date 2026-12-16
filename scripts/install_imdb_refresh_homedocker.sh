#!/usr/bin/env bash
# Install only after the integrated beta passes live acceptance.
set -euo pipefail
[[ "$EUID" == 0 ]] || { echo "Run with sudo."; exit 2; }
OWNER="$(printenv SUDO_USER || true)"
ROOT="$(docker inspect -f '{{index .Config.Labels "com.docker.compose.project.working_dir"}}' homedocker-metadata-bridge)"
[[ "$OWNER" =~ ^[A-Za-z0-9_-]+$ && "$OWNER" != root && "$ROOT" =~ ^/[A-Za-z0-9_./-]+$ &&
   -f "$ROOT/imdb_index_builder.py" && -f "$ROOT/ratings-data/imdb-ratings.sqlite" ]] || exit 2
curl -fsS http://127.0.0.1:18123/ratings/status |
  python3 -B -c 'import json,sys; s=json.load(sys.stdin); assert s["enabled"] and s["status"]=="ready"'
runuser -u "$OWNER" -- test -w "$ROOT/ratings-data"
cat > /etc/systemd/system/homedocker-imdb-index.service <<EOF
[Unit]
Description=HomeDocker IMDb Episode Rating Index Refresh
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User=$OWNER
WorkingDirectory=$ROOT
ExecStart=/usr/bin/python3 -B $ROOT/imdb_index_builder.py --output $ROOT/ratings-data/imdb-ratings.sqlite
Nice=15
IOSchedulingClass=idle
CPUQuota=50%
MemoryMax=384M
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=$ROOT/ratings-data
TimeoutStartSec=3h
EOF
cat > /etc/systemd/system/homedocker-imdb-index.timer <<'EOF'
[Unit]
Description=Twice-weekly HomeDocker IMDb index refresh

[Timer]
OnCalendar=Mon,Thu *-*-* 04:20:00 Asia/Bangkok
RandomizedDelaySec=15m
Persistent=false

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now homedocker-imdb-index.timer
systemctl list-timers --all homedocker-imdb-index.timer --no-pager
