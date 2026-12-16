# Changelog

## 1.1.0 — On-demand multi-provider episode ratings (release candidate)

- Whole-show Trakt identity matching, local IMDb priority, Trakt and conditional TMDB episode-rating fallback. Preserve native ratings, canonical episodes and Watch State ownership.
- Bounded two-worker admission, transient cache recovery, 2 MiB final-entry ceiling within existing cache budget; no additional container or database.
- Unified Web UI configuration: private credential tests/replacement, draft/apply/discard, persistent JSON and synchronized runtime.env, owner-confirmed beta.5 persistence and client acceptance.
- Accepted beta.4: +1,042 ratings, 474/474 core, 336/336 generic, owner-confirmed client acceptance. Stable packaging retains the matching engine unchanged. See [release notes](docs/releases/v1.1.0.md); final stable-image activation and explicit publication approval remain separate.

## 1.0.3 — Anime and localized episode ratings (candidate)

- Separate anime rating enrichment from metadata mixing; retain SH episode structure on series and anime routes. For anime without explicit episode IDs require an exact composite plus named title or reviewed alias; no generic-number-only fallback.
- Extend reviewed localized identity registry, initially Overgeared; no score hardcoding, schema change, new network dependency, or vote threshold change. Unreviewed translated titles remain fail-closed. See [identity policy](docs/rating-identity.md).
- Stable promotion pending CI, live regression and explicit owner acceptance.

## 1.0.2 — Universal IMDb Episode Rating Stable (2026-12-16)

- Generalize generic episode matching across series and localized numbering formats using matching IMDb parent/composite IDs, unique season/episode slots and matching release year. Preserve the stricter existing Doctor X evidence, explicit episode ID and native rating paths; reject conflicting or ambiguous identities.
- Retain the owner-approved minimum IMDb votes default of 20; explicit deployment overrides remain respected. No index schema, refresh scheduler, network, catalog/search or Watch State change. Existing IMDb snapshot is reused.
- Add regression fixtures and bounded live generic-title coverage audit. Live acceptance: 336/336 sampled generic ratings (previously 12/336), 474/474 core episodes, 9.22 ms warm median, 32.52 MiB RAM snapshot, no OOM/restarts. See [release notes](docs/releases/v1.0.2.md). No claim of universal coverage when upstream IDs, year or episode ordering cannot be verified.

## 1.0.0 — First Major Stable (2026-12-16)

- Owner-approved freeze of qualified candidate fa8cceb04a159b7145441e4270fd50504c8d7f10. Seven-page private console, Auto theme, active manifest copy, single-primary supplementary source management, authenticated draft/apply. No core rating/maintenance algorithm change.
- Final HomeDocker: 474/474 episode ratings, 56/56 repeat parity, 198 catalogs/10 searches, 6.36ms warm median, 28.62MiB Docker memory snapshot, 94.80MiB existing database, no OOM/restarts. 143 automated tests plus theme checks. Observational audit; see [release notes](docs/releases/v1.0.0.md).
- Stable deployment and rollback helper preserves existing data and private config; no forced IMDb rebuild. Stable tag activation is a separate host step.

## 0.5.0 — Stable (2026-12-16)

- Owner-approved RC.5 freeze: verified episode ratings, bounded raw/search/final caches and single-flight; no third-party source or Watch State changes.
- One self-contained Docker image with native C++ IMDb refresh, compact schema-1 SQLite and persisted weekly retry/catch-up. No hard CPU/RAM quota; 64 PID guardrail. No host timer or retained dataset history.
- HomeDocker RC.5: full refresh 186.746s, 885,584 rated rows, 94.80 MiB database, 474/474 sampled episodes, 56/56 repeat parity, 5.53ms warm median, 23.83 MiB post-audit Docker RAM, no OOM/restarts. 122 offline tests and native image CI passed. Timings observational; see [release notes](docs/releases/v0.5.0.md).
- Stable promotion changes runtime version/image tag only; deployment/rollback helper preserves existing database and private configuration. Stable runtime activation is separately verified on host.

## 0.4.6 — Stable publication (2026-12-14)

- Owner accepted the deployed hotfix; source SHA-256 and effective CPU/memory/PID limits matched the audited baseline. Version-only promotion and CI passed; [v0.4.6 Stable](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases/tag/v0.4.6) is published. Existing HomeDocker runtime was not changed. See [release notes](docs/releases/v0.4.6.md).

