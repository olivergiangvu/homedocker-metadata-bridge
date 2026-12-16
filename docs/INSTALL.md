# Install Metadata Aggregator v1.1.0

[Home](../README.md) · [User guide](USER-GUIDE.md)

## 1. Fresh installation

Use the source tag after publication; the release branch remains a candidate until approved.

Use Linux with Docker Compose and an existing AIOStreams installation. Prepare two reachable configured AIOMetadata manifest URLs: primary SH (TMDB-oriented) and secondary SH2 (TVDB-oriented). Back up/export AIOStreams settings before changing resource selection; keep the existing tracker account. URLs with private profile paths are credentials. Do not paste them into public messages.

```bash
git clone --branch v1.1.0 https://github.com/olivergiangvu/homedocker-metadata-bridge.git
cd homedocker-metadata-bridge
cp .env.example .env
chmod 600 .env
nano .env
sudo install -d -o 65534 -g 65534 -m 0755 ratings-data
docker build -t homedocker-metadata-bridge:1.1.0 --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" .
docker compose config -q
docker compose up -d --no-build --pull never
curl -fsS http://127.0.0.1:18123/health
```

Set SH_MANIFEST_URL and SH2_MANIFEST_URL to the complete URLs before building/starting. Use host-reachable endpoints; host-network Compose means localhost refers to the Linux host. Managed source URLs must be HTTP(S), end in /manifest.json, and have no query, fragment or authority credentials. Preserve the original path token. Keep private .env and overrides.json. Optional flags start disabled; set EPISODE_RATINGS_ENABLED=1 and PROVIDER_RATINGS_ENABLED=1 with your own TRAKT_CLIENT_ID (TMDB_API_KEY optional) for on-demand enrichment. Keep .env mode 0600; rating database bootstrap occurs only when enabled and missing. For an existing ready database, use the [upgrade helper](USER-GUIDE.md#updates-and-rollback) instead; do not bootstrap again.

After first startup, use the private Web UI Configuration page for runtime changes. The persistent JSON takes precedence over bootstrap .env; generated runtime.env is a private mirror, not a second editable configuration. Preserve both with the existing data volume.

## 2. Addon routing

Expose only the existing addon port via a trusted dedicated HTTPS origin reachable by AIOStreams, for example an existing dedicated hostname/port with location / proxying to http://127.0.0.1:18123. Use your own certificate, host and port. Preserve an existing functioning addon endpoint and ID. Do not expose port 18124 or forward /ui/ to it on the addon vhost. Run nginx -t before reload. A separate Docker network needs a verified route to the host.

The aggregate manifest is at the addon origin followed by /manifest.json. The console's Endpoint settings accepts an origin or the full /manifest.json URL, not arbitrary path prefixes. If an existing addon uses a path prefix, retain it in AIOStreams and copy that URL manually; do not change a working endpoint just for the console.

## 3. Private console

From your trusted workstation:

```bash
ssh -N -L 18124:127.0.0.1:18124 USER@SERVER
```

Open http://127.0.0.1:18124/ui/. The management listener is not the addon API. Retrieve the generated administrator token only in your private SSH terminal:

```bash
docker exec homedocker-metadata-bridge cat /data/source-admin.token
```

Enter it in the console to change settings; do not paste into chat, logs or GitHub. Set Endpoint settings once to your verified existing addon URL if not provisioned by the deployment helper. Auto theme follows device appearance. An optional LAN proxy may forward GET requests to /ui/ only, enforce trusted LAN access, set Host to 127.0.0.1:18124, strip Authorization, reject POST and remain inaccessible externally. Homer integration is site-specific, not shipped as host configuration. Use the SSH tunnel for writes.

## 4. Connect AIOStreams

In Installed → Addons → Add by URL, use the aggregate manifest. Select Metadata initially. Keep original primary Catalog and Watch State and other needed non-Metadata resources; preserve stream addons. Remove overlapping Metadata resources. Empty selection can mean all declared resources. If enabling catalog passthrough, review overlapping catalogs and search using the [catalog cutover](CATALOG_PASSTHROUGH_CUTOVER.md). Check known movie/episode IDs, playback/resume and tracker continuity. Do not remove SH Watch State.

## 5. Existing installations

The exact v1.1.0 release helper is for the qualified beta.5 deployment with ready schema-1 ratings, existing .env/overrides and scheduler lock. It is not a migration tool for pre-image versions or ratings-disabled installations. See [updates and rollback](USER-GUIDE.md#updates-and-rollback).
