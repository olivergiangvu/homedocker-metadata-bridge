# Install Metadata Bridge

[Home](../README.md) · [Usage](USER-GUIDE.md)

## 1. Prepare your existing services

You need Docker Compose on Linux, AIOStreams and two configured AIOMetadata manifest URLs. Use a TMDB-oriented profile as primary (SH) and a TVDB-oriented profile as secondary (SH2). Copy each complete Manifest URL from its existing addon configuration. Treat URLs containing profile tokens as credentials.

Back up/export the existing AIOStreams configuration before changing any addon resources. Do not remove its existing tracker account.

## 2. Start the Bridge

```bash
git clone --branch v0.5.0 https://github.com/olivergiangvu/homedocker-metadata-bridge.git
cd homedocker-metadata-bridge
cp .env.example .env
chmod 600 .env
nano .env
```

Set SH_MANIFEST_URL and SH2_MANIFEST_URL to the complete URLs reachable from your Linux host. If AIOMetadata is published to host loopback, an internal origin such as http://127.0.0.1:3232 can be used **only** when it reaches the same service; preserve the exact path/profile. Do not guess tokens, strip query parameters or share the values. Leave optional features off initially.

```bash
sudo install -d -o 65534 -g 65534 -m 0755 ratings-data
docker build -t homedocker-metadata-bridge:0.5.0 --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" .
docker compose config -q
docker compose up -d --no-build --pull never
docker compose ps
curl -fsS http://127.0.0.1:18123/health
curl -fsS http://127.0.0.1:18123/manifest.json
```

Health should be OK and the manifest version 0.5.0. A healthy process does not by itself prove upstream metadata works. The provided Linux host-network deployment listens only on 127.0.0.1:18123.

To enable IMDb ratings, set EPISODE_RATINGS_ENABLED=1 and IMDB_REFRESH_ENABLED=1 in the private .env before starting (or recreate only this service afterward). The scheduler bootstraps a missing database inside the container; metadata remains available while it builds. Existing installations must retain ratings-data and must not use a fresh bootstrap for upgrades. See [upgrade and rollback](USER-GUIDE.md#updates-and-rollback).

## 3. Make the addon reachable

AIOStreams must reach the Bridge URL. A separate Docker container cannot normally access the host's 127.0.0.1 address. If nginx runs directly on the same Linux host, add this scoped location to your existing trusted HTTPS vhost:

```nginx
location /metadata-bridge/ {
    proxy_pass http://127.0.0.1:18123/;
    proxy_set_header Host $host;
    proxy_connect_timeout 5s;
    proxy_read_timeout 25s;
}
```

Back up nginx configuration, run sudo nginx -t, then reload nginx only if validation succeeds. Use your own hostname, and restrict access to the trusted network/users as appropriate. Do not expose the raw Bridge port. A containerized proxy needs a separately verified route to the host.

Confirm https://YOUR-HOST/metadata-bridge/manifest.json is reachable from AIOStreams before continuing.

## 4. Connect AIOStreams

In AIOStreams configuration, use **Installed → Addons → Add by URL** and enter the Bridge manifest. Edit the addon resources in Advanced Mode:

| Addon | Initial resources |
| --- | --- |
| Metadata Bridge | Metadata |
| Primary AIOMetadata (SH) | Existing Catalog and Watch State; retain other needed non-Metadata resources |
| Secondary AIOMetadata (SH2) | Existing needed non-Metadata resources |
| Existing stream addons | Unchanged |

Make Bridge the metadata source without enabling duplicate metadata providers. An empty resource selection can mean all declared resources, not none. Save/Install and refresh. Check a known movie, episode, resume and existing tracker account before broad use.

Next: [Optional catalogs, language and maintenance](USER-GUIDE.md).