## 0.4.6 — HTTP listen backlog (2026-12-13)

- Set the Bridge HTTP server's listen backlog to 32 instead of the observed default of 5. No change to worker concurrency, resource limits, catalog selection, metadata merge, cache TTLs, or Watch State.
- HomeDocker build, restart and health checks passed; the live socket reports backlog 32. Idle Bridge memory snapshot: 17.61 MiB of 128 MiB.
- Prior v0.4.5 ten-catalog tests returned 65ms, 182ms and 1118ms on repeats; the last included a 1080ms outlier. Post-deployment v0.4.6 checks preserved 198 catalogs and all 10 search catalogs. Across 24 warm batches (8 per query), all 240 responses matched their respective initial batch payloads. Warm batch medians: 121ms, 89ms, 203ms; overall median 133ms from displayed rounded timings, maximum 540ms, and 20/24 batches below 200ms. Maximum warm TCP connect time 10.9ms. A connection-queue delay is a hypothesis, not a proven cause; this was not a controlled before/after backlog experiment. Full client regression remains pending.
- Runtime manifest and health remain 0.4.0. No new release tag or private configuration changes.

## 0.4.5 — Indexed catalog validation (2026-12-13)

- Store an immutable (media type, catalog ID) index alongside each upstream manifest cache entry. Use the index for catalog validation on cache hits; preserve the existing ID checks and manifest fetch/scan fallback on cache misses. The index expires and is evicted with the corresponding manifest entry.
- Move cache snapshot creation outside the cache write lock. Preserve search cache, TTLs, catalog payloads and metadata behavior. No new dependency or service; existing 1 CPU / 128 MiB / 64 PID limits retained.
- HomeDocker build, restart, health and 198-catalog coverage checks passed. Six-catalog tests at 1 CPU: The Americans first request 856ms, warm median 52ms (45–79ms); Slow Horses first request 771ms, warm median 64ms (36–109ms). Eight warm batches per title matched their respective first-response payloads. Idle Bridge snapshot: 18.09 MiB RAM.
- Mean of the two warm medians was 58ms, versus 164ms in the earlier v0.4.4 CPU test. Upstream cache state and workload may differ; these are Bridge-level measurements, not client end-to-end latency or a controlled cold-cache test.
- Runtime manifest/health remain 0.4.0. Full remote-client playback, artwork and Watch State regression are not established by these tests.

## 0.4.4 — Bridge CPU quota optimization (2026-12-13)

- Increase Bridge CPU quota from 0.50 to 1.00 CPU in Compose and live runtime; memory (128 MiB) and PID (64) limits remain unchanged.
- HomeDocker six-catalog warm-search A/B/A (8 batches per condition): median 271ms / 164ms / 281ms; throttle events 17 / 2 / 19; throttled time 653ms / 142ms / 826ms. Payload equality passed for all batches. 1 CPU reduced median relative to the mean of the two 0.5 CPU medians by 40.6%.
- Persistent Compose validation, live Docker update, runtime quota (100000/100000), and Bridge health passed. No new image, source modification, upstream routing or Watch State change; no restart required. Runtime manifest and health still report 0.4.0.
- End-to-end client latency and full remote-client regression were not measured by this benchmark.

## 0.4.3 — Internal upstream routing (deployment configuration, 2026-12-13)

- HomeDocker Bridge now reaches both existing AIOMetadata profiles directly at `http://127.0.0.1:3232` over its existing host network, bypassing public HTTPS/DDNS and the reverse proxy for these internal calls only. Preserve the full private manifest path and profile identity. Public client-facing routes, SH Watch State and other services are unchanged by this configuration change.
- Preflight: both upstream manifests matched except volatile `_debug` and `_timestamp`; all critical fields and all 190 SH + 8 SH2 catalog descriptors matched. On the second comparison pass all eight sampled Search/Detail payloads matched and no loopback URLs were detected. Public-first ordering can warm upstream caches; this is not an isolated network latency benchmark.
- Deployment: Bridge-only Compose recreation succeeded, health and Bridge manifest parity passed, and 198 catalogs remained advertised.
- Six-catalog benchmarks after deployment: The Americans 1.754s / 0.330s / 0.334s; Slow Horses 2.069s / 0.302s / 0.385s. Stable result counts across repetitions. Compared with the earlier 3.472s first run for The Americans, first-request wall time decreased 49.5%, but upstream cache conditions differed. Warm mean across both titles was approximately 338ms; the 150ms target remains unmet.
- Configuration-only milestone: `bridge.py` remains the v0.4.2 source, runtime manifest and health remain 0.4.0; no new Compose image, dependency, or public release tag. Private .env is never committed. Full remote-client playback, artwork and Watch State regression still require client-side confirmation.

