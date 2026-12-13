# Proposal: Harden Release Readiness 4-Queue ARQ Heartbeat Verification

## Why

`scripts/release-readiness-check.py` previously hardcoded `EXISTS arq:queue:health-check` inside `probe_redis_arq_heartbeat()`. Under the current 4-queue production Compose topology (`CloudIOWorkerSettings`, `LocalCVWorkerSettings`, `BatchItemWorkerSettings`, `ControlWorkerSettings`), ARQ writes per-queue heartbeat keys (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`), causing `--redis-url` release readiness checks against Compose/Staging environments to fail with false negatives.

## What Changes

- Add `--worker-topology` (`auto` | `split` | `unified`, default `auto`, env `READINESS_WORKER_TOPOLOGY`) to `scripts/release-readiness-check.py` while keeping zero third-party dependencies and existing secret redaction intact.
- In `split` mode, require all 4 split heartbeat keys (`q:io_cloud:health-check`, `q:local_cv:health-check`, `q:batch_item:health-check`, `q:control:health-check`) to exist and explicitly report any missing queue names.
- In `unified` mode, check `arq:queue:health-check`.
- In `auto` mode, probe the 4 split keys first; if any split key exists, enforce full 4-queue completeness (preventing partial-liveness false positives), otherwise fall back to `arq:queue:health-check`.
- Record detected topology and per-queue heartbeat status in `CheckResult.details`, and harden RESP line parsing against split `\r\n` chunks and non-binary error replies.
- Expand unit tests in `backend/tests/test_release_readiness_script.py` to cover all topologies, partial-queue failure, unified fallback, protocol errors, and credential redaction.
- Add root `CHANGELOG.md` documenting the `v0.1.0` initial open-source release.

## Impact

- Affected code: `scripts/release-readiness-check.py`, `backend/tests/test_release_readiness_script.py`, `CHANGELOG.md`.
- Affected specs: `openspec/specs/deployment/spec.md` (delta under `openspec/changes/harden-release-readiness-4queue/specs/deployment/spec.md`).
- No breaking changes to existing CLI flags or `LayerDocument` / `ToolSpec` contracts.
