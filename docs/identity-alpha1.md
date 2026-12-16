# v1.1.0 Alpha 1 — Local identity shadow qualification

Base: qualified v1.0.3 candidate d5725082abea7379e5f3a51553f21e7f951af478 (live acceptance passed; not a stable release). Research evidence and architecture: research branch document at 74e6c618b3110ba92d4442b2b859731ca266470f, research/identity-resolver-alpha-scope.md. This beta branch does not promote v1.0.3 or modify main.

## Scope

identity_shadow.py proposes local cross-layout identities without touching the response, existing engine, database schema, Docker image, configuration, or watch-state. The pure proposal function checks canonical parent and video IDs, positive unique slots, released date/year, explicit ID consistency, qualified rating and minimum 20 votes, IMDb row and slot uniqueness, and conservative competing claims across all videos including previously rated and special slots. No arithmetic offsets, generic-title matching, fuzzy title matching, network resolver, persistent mapping cache, or rating writes. Unique named title plus year is explicitly review-only: the compact IMDb index does not represent every unrated episode. Existing ratings cannot always be traced to an IMDb ID, so conservative reservations are not proof of global bijection across provider datasets. Even explicit-ID proposals remain shadow results.

Memory/complexity: bounded parent query and video list (20,000 each), capped title length, linear-size claim/index structures, no preloaded full database. The audit reads the local addon and existing immutable SQLite. It does not benchmark the request path, and local GET requests can warm existing caches or trigger normal upstream fetching. The probe returns aggregate counts and at most three examples per series, with no credentials, cache export or score writes.

## Run on existing HomeDocker v1.0.3

After CI for the final pinned beta commit, fetch identity_shadow.py at that exact commit to a temporary host file; validate the active runtime revision equals the qualified candidate; execute it via stdin of the existing container with python3 -B -. Do not deploy an additional container. Check at least eight available series including One Piece, unchanged snapshot and metadata in-memory, no duplicate proposed video/IMDb IDs, and review each sample. Report skips explicitly. Match timings are shadow-only and do not establish production performance.

## Gate to Alpha 2

Independent positive and negative evidence, cross-provider provenance, global ambiguity handling, verified one-to-one mapping beyond local snapshot, no rating or watch-state regression, performance and failure-path checks. External adapter remains disabled and unimplemented until policy clearance; no Trakt/TMDB credentials required. Before an integrated runtime build, approve the evidence policy and use a dedicated qualified release branch with updated pinned deployment hashes, CI and rollback. Existing stable tag remains immutable. No automatic stable promotion.

## Alpha 1 live audit (2026-12-16) and Alpha 1b optimization

Owner-supplied audit on baseline d5725082abea7379e5f3a51553f21e7f951af478 with shadow commit 28fb393bd11083c0fdfa4fdd7579d8eee3f21e48: 13/13 series, 290 review-only cross-slot candidates (One Piece 249, Demon Slayer 28, Naruto Shippuden 13), 754 existing ratings preserved, no explicit-ID candidates. Matching wall time One Piece 738.17 ms, Naruto 713.62 ms; audit 12.517 s. Post-audit memory 33.95 MiB, no OOM/restart, same ready IMDb snapshot. These are not production-path or peak-memory measurements. Independent evidence still required before applying any title-year proposal.

Alpha 1b reuses normalized title keys and parsed identity facts within one proposal run; no cross-request cache, no changed validation rules. The optional audit(reference=...) repeats reference and optimized matching four times each on identical local inputs, alternating order. All proposal records and counters must match exactly on 13/13 series; reports medians and whole diagnostic process peak RSS. No external identity requests, production changes or rating writes. The local metadata endpoint may exercise normal upstream/cache behavior. A/B equality establishes behavioral equivalence on the sample, not identity correctness or production latency. Optimize further only if measurements justify it.
