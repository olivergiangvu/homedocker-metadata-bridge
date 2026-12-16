# Beta 1A — local non-blocking identity shadow pipeline

## Baseline and scope

Alpha 3B commit 076ab147600b75d76da4bb334b08bed056941f57 passed CI 49783910407. Alpha 2 live simulation passed 11/11 reviewed samples. Alpha 3A/B were tested offline only; no live Trakt integration or policy clearance. Published stable remains v1.0.2, production candidate remains v1.0.3 (last owner log). This branch adds an isolated prototype, not a runtime or Docker change.

identity_worker.py has an explicitly started single thread. Request submits a small (series IMDb ID, revision SHA-256) key or returns a cached immutable result. It never invokes the loader, performs SQL, external I/O or serializes metadata in request(). Lock contention immediately returns busy. Active/queued keys are deduplicated within the generation. Queue full, disabled, invalid, inflight and cooldown return no evidence; integration must return existing metadata. Loader runs outside the lock and must load and verify a consistent local snapshot. No Trakt transport is connected. No automatically approved identity or rating application.

## Proposed limits (prototype only)

- One worker thread; eight pending keys plus one active job.
- 32 cache entries, 512 KiB total serialized evidence, 128 KiB per entry, 2000 proposals per entry.
- Positive or empty result TTL 300s, failure cooldown 60s, LRU eviction.
- Cache only projected local pending identity records: canonical video ID, SH/IMDb slot, IMDb episode ID, evidence class and pending decision. No raw metadata, ratings, approved reviewer assertions, external provider payloads, credentials, persistent cache or file writes.
- Generation invalidation drops pending work and cache. Old in-flight completion cannot publish. Revision key must bind active source configuration, canonical identity fingerprint, IMDb snapshot, policy revision and UTC airing day. Caller must reject stale revisions before enqueue/loading and before consuming results; merely supplying a digest is not proof of consistency. No revision computation or runtime hooks in this prototype.
- Explicit close clears cache and pending work; running loader cannot be forcibly canceled. A daemon thread is not a hard execution deadline. Integration must bound loader I/O and work, handle shutdown and scheduler contention. No background process started by importing module.
- Cache byte limit covers serialized payloads, not Python heap or SQLite working memory. The 512 KiB proposal is not permission to exceed existing 28 MiB aggregate payload budget; integration must reallocate within it or obtain owner approval. No runtime CPU/RAM measurement claimed.

## Test and follow-up gates

Synthetic tests cover explicit start/stop, duplicate suppression, queue full, bookkeeping lock contention, stale generation discard, revision separation, TTL, failure cooldown, LRU bounds, output projection, and local resolver end-to-end. Verify final CI. No production data or external API used in tests.

Beta 1B: bounded local snapshot loader and revision consistency audit (source config, metadata, database atomic replacement, UTC date); shared cooldown and rate limiter design for optional transport only after policy clearance; controlled host shadow benchmark, no new containers. Review cross-path uniqueness and approval provenance before any rating application. Test refresh/activation races, loader errors, contention, long series and resource peaks. Do not expose worker on search/catalog or add live runtime imports until owner approval. Future integration must preserve native ratings, canonical IDs/order and Watch State, pass core 474, generic 336, anime 183 regression and meet warm metadata target under 10ms. These are future acceptance gates, not tested by Beta 1A.
