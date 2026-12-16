# Alpha 3A — Trakt identity evidence (offline)

## Alpha 2 qualification

Owner's 2026-12-16 HomeDocker log: production candidate d5725082abea7379e5f3a51553f21e7f951af478, review engine 6c253734d880b8d2d9e043f2dece5a9d382019d1, UTF-8 workflow fix d62754772f20dc254cdf652f06ef018ecf4d5724. CI for fix succeeded. 11 approved samples simulated 11 ratings: One Piece 2, Demon Slayer 3, Naruto Shippuden 3, Frieren 3. One pending case remained untouched. All four series passed non-rating parity, no validator rejections on approved samples; original review packet preserved. Same IMDb snapshot 2026-12-16T07:18:03.355682+00:00, ready, min 20 votes, 885584 rated rows, 99401728 bytes. Production version 1.0.3, post-audit RAM 31.77 MiB, CPU snapshot 0.15%, no OOM/restart. This verifies simulation behavior on operator-reviewed samples, not independent proof of every mapping or production-path performance. Some earlier direct IMDb pages were inaccessible; review packet must not be treated as a universal ground truth. No real packet committed.

## Offline adapter

identity_trakt_shadow.py accepts supplied Trakt-shaped show/season payloads, canonical metadata and local IMDb parent rows. It has no HTTP client, credentials, persistence, runtime import or rating output. It indexes named normalized titles and exact UTC airing dates, rejects duplicate IDs/slots, verifies show IMDb parent, and invokes the existing local validator on a temporary copy. Provider numbering is evidence, not canonical numbering. Returned evidence remains pending; no title/date-only approval, no generated reviewer, no automatic conversion into Alpha 2 approval. It preserves original metadata. A conflicting explicit identity fails closed.

Provider episode IDs are unique only in supplied scope. Caller must establish provenance, parent binding, permitted use, bounded input bytes and season completeness. Missing seasons, shared source lineage and timezone/airing differences limit inference. The local compact DB includes rated slots and ambiguity siblings, not a full global catalog. Exact title/day rejects legitimate variants; do not loosen to fuzzy/ordinal/date-only automatic matches. Synthetic fixtures test the algorithm, not actual provider responses.

## Next gates

Alpha 3B: qualified adapter transport/worker only after reviewing Trakt API use policy for this self-hosted addon and permitted downstream use. Keep disabled by default, avoid bulk fetch and persistence pending policy clearance; own credentials outside source, bounded requests/bytes/deadline, no redirects, handle 401/403/429 and Retry-After, timeout/backoff. No provider requests on search/catalog/detail critical paths. Offline fixtures and local simulation may proceed without API access. No extra container or public endpoint.

After permitted live shadow evidence, compare held-out samples, validate cross-provider identity where necessary and measure incremental coverage with one-to-one mapping across all paths. No auto-approval from a partial payload. Before runtime integration require owner approval, regression/latency/resource gates, fail-open, cache revision invalidation, and pinned rollback. SH retains canonical IDs and Watch State, IMDb local snapshot supplies ratings. Stable v1.0.2 remains published; v1.0.3 candidate remains deployed.
