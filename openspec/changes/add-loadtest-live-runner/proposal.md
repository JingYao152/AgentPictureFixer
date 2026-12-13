## Why

`scripts/loadtest/run_suite.py` currently only implements `--dry-run` validation and exits with code `2` whenever invoked without `--dry-run`. Operators running staging 10x / 50x / 100x acceptance tests must manually invoke Scenarios A–D, capture before/after Prometheus `/metrics` snapshots, merge per-scenario summaries, and feed them into `scripts/loadtest/slo_gate.py`. In addition, `run_suite.py` lacks an offline unit test suite verifying fail-closed preflight checks, chaos safety gates, secret redaction, and end-to-end SLO verdict aggregation.

## What Changes

- **Live Orchestration Mode in `scripts/loadtest/run_suite.py`**:
  - Preserve 100% backward compatibility for `--dry-run` used by CI `loadtest-gate`.
  - Add CLI and environment-variable configuration for live runs: `--base-url` (`BASE_URL`), `--metrics-url` (`METRICS_URL`), `--jwt-token` (`LOADTEST_JWT`, preferring env var and never passing secrets via child argv or logging/persisting tokens), `--metrics-token` (`METRICS_BEARER_TOKEN`), `--hot-pat-pool` (`HOT_PAT_POOL`), `--scenarios` (subset of `a,b,c,d`, default `a,b,c,d`), `--output-dir`, `--session-id`, `--fault-inject-url`, and Scenario D chaos flags (`--allow-chaos`, `--skip-chaos`, `--chaos-docker-service`, `--chaos-target-pid`, `--tool-run-status-url`, `--batch-status-url`, `--quota-status-url`).
  - Enforce fail-closed preflight checks (exit code `2`) for missing required URLs, invalid non-`http`/`https` URL schemes, missing `k6` binary when `a` or `b` is selected, and unsafe/unconfirmed Scenario D chaos invocations.
  - Capture `prom_before.txt` and `prom_after.txt`, execute selected scenarios, merge real scenario outputs and Prometheus snapshot deltas (including `db_pool_timeouts`, `error_rate_pct`, `eventloop_lag_p99_ms`, `redis_pubsub_connections`, `q_io_cloud_wait_p95_ms`, `api_p99_ms`, and RSS slope/drift) without fabricating passing metrics, persist `combined_artifact.json`, `slo_report.md`, and `slo_verdict.json`, and return `0` on SLO PASS or `1` on SLO FAIL.
- **Offline Unit Test Suite in `backend/tests/test_loadtest_run_suite.py`**:
  - Test `--dry-run` regression, fail-closed `rc=2` preflight checks (missing URLs, missing `k6`, invalid URL schemes), Scenario D chaos safety blocking and `--skip-chaos` behavior, full live orchestration PASS (`rc=0`) and SLO breach FAIL (`rc=1`), and zero-token-leakage assertions across stdout, stderr, and persisted artifacts.

## Capabilities

### New Capabilities
- `loadtest-live-runner`: Fail-closed live orchestration of Scenarios A–D with Prometheus snapshot diffing, strict SLO gate evaluation, secret redaction, and offline unit test verification.

## Impact

- **Contract compatibility**: Does **not** alter `LayerDocument`, `ToolSpec`, or backend API contracts; keeps `python3 scripts/loadtest/run_suite.py --tier smoke --dry-run` and `scripts/loadtest/slo_gate.py --self-test` 100% compatible with CI `loadtest-gate`.
- **Affected files**:
  - `scripts/loadtest/run_suite.py`
  - `backend/tests/test_loadtest_run_suite.py`
  - `openspec/changes/add-loadtest-live-runner/**`
