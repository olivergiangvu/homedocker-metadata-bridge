# Use and maintain Metadata Aggregator

[Home](../README.md) · [Installation](INSTALL.md)

## Web console

Open the private /ui/ on loopback 18124 through an SSH tunnel, or a GET-only trusted LAN monitoring proxy. Pages show actual observed provider status, bounded caches and latency buckets, IMDb index/scheduler state, system counters and effective flags. Monitoring does not fetch upstream manifests or persist metric history; visible-tab polling every ten seconds stops when hidden. Auto follows device theme, explicit Light/Dark is browser-local. Latency buckets are approximate; cgroup memory includes file cache and block devices must not be summed as physical writes. Some historical refresh metrics and Docker restart count are unavailable without new instrumentation.

## Configuration

Use the Configuration page through the SSH tunnel for changes. Unlock with the existing administrator token. Ratings, Providers, Catalog, Cache & upstream and Runtime tabs separate editable settings from effective policy. Edit values across tabs, Save draft, then Apply to briefly restart the existing container. Reset edits removes local changes; Discard draft removes saved unapproved settings. Test saved provider credentials without exposing them. The private runtime-config.json is authoritative after bootstrap; runtime.env is generated in /data, not the host .env. Keep both private (0600) and retain them on recreation. LAN mode is read-only. Do not edit generated files or share keys. Fixed scheduler time and memory/concurrency guardrails are not editable.

## Sources & Manifest

The existing addon URL is copyable; change Endpoint settings only if the reachable origin changes. Source edits regenerate manifest content at the same URL/ID; AIOStreams may need to reload its cached manifest.

Exactly one enabled primary is required (logical sh slot). The initial SH2 secondary (tvdb slot) retains verified legacy enrichment. Add up to eight total secondary sources, edit name/URL, enable/disable or delete; new generic sources contribute catalog/search passthrough only, and full detail depends on primary-compatible IDs. No automatic promotion or unverified episode merging. Primary replacement requires explicit confirmation and does not migrate external Watch State.

Use the SSH tunnel and administrator token from /data/source-admin.token for mutations. Source URLs are masked, not echoed. Save Draft validates the changed source, and keeps the current runtime intact. Apply verifies the revision and holds the scheduler lock, restarts the existing container and confirms the active revision on reconnection. Expect brief interruption; do not apply during refresh. Discard leaves active configuration unchanged; unrelated restart does not activate an unapproved draft. A replacement primary failing preflight retains the preceding active configuration. This is not a guarantee against every upstream outage or crash after successful preflight.

Original SH/SH2 origins are approved by default. To approve additional trusted origins, the local administrator maintains /data/source-origins.json as a JSON array of exact HTTP(S) origins, owned by UID/GID 65534 and mode 0600. Do not approve arbitrary hosts, untrusted DNS or sensitive local services. Managed URLs reject redirects and ambient proxies. Persistent source files, token and pending draft live in ratings-data; do not edit them concurrently with UI writes or disclose them. No Docker socket.

## Optional features

| Setting | Effect |
| --- | --- |
| CATALOG_PASSTHROUGH_ENABLED=1 | Advertise primary and secondary catalogs/search |
| CHINESE_CATALOG_ENGLISH_META_ENABLED=1 | English SH details for supported Chinese/HK IDs |
| CHINESE_CATALOG_TITLE_YEAR_ENABLED=1 | Verified year hint; requires English metadata |
| EPISODE_RATINGS_ENABLED=1 | Local verified IMDb episode ratings |
| IMDB_REFRESH_ENABLED=1 | In-image weekly maintenance |

Flags are in private .env and applied through controlled service recreation; avoid interrupting refresh. Once active source configuration is persisted, source changes use the console, not editing the initial .env URLs. Preserve original Watch State and resource selection. See [catalog cutover](CATALOG_PASSTHROUGH_CUTOVER.md) and [language/year options](CHINESE_SERIES_YEAR_HINT.md).

