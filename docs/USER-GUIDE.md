# Use and maintain Metadata Bridge

[Home](../README.md) · [Installation](INSTALL.md)

## Everyday use

Browse and play as usual in AIOStreams. The Bridge supplies metadata, not streams; your existing stream providers and Watch State integration stay separate. Primary metadata is preferred and secondary data fills verified gaps. No provider can guarantee artwork or exact identity for every title.

## Optional features

Edit the private .env and recreate only the existing service with docker compose up -d. Do not replace credentials or overrides.

| Setting | Effect |
| --- | --- |
| CATALOG_PASSTHROUGH_ENABLED=1 | Mirror both configured providers' catalogs/search |
| CHINESE_CATALOG_ENGLISH_META_ENABLED=1 | English SH details for supported Chinese/HK catalog IDs |
| CHINESE_CATALOG_TITLE_YEAR_ENABLED=1 | Verified series year hint; requires English Meta enabled |

All three are off by default. When using catalog passthrough, select Bridge Metadata + Catalog in AIOStreams and remove overlapping source catalogs/search resources where appropriate; preserve SH Watch State and catalog order. Do not automatically enable every catalog. See [catalog cutover](CATALOG_PASSTHROUGH_CUTOVER.md) for resource migration and rollback. English details need the original Chinese/HK addon Catalog enabled and its Metadata disabled; see [language/year options](CHINESE_SERIES_YEAR_HINT.md).

## Check or troubleshoot

```bash
docker compose ps
docker compose logs --tail=80 metadata-bridge
curl -fsS http://127.0.0.1:18123/health
```

| Symptom | Check |
| --- | --- |
| Cannot add addon | URL is reachable from AIOStreams, HTTPS proxy path and health |
| Missing metadata | Both upstream manifests, resource selection and provider identity |
| Duplicate catalogs | Overlapping Catalog resources; preserve the original selections |
| Slow search | Upstream availability and workload; do not assume all latency is Bridge-side |
| Missing watch history | Restore original Watch State integration; Bridge never writes watch state |

## Updates and rollback

Back up the checkout, private .env, overrides.json and AIOStreams configuration. Select a reviewed stable tag rather than a moving branch, review changes, and recreate only the Bridge service. Confirm health, manifest, known metadata, catalog and playback/watch-state continuity. Keep the previous tagged source and private configuration for rollback. Restore prior resource selection if the Bridge is disabled. Do not use docker compose down -v or modify unrelated services.

Keep manifest URLs, API keys and private configuration out of logs/issues. [Release history](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases).
