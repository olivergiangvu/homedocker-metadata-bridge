# HomeDocker Metadata Aggregator for AIOStreams

Combine two AIOMetadata configurations into one consistent metadata and catalog layer for AIOStreams, without replacing your streaming addons or watch history.

[![Stable](https://img.shields.io/badge/Stable-v0.5.0-blue)](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases/tag/v0.5.0) [![CI](https://github.com/olivergiangvu/homedocker-metadata-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/olivergiangvu/homedocker-metadata-bridge/actions/workflows/ci.yml)

[Installation](docs/INSTALL.md) · [Usage and configuration](docs/USER-GUIDE.md) · [Release notes](docs/releases/v0.5.0.md) · [Changelog](CHANGELOG.md)

## What it does

- Uses a primary TMDB-oriented AIOMetadata profile, with verified TVDB-oriented metadata as fallback.
- Fills missing movie ClearLogo and conservatively combines series details without changing existing primary episode IDs.
- Optionally mirrors catalogs and search from both providers, with namespaced catalog IDs and bounded caching.
- Optionally supplies English details and verified year hints for Chinese/HK catalog entries.
- Adds verified IMDb episode ratings from a compact local SQLite index, with an in-image weekly native refresh and bounded retry.
- Keeps AIOStreams and AIOMetadata upstream; no custom AIOStreams build.

```mermaid
flowchart LR
  SH[AIOMetadata primary / TMDB] --> B[Metadata Bridge]
  SH2[AIOMetadata secondary / TVDB] --> B
  B -->|Metadata / optional catalogs| A[AIOStreams]
  SH -->|Watch State| A
  S[Existing stream addons] --> A
  A --> C[Your players]
```

## Quick start

**Requirements:** Linux, Docker Compose, an existing AIOStreams installation and two working AIOMetadata manifest URLs. Host reverse proxy or other private network access is needed for AIOStreams to reach the Bridge.

```bash
git clone --branch v0.5.0 https://github.com/olivergiangvu/homedocker-metadata-bridge.git
cd homedocker-metadata-bridge
cp .env.example .env
chmod 600 .env
```

Edit .env privately: set SH_MANIFEST_URL and SH2_MANIFEST_URL to your own complete, reachable URLs. Then:

```bash
sudo install -d -o 65534 -g 65534 -m 0755 ratings-data
docker build -t homedocker-metadata-bridge:0.5.0 --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" .
docker compose config -q
docker compose up -d --no-build --pull never
curl -fsS http://127.0.0.1:18123/health
```

Follow [Installation](docs/INSTALL.md) to connect AIOStreams. Metadata-only is the default; catalog passthrough and Chinese/HK enhancements are optional. Keep the original tracker configuration and stream addons intact.

## Use and maintain

[User guide](docs/USER-GUIDE.md) explains resource selection, optional features, troubleshooting and updates. The stable release is source-based: build the self-contained Python/C++ image locally from the tag. There is no registry image to pull. Ratings are opt-in; the image owns bootstrap and weekly refresh. Existing RC.5 installations should use the pinned stable activation helper, not the fresh-install commands.

This project is not a stream provider or a Watch State writer. Metadata coverage depends on the providers and verified identity. Never share private manifest URLs or .env contents.

[Release history](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases) · [Advanced catalog cutover](docs/CATALOG_PASSTHROUGH_CUTOVER.md).