## IMDb episode ratings

The default minimum is 20 IMDb votes. Generic episode titles are matched only when the series ID, unique episode slot, release year and numbering evidence agree. Existing valid native ratings remain untouched; unresolved identities are not guessed.

Monday 04:20 UTC+07, three attempts per cycle, 30-minute retry, persisted catch-up. Old validated snapshot remains readable until atomic replacement. /ratings/status and /ratings/refresh/status are read-only. Manual refresh for intentional maintenance only: docker exec homedocker-metadata-bridge python3 -B /app/refresh_scheduler.py --run-now. Never run it during deployment or merely to promote a release. IMDb datasets are subject to non-commercial terms.

## Updates and rollback

For qualified beta.6 (5159dcae8a59eaffa6e11ab4f1489911515104f9), use `scripts/deploy_v110_stable_homedocker.sh` from the exact CI-qualified v1.1.0 revision. It checks persistent managed configuration, preserves source/DB/private state, validates live coverage and rolls back to beta.6 on failure. Do not use the historical helpers for this promotion. Older deployments need their appropriate migration path. No re-entry of provider credentials or IMDb rebuild. Avoid UI changes during upgrade.

### Historical v1.0.x procedure

For an existing verified image-based installation with ready schema-1 database and unchanged private Compose layout, resolve the exact immutable release commit. The same v1.0 helper activates stable or restores it from a later compatible candidate. Run in Bash on the host:

```bash
(
set -euo pipefail
REPO=https://github.com/olivergiangvu/homedocker-metadata-bridge.git
REF="$(git ls-remote "$REPO" 'refs/tags/v1.0.2^{}' | awk 'NR==1{print $1}')"
if [ -z "$REF" ]; then
  REF="$(git ls-remote "$REPO" refs/tags/v1.0.2 | awk 'NR==1{print $1}')"
fi
[[ "$REF" =~ ^[0-9a-f]{40}$ ]]
curl -fsSL "https://raw.githubusercontent.com/olivergiangvu/homedocker-metadata-bridge/$REF/scripts/deploy_stable_homedocker.sh" | sudo bash -s -- "$REF"
)
```

An optional second helper argument is the existing reachable manifest URL, verified and seeded only if absent. The helper checks source/image provenance, locks the scheduler, verifies frozen runtime hashes, builds/reuses the pinned image and recreates only this service. It checks health, UI isolation, source status, rating readiness and unchanged DB inode/size/mtime and .env/overrides hashes. Activation errors restore the previous verified image and bridge/Compose files; retain that image. It is not a full backup/restore of arbitrary private configuration migrations. Do not deploy concurrently with source edits or pending Apply. It does not rebuild IMDb. The base image and Alpine packages are not digest-pinned; source pinning is not byte-reproducible packaging.

Previous stable rollback: resolve the immutable v1.0.0 tag and run its own scripts/deploy_stable_homedocker.sh with that SHA. Emergency previous-generation rollback remains available using the immutable v0.5.0 tag helper at commit 1c3bef25a3e7dc51e49413d1c7a4e08fa694b181. That version ignores v1 source files and uses the initial .env SH/SH2; the Web UI disappears and Homer will be offline. Preserve v1 private files for later reactivation. Review any schema/config incompatibility before rollback. Never use docker compose down -v or blindly prune rollback images. Fresh installations and ratings-disabled/pre-image migrations require their own reviewed procedure.

## Verification

```bash
docker compose ps
curl -fsS http://127.0.0.1:18123/health
curl -fsS http://127.0.0.1:18123/ratings/status
curl -fsS http://127.0.0.1:18123/ratings/refresh/status
curl -fsS http://127.0.0.1:18124/ui/api/status
```

Check exact image revision, metadata/catalog parity, known playback and Watch State. Do not print private manifest credentials or raw logs in issues. A health response alone is not full client regression. See [release history](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases).
