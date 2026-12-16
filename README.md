# Metadata Aggregator for AIOStreams

One self-hosted metadata layer for AIOStreams: a canonical primary source, verified supplementary enrichment, bounded caching, local IMDb and optional on-demand Trakt/TMDB episode ratings and a private management console. No custom AIOStreams build, stream replacement or Watch State writes.

[![Release](https://img.shields.io/badge/Release-v1.1.0-blue)](docs/releases/v1.1.0.md) [![CI](https://github.com/olivergiangvu/homedocker-metadata-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/olivergiangvu/homedocker-metadata-bridge/actions/workflows/ci.yml)

[Installation](docs/INSTALL.md) · [Usage and configuration](docs/USER-GUIDE.md) · [Release notes](docs/releases/v1.1.0.md) · [Changelog](CHANGELOG.md)

## Features

- Exactly one primary, initially SH; existing SH2 retains verified identity-based enrichment. Additional secondary sources contribute catalog/search passthrough, not arbitrary metadata or episode merging.
- Missing artwork, verified series details, optional catalog mirroring and Chinese/HK English metadata/year hints.
- Bounded raw, search and final response caches; local compact SQLite IMDb ratings (20-vote minimum, verified generic episode matching) with native C++ weekly refresh and persisted retries.
- Web-managed runtime flags, provider credentials, rating policy, bounded cache/timeout settings; validated draft/apply, persistent JSON and private generated ENV. Host .env is bootstrap-only.
- Seven-page responsive console: Overview, Providers & Catalogs, Cache & Performance, IMDb & Refresh, System & Diagnostics, Sources & Manifest, Configuration. Auto/Light/Dark theme.
- Copy the active aggregate manifest; authenticated source add/edit/enable/disable/delete, explicit draft/apply and stable source IDs. No Docker socket or additional runtime service.

## Quick start

Use the v1.1.0 tag after publication; the release branch is not a published stable tag.

Linux, Docker Compose, existing AIOStreams and two working AIOMetadata manifest URLs are required for initial setup. Preserve complete private profile paths.

```bash
git clone --branch v1.1.0 https://github.com/olivergiangvu/homedocker-metadata-bridge.git
cd homedocker-metadata-bridge
cp .env.example .env
chmod 600 .env
# Edit .env privately before starting.
sudo install -d -o 65534 -g 65534 -m 0755 ratings-data
docker build -t homedocker-metadata-bridge:1.1.0 --label "org.opencontainers.image.revision=$(git rev-parse HEAD)" .
docker compose config -q
docker compose up -d --no-build --pull never
curl -fsS http://127.0.0.1:18123/health
```

Follow the [installation guide](docs/INSTALL.md) for the addon endpoint and private console. Metadata-only and ratings opt-in remain the fresh-install defaults. Keep the original Watch State tracker and streaming addons.

## Access and updates

Addon API: loopback 18123, via your existing trusted reverse proxy. Management console: separate loopback 18124, /ui/. Use an SSH tunnel for authenticated source changes; a LAN monitoring proxy must be GET-only and strip Authorization. Never expose the management port publicly.

Existing installations on the qualified beta.5 image with a ready schema-1 rating database should use the [stable activation/rollback procedure](docs/USER-GUIDE.md#updates-and-rollback), not fresh-install commands. The release is source-based; build locally, no published registry image. The stable helper preserves the database and private configuration. No IMDb rebuild during promotion.

Accepted beta.4 HomeDocker audit: +1,042 episode ratings (1,041 IMDb, one Trakt), 474/474 core, 336/336 generic ratings, 9.05 ms core warm median, 39.95 MiB idle memory, unchanged 94.80 MiB database, zero OOM/restarts. Observational measurements, not universal performance guarantees. See release notes for limitations.

Never share private manifest URLs, tokens, .env or source configuration. IMDb datasets are subject to their non-commercial terms. [Release history](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases).
