# Tasks: Harden Release Readiness 4-Queue ARQ Heartbeat Verification

## 1. Implementation
- [x] 1.1 Update `scripts/release-readiness-check.py` to support `--worker-topology` (`auto` | `split` | `unified`, env `READINESS_WORKER_TOPOLOGY`), 4-queue split heartbeat validation (`q:io_cloud`, `q:local_cv`, `q:batch_item`, `q:control`), unified fallback (`arq:queue:health-check`), structured `CheckResult.details`, and hardened RESP parsing.
  - Verify: `cd backend && uv run ruff check . ../scripts/release-readiness-check.py && uv run pyright`
- [x] 1.2 Expand `backend/tests/test_release_readiness_script.py` with tests covering 4-queue all-present pass, partial 3/4 missing fail (anti-false-positive), unified fallback pass, all-missing fail, explicit `split`/`unified` modes + env var, RESP boundary/error handling, and URL-decoded password redaction.
  - Verify: `cd backend && uv run pytest tests/test_release_readiness_script.py -q`
- [x] 1.3 Author root `CHANGELOG.md` following Keep a Changelog format for `v0.1.0` (2026-12-13) grounded in verified repository features.
  - Verify: `test -s CHANGELOG.md && rg -n "## \[0\.1\.0\] - 2026-12-13" CHANGELOG.md`

## 2. Validation & Independent Review
- [x] 2.1 Validate OpenSpec change strictly.
  - Verify: `openspec validate harden-release-readiness-4queue --strict`
- [x] 2.2 Run independent read-only subagent review covering RESP boundaries, partial-queue false positives, secret redaction, and `CHANGELOG.md` factual accuracy, and fix all valid P0/P1 findings.
  - Verify: Subagent review completed with zero open P0/P1 findings and all quality gates green.
