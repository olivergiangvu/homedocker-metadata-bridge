# Metadata Bridge v0.4.6 — production hotfix qualification

**Status (2026-12-14): deployed hotfix revision documented; not a separately published stable release.** The reviewed base stable tag remains `v0.4.0-stable`. Manifest and health still report `0.4.0` and must not be used alone to identify the hotfix. The Git blob of `bridge.py` at audit time is `7382d9f7ea75f8baa2f688f7dccc9c147ec9fc5e` (a source-file fingerprint, not an image digest or commit SHA).

## Live audit observation (2026-12-14)

The operator's Docker snapshot confirms the existing Metadata Bridge is healthy and has zero restarts. Its configured image is `python:3.12-alpine`; this base image ID does not identify the Bridge Python application or bind-mounted source revision. The earlier v0.4.6 deployment record remains the last known application revision until a live application source fingerprint is checked. No container was restarted or changed by the audit.

## Cumulative changes since base stable

- 0.4.1/0.4.2: search hotfixes and caching; see CHANGELOG for exact scope.
- 0.4.3: configuration-only internal upstream routing; retain the existing SH/SH2 profile identities and keep their URLs private.
- 0.4.4: 1 CPU quota; 128 MiB RAM and 64 PID limits retained.
- 0.4.5: immutable catalog-validation index with original fallback and cache lifecycle preserved.
- 0.4.6: HTTP listen backlog 32, not a worker-count change.

## Recorded evidence

Build, restart, health and live socket backlog checks passed. 198 catalog descriptors and 10 search catalogs were preserved. In 24 warm ten-catalog batches, all 240 responses matched their initial payloads; overall median 133 ms, maximum 540 ms, 20/24 below 200 ms. Maximum warm TCP connect time 10.9 ms. This is not a controlled backlog A/B comparison or proof of client end-to-end latency improvement. See [CHANGELOG](../CHANGELOG.md) for detailed benchmark boundaries.

## Stable publication gates still open

- Verify deployed container source fingerprint, immutable image identity, effective CPU/memory/PID limits and health against the reviewed revision.
- Run complete CI and remote-client regression for People Search, full catalogs, SH/SH2 hybrid metadata, Anime and Asian/HK coverage, ClearLogo, playback and SH-owned Watch State.
- Reconcile runtime version metadata with the intended release version and validate the exact tagged source/build; account for local configuration separately.
- Record the backup and rollback procedure for the existing service, without exposing private manifests, tokens, API keys or environment files.

No AIOStreams fork, upstream replacement, new container, tracker writer, or automatic deployment is authorized by this document. Existing working installations should not be recreated merely to match a version label. Publish a new stable tag/release only after the qualification gates pass.

[Base release and rollback guidance](RELEASE_v0.4.0.md) · [Changelog](../CHANGELOG.md)
