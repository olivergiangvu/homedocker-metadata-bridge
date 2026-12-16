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

## Beta 1B — snapshot loader and diagnostic

Beta 1A CI passed at 2ea3799c09813c0e15e823cb6ee42b2982d394f5, run 49784331374. identity_snapshot.py adds revision preparation and local loader outside request threads. The digest binds the active source revision, IMDb built_at, database device/inode/size/mtime, UTC day, min_votes, policy version and ordered canonical identity facts used by Alpha 1b (including existing-rating eligibility). Artwork/descriptions are excluded. The local DB build timestamp and parent rows are read from the same immutable read-only SQLite connection. Compare state before/after metadata acquisition, after DB read, and recapture canonical identity after matching. Reject inconsistent or stale observations; worker caches no evidence on failed loads. Consumer must recheck the current revision; optimistic checks are not an atomic cross-service transaction and do not prevent a change immediately after the final check. This is a diagnostic against the existing aggregate metadata endpoint, not direct uncached SH proof or an integrated source activation/refresh hook.

The explicit stdin live audit runs in the existing v1.0.3 container, uses local GETs for health, source state, ratings status and six metadata samples, and reads only the active SQLite snapshot. Normal local metadata requests can exercise existing upstream/cache behavior. No Trakt/TMDB requests by the diagnostic, no files written, no raw metadata or identity records emitted, no runtime module imports added. It checks settled active source configuration, same database/source/date state across the audit, one worker load per series under 50 repeated requests, 50 warm cache hits, pending-only output, and explicit invalidation. It measures revision preparation and total loader time separately from queue/cache bookkeeping latency, plus diagnostic process peak RSS. These are not full production response latency or cgroup peak. Poll timeout is cooperative, not hard cancellation; local HTTP socket timeout 15s. Read-only snapshot replacement races are tested with synthetic state changes; no forced production refresh or activation. Diagnostic scope is six series, not a new independent identity accuracy evaluation. The cache contains pending evidence only.

Synthetic tests cover identity and state revisions, irrelevant artwork, policy/day changes, source/DB races, stale queued keys, malformed inputs, and a temporary read-only SQLite fixture. Shared external API limiter and runtime integration remain separate gates; no policy clearance or actual external calls. Live shadow results must be supplied by the owner before declaring qualification. No deployment, restart, source activation, schema change or production mutation.

## Beta 1B — live acceptance 2026-12-16

CI run 49784822500 completed successfully for 2f1d6723557037a53f7110b43b940a0616de82cf. Owner ran the hash-verified stdin diagnostic in the existing v1.0.3 candidate (d5725082abea7379e5f3a51553f21e7f951af478). Live shadow PASS. Six series, 290 pending candidates, six loads, zero duplicate loads, 554 joined requests including polling, 306 cached result accesses including first reads. Every initial 50-call burst had one queued and 49 inflight responses.

| Series | Pending | Prepare ms | Loader ms | Request median ms | Warm hit median ms |
|---|---:|---:|---:|---:|---:|
| One Piece | 249 | 671.021 | 1700.858 | 0.0841 | 0.0301 |
| Naruto Shippuden | 13 | 506.986 | 940.429 | 0.0792 | 0.0310 |
| Demon Slayer | 28 | 81.574 | 145.148 | 0.0472 | 0.0437 |
| Frieren | 0 | 76.830 | 120.345 | 0.0334 | 0.0329 |
| Bleach | 0 | 310.971 | 370.083 | 0.0308 | 0.0339 |
| Breaking Bad | 0 | 132.399 | 128.319 | 0.0381 | 0.0341 |

Six cache entries, 42594 bytes (41.60 KiB, 8.12% of 512 KiB); explicit invalidation cleared all entries/bytes and advanced generation. Diagnostic peak process RSS 36528 KiB (35.67 MiB); elapsed 11.994s. Maximum observed request 3.6218ms (Naruto), hit 2.2177ms (Bleach), so sub-ms medians do not imply a sub-ms worst case. These are sequential diagnostic queue/cache timings, not full HTTP or concurrent-client latency. No new rating applied. No production module added, source activation or DB rebuild. Post-probe production health v1.0.3, same snapshot built_at 2026-12-16T07:18:03.355682+00:00, ready, min_votes 20, refresh phase success, RAM 32.59 MiB, CPU 0.06%, PIDs 4, OOMKilled false, RestartCount 0, Homer healthy. Post-probe Docker stats are not the peak combined cgroup usage. The actual source/DB race rejection was exercised in synthetic tests, not by forcing a live refresh.

Beta 1A/B local shadow acceptance complete. Alpha 3 live network/policy gates, shared rate limiter and qualification of unreviewed candidates remain open.