## 0.4.2 — Search cache performance hotfix (2026-12-13)

- Dedicated in-memory search cache: 256 entries, 8 MiB serialized payload budget; non-empty search TTL 1800s, empty search TTL 300s. Existing metadata and non-search catalog cache behavior is unchanged.
- Coalesce identical concurrent search requests by provider, path and query using single-flight futures. Log provider, cache hit/miss, elapsed milliseconds and joined flights without logging private URLs or search terms.
- HomeDocker deployment health check passed. Six-catalog benchmark for The Americans: 3.472s first run, 0.324s and 0.380s repeated runs; all six catalogs returned successfully each run, with stable result counts. Cache MISS then HIT confirmed; concurrent identical-request coalescing was not independently exercised in that benchmark.
- Runtime manifest and health still report 0.4.0, matching the deployed source; these hotfix numbers identify source revisions, not new addon manifest versions.
- No Compose, resource-limit, Watch State, profile or private configuration changes. No new dependency or service.
- Cold search remains upstream-dependent. Direct local upstream routing, connection pooling, stale-while-revalidate and LumiereDB are not included.

## 0.4.1 — Search fast path hotfix (2026-12-13)

- Return mirrored search catalog payloads without synchronous ClearLogo enrichment. Existing upstream artwork and other fields are preserved; non-search Home catalog and Detail enrichment remain unchanged.
- HomeDocker deployment passed; TVDB Series Search payload parity passed for Love, The Crown and Game of Thrones. Bridge first responses after direct upstream warm-up: 0.110s, 0.091s and 0.250s; repeat responses: 0.024s, 0.010s and 0.009s.
- Earlier Love benchmark measured 6.40s through the Bridge, with no extra logos. Cache conditions differ between runs, so this is not a controlled cold-cache comparison.
- Runtime manifest and health remain 0.4.0, matching the deployed hotfix.

## 0.4.0 — Stable (2026-11-08)

- **One integrated Metadata Bridge component, no additional production Docker service:** Chinese Catalog English Detail and verified premiere-year hint are optional features of existing `homedocker-metadata-bridge` on port `18123`; existing Nginx port `18453` and SH/SH2 are unchanged.
- **English metadata adapter:** verified `tch:movie|series:<tmdb>[:<imdb>]` remapped to SH English metadata while preserving original card ID, canonical movie playback and series episode IDs. No title-only IMDb/TMDB assumptions.
- **Year hint for duplicate-name series:** append identity-verified SH premiere year to English series display names, e.g. `Cause of Death (2026)`, only when series-level year evidence is consistent with the final merged record. Does **not** invent an external ID or bypass Trakt+ verification.
- **Versioned, opt-in and backwards compatible:** stable manifest/health `0.4.0`; existing Bridge addon ID and general Meta/Catalog resources unchanged. `tch:` meta prefix only advertised when the English feature is enabled. Two new flags default OFF, with production `.env` migration explicitly controlled.
- **Real HomeDocker staging:** Cause of Death `tch:series:331912` returned English name with `(2026)`, 25 episodes, first playable ID `tt45680280:1:1`. Movie English detail and other series tested; IINA auto-match after year hint awaits production/isolated end-to-end acceptance.
- **No Watch State changes, new databases, image forks or downstream player modification.** SH remains Watch State owner; full rollback to previous v0.3.0 source/Compose/`.env` supported.
- **Not included:** Draft PR #18 Collection Similar; speculative authenticated external-ID transfer to IINA.
- See [v0.4.0 release notes](docs/RELEASE_v0.4.0.md) and [year hint design](docs/CHINESE_SERIES_YEAR_HINT.md).


## 0.3.0 — Stable (2026-11-02)

