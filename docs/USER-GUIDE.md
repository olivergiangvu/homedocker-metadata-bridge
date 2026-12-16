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

## IMDb episode ratings

Set EPISODE_RATINGS_ENABLED=1 and IMDB_REFRESH_ENABLED=1 to enable the in-image builder and weekly schedule (Monday 04:20 UTC+07). Three attempts per weekly cycle, 30 minutes between failures, persisted state; no host timer. The old snapshot stays readable until validated replacement. Inspect /ratings/status and /ratings/refresh/status. Manual refresh: `docker exec homedocker-metadata-bridge python3 -B /app/refresh_scheduler.py --run-now`. Do not invoke it during a release activation or when a refresh is already running. The official datasets are for non-commercial use subject to IMDb terms.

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

For the existing image-based HomeDocker installation (RC.5 or a later verified, schema-1-compatible beta), use the exact stable release commit as REF, not a branch. The same command activates stable or rolls a later compatible beta back to stable:

```bash
REF=REPLACE_WITH_EXACT_RELEASE_COMMIT_SHA
curl -fsSL "https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge/$REF/scripts/deploy_stable_homedocker.sh" | sudo bash -s -- "$REF"
```

The helper verifies source and image provenance, acquires the scheduler lock, builds/reuses the pinned image, recreates only the existing service, checks health and database inode/size/mtime and private configuration hashes. It restores the previously verified image on activation failure. No database rebuild, no data removal, no .env mutation. A refresh in progress blocks deployment; do not kill it. Keep the prior image until acceptance. After unlocking, the normal weekly schedule resumes. A newer incompatible DB schema or unknown local source requires explicit migration review. Fresh installations follow INSTALL.md; pre-image installations require a separately reviewed migration (v0.4.6 is historical). Never use docker compose down -v. Confirm known metadata, catalog and playback/watch-state continuity after activation. No routine source backup is needed; use immutable tags. Back up irreplaceable private data when a migration risks it.

Keep manifest URLs, API keys and private configuration out of logs/issues. [Release history](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases).
