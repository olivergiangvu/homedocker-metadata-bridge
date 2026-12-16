# Identity resolver v1.1.0 — proposed Alpha scope (2026-12-16)

Status: research decision record, not runtime authorization. Accepted stable remains v1.0.2; v1.0.3 candidate d5725082abea7379e5f3a51553f21e7f951af478 passed the supplied live audits, not yet promoted.

## Evidence and limits

One Piece incremental probe 80a0a86257acb953b2df33a52ee84c9dfc2a6fa8: 249 unrated local cross-slot candidates; 147 strong external candidates of which 34 overlap with matching local IDs and 113 are incremental by SH slot. Total 362 potential additions, not accepted mappings. 354/355 external records found in the local index and absolute number agrees for those records; 193 date-only, 14 no unique candidate, one invalid or ambiguous external identity. Offset changes between ordinal 587 and 597 anchors; no offset-based acceptance. Frieren earlier POC: 28 same-slot Trakt title and IMDb ID candidates, three independently checked against TMDB (provider provenance may overlap); explicit-ID counterfactual recovered 28. No production mapping applied by probes.

## Architecture

1. Preserve current v1.0.3 engine and canonical SH IDs, native ratings, non-rating fields, episode order, playback and watch state ownership.
2. Local cross-layout resolver: build per-parent bounded indexes, propose unique explicit-ID or named-title evidence. Cross-slot title plus year is a candidate, not automatically proof. IMDb compact index omits unrelated unrated mappings; uniqueness in it does not prove uniqueness over all IMDb episodes. Use same generic-title rejection logic as current engine, consider specials and competing identities, and require additional corroboration or reviewed evidence for cross-slot acceptance. No arithmetic offsets.
3. Optional Trakt identity adapter, disabled until scope and policy reviewed. Public documented endpoints only, own app credentials, no OAuth/user data needed for the proposed public lookup. Demand-driven bounded asynchronous work, deduplicate per parent, use provider season layout rather than SH numbering. TMDB optional targeted verification; not mandatory per episode. Never put external I/O on search/catalog or metadata response critical path.
4. Unified proposal validator checks parent identity, one-to-one SH and IMDb episode ID assignments across all resolver paths (including previously enriched slots), conflicting explicit IDs, release date/year, episode eligibility, source provenance and evidence. Reject ambiguity, future, specials outside supported scope, duplicate assignments and date-only/ordinal-only matches. Do not claim Trakt/TMDB are independent sources.
5. Lookup verified episode ID in current local snapshot, validate parent, rating and votes >=20. Only modify rating and ratingSource. Use bounded cache with revision/fingerprint invalidation and no persistent external mappings until specifically reviewed. Fail open on errors and stale/changed identities. No schema changes to IMDb database in Alpha unless separately approved.
6. One existing container; retain current 28 MiB serialized payload budgets, no new container or external worker service. Bound queue, worker concurrency, memory and request budget; honor rate limit headers and circuit break authentication/access failures. Local-only mode must work independently.

## Qualification plan

Phase A: offline/shadow local resolver, no external requests. Synthetic positive/negative fixtures: identical titles, generic titles, missing unrated sibling, two SH slots claiming one IMDb ID, one SH slot claimed by competing IDs, explicit ID mismatch, wrong parent, future, no date, low votes, native rating, shifted numbering, reordered slots, specials, snapshot refresh. Separate observed candidate count from independently adjudicated identity accuracy. Include held-out non-anime series and anime beyond One Piece/Frieren. Benchmark cold and warm endpoint, large series resource usage, and failure behavior; existing core 474 ratings, generic 336 and anime sample regression unchanged. No live deployment before owner-approved implementation and CI.

Phase B: optional external resolver only after use-policy review, with local fallback and controlled demand-driven request budget. Test outage, 401/403, 429 Retry-After, malformed/oversize response, cancellation, stale cache, partial seasons, duplicate IDs and provider layout mismatch. No external data distribution or raw API passthrough. Document client tests independently.

## Provider policy gate

Trakt API Use Policy https://developer.trakt.tv/docs/api-use-policy permits app-feature caching and proportionate use, but restricts bulk harvesting, unauthorized redistribution, supplying data feeds to other services, credential proxying and prohibited copyright-infringing uses. The aggregator-to-client boundary requires a specific assessment; own credentials alone do not resolve it. Keep external adapter off until confirmed permitted. Review branding, privacy and deletion/retention; do not persist/distribute snapshots or credentials. https://developer.trakt.tv/docs/rate-limiting describes rate-limit headers and retries.
TMDB https://developer.themoviedb.org/docs/faq requires attribution for noncommercial API use, including About/Credits notice and approved logo; verify applicable caching terms before integration.
IMDb https://help.imdb.com/article/imdb/general-information/can-i-use-imdb-data-in-my-software/G5JTRESSHJBBHTGX restricts dataset use to individual personal noncommercial use under applicable terms. Keep local data for personal use only, no public dataset or public metadata redistribution; review access boundary of existing addon before wider distribution.

No production changes, no deployment or stable promotion authorized by this note.