- **Production-verified Movie ClearLogo:** when SH movie metadata has no valid logo, pull only `meta.logo` from SH2 after strong matching IDs. No title matching; no change to other metadata, playback IDs or Watch State. Anime passthrough unchanged.
- **Opt-in Catalog Passthrough:** mirror all configured SH then SH2 catalogs from their existing AIOMetadata manifests. Preserve each catalog's filters, order, media IDs and preview data. Namespace source catalog IDs to avoid SH/SH2 collisions.
- **Catalog logo enrichment:** supplement only missing preview logos from full metadata and verified cross-source fallback; bounded by `CATALOG_ENRICH_LIMIT=12`, workers 4 by default. Home Hero Rotate verified visually on two movies using official AIOStreams.
- **Collection member repair:** translate only SH-owned `collection.sources[].catalogId` references to the Bridge catalog namespace; retain member IDs, folder nesting, genres, artwork and external-addon references. Restored real Collection navigation in official AIOStreams after addon refresh.
- **No Watch State proxy:** SH Watch State remains owned and operated by SH, with no Bridge writes.
- **Validated on HomeDocker:** 198/198 manifest catalog descriptors and safe source page parity; movie Detail logos and Midnight Diner episode ID fingerprints preserved; multiple CI/test runs successful.
- **Coverage research:** 36-page cohort: 652/694 previews already with logo, 5 verified recovered unique titles; no recoverable previews outside current page cap. Fanart.tv tested on 12 verified still-missing works: one compatible HD logo, 11 not found. No production Fanart source change.
- **Security and rollback:** opt-in disabled by default for new instances; existing production enabled via its private `.env`; stage/enable/Collection deployment scripts protect known source hashes and back up previous state. No AIOStreams fork/custom image or SH/SH2 source edits.
- Read [Stable release notes](docs/RELEASE_v0.3.0.md) and [Catalog cutover](docs/CATALOG_PASSTHROUGH_CUTOVER.md) before changing an existing installation.

**Operational qualification:** samples and UI acceptance are not an exhaustive whole-library audit; cold-cache Search response-time targets and all Collection variants were not comprehensively benchmarked. No new API providers added.

## Unreleased — Docker pilot health reliability

- Use lightweight BusyBox health probe with 12-second Docker timeout instead of spawning an extra Python interpreter.
- Add CI smoke test for unprivileged read-only Alpine health probe.
- Document observed HTTP-200 versus Docker-unhealthy mismatch and safe Bridge-only recreation.


## Unreleased

- Unified SH/SH2 series search by verified IMDb/TMDB/TVDB identity, not display name.
- Canonical search results prefer SH title and artwork; TVDB is a fallback.
- Unified series Meta retains SH episodes and appends verified TVDB-only slots,
  including the 10 S3 entries seen by the `Midnight Diner` preflight.
- SH-managed anime series remain passthrough even when their resource type is `series`.
- Missing metadata fields fall back across providers without rewriting IDs,
  release dates, season numbers, or watch state.
- Extend offline tests for different ID namespaces, distinct same-name shows,
  20+10 episode union, identity conflicts and provider-only titles.
- Document deduplicated search catalog cutover and separate Media Servers results.


- Compare SH/SH2 episode cohorts by shared ID and season/episode, flag conflicting air dates and TVDB-only seasons without printing IDs.
- Add 20-vs-30 and conflicting-video-ID test fixtures (14 tests total).
- Fix real AIOMetadata v3.8.2 ID recognition (`imdb_id`, underscore-prefixed ids, and `meta.id`); reject self-contradictory IDs.
- Add offline integration tests with actual AIOMetadata field layout.
- Add redacted, read-only upstream probe for HomeDocker; no live connections or watch state mutations required during CI.

- Add GitHub Actions CI for offline tests, syntax and Compose validation.
- Add GitHub-first publishing workflow and secret-safe ignore rules.
- Preserve the independent SH Watch State tracker in the integration plan.

## 0.1.0 — controlled pilot

- Hybrid series metadata with conservative series/episode identity checks.
- Logical JSON passthrough for non-series metadata from SH.
- Search catalog federating SH and SH2.
- Read-only upstream requests, bounded in-memory response cache.
- No Watch State resource, no stream adapter, no HomeDocker data migration.
