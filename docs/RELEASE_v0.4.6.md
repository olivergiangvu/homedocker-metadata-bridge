# Metadata Bridge v0.4.6 — production hotfix qualification

**Status (2026-12-14): owner-accepted hotfix promoted and published as [v0.4.6 Stable](https://github.com/olivergiangvu/homedocker-metadata-bridge/releases/tag/v0.4.6); this document retains the qualification history.** The previous stable tag `v0.4.0-stable` is retained. Manifest and health still report `0.4.0` and must not be used alone to identify the hotfix. The Git blob of `bridge.py` at audit time is `7382d9f7ea75f8baa2f688f7dccc9c147ec9fc5e` (a source-file fingerprint, not an image digest or commit SHA).

## Live audit observation (2026-12-14)

The operator's Docker snapshot confirms the existing Metadata Bridge is healthy and has zero restarts. Its configured image is `python:3.12-alpine`; this base image ID does not identify the Bridge Python application or bind-mounted source revision. The operator subsequently supplied SHA-256 `0a60008e9352e0a9f7f1ec7be92f1c2995ccd685fe5d8a24d36cc46d04fae077` for the running `/app/bridge.py`; an independently calculated SHA-256 of the GitHub main `bridge.py` matched exactly. Both `bridge.py` and `overrides.json` are read-only bind mounts. This verifies the application source file, not the full Compose configuration, overrides, effective runtime settings or client regression. No container was restarted or changed by the audit.

## Cumulative changes since base stable

- 0.4.1/0.4.2: search hotfixes and caching; see CHANGELOG for exact scope.
- 0.4.3: configuration-only internal upstream routing; retain the existing SH/SH2 profile identities and keep their URLs private.
- 0.4.4: 1 CPU quota; 128 MiB RAM and 64 PID limits retained.
- 0.4.5: immutable catalog-validation index with original fallback and cache lifecycle preserved.
- 0.4.6: HTTP listen backlog 32, not a worker-count change.

## Recorded evidence

Build, restart, health and live socket backlog checks passed. 198 catalog descriptors and 10 search catalogs were preserved. In 24 warm ten-catalog batches, all 240 responses matched their initial payloads; overall median 133 ms, maximum 540 ms, 20/24 below 200 ms. Maximum warm TCP connect time 10.9 ms. This is not a controlled backlog A/B comparison or proof of client end-to-end latency improvement. See [CHANGELOG](../CHANGELOG.md) for detailed benchmark boundaries.

## Owner acceptance and publication gates

On 2026-12-14 the operator explicitly accepted all currently running HomeDocker and Mac builds as sufficiently tested for stable promotion. The candidate changes only the manifest/health version to 0.4.6 and matching test assertions. No new client tests were independently run by this audit.


- [x] Deployed `bridge.py` source SHA-256 matches GitHub main; base image identity and healthy status were captured.
- [x] Effective resource limits match reviewed Compose: NanoCPUs=1000000000, memory=134217728 bytes, PIDs=64.
- [ ] Verify remaining deployment configuration and required overrides without exposing private values.
- Owner acceptance covers the running build; require candidate CI and preserve People Search, full catalogs, SH/SH2 hybrid metadata, Anime and Asian/HK coverage, ClearLogo, playback and SH-owned Watch State.
- Reconcile runtime version metadata with the intended release version and validate the exact tagged source/build; account for local configuration separately.
- Record the backup and rollback procedure for the existing service, without exposing private manifests, tokens, API keys or environment files.

No AIOStreams fork, upstream replacement, new container, tracker writer, or automatic deployment is authorized by this document. Existing working installations should not be recreated merely to match a version label. Stable source was published after owner acceptance and candidate CI. Deployment of the version-label change is a separate controlled operation.

[Base release and rollback guidance](RELEASE_v0.4.0.md) · [Changelog](../CHANGELOG.md)
