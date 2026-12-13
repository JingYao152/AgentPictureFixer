## Context

`scripts/loadtest/run_suite.py` is the unified CLI entrypoint for the 100x scale loadtest & chaos suite (`scenario_a_sse_storm.js`, `scenario_b_mixed_qps.js`, `scenario_c_async_batch_mix.py`, `scenario_d_chaos_worker_kill.py`, `lib/prom_client.py`, and `slo_gate.py`).

## Goals / Non-Goals

- **Goals**:
  - Orchestrate live staging runs across any selected subset of Scenarios A–D with before/after Prometheus `/metrics` scraping and strict `slo_gate.py` evaluation.
  - Enforce fail-closed safety gates (`rc=2`) before launching any load or chaos workload.
  - Prevent credential leakage in process argument lists, stdout/stderr, and persisted JSON/Markdown artifacts.
  - Verify all orchestration paths offline with deterministic mocked subprocesses and synthetic Prometheus exposition payloads.
- **Non-Goals**:
  - Modifying `LayerDocument`, `ToolSpec`, backend runtime code, CI workflows, or other scenario scripts unless a blocking contract defect is verified.
  - Running live `k6` or `SIGKILL` against real infrastructure during unit tests.

## Decisions

1. **Environment-First Secret Passing & Redaction**:
   - Read `LOADTEST_JWT`, `METRICS_BEARER_TOKEN`, and `HOT_PAT_POOL` from environment variables (with CLI flags accepted as fallback).
   - Pass secrets to child processes (`k6`, Scenario C, Scenario D) exclusively via subprocess `env` (`JWT_TOKEN`, `METRICS_BEARER_TOKEN`, `HOT_PAT_POOL`), never via CLI argv.
   - Scrub all configured secret values from any error output or persisted artifact metadata using a deterministic redactor.
2. **Fail-Closed Chaos & Preflight Guards**:
   - Require explicit `--base-url` (`BASE_URL`) and `--metrics-url` (`METRICS_URL`) validated against `http`/`https` via `lib.prom_client.validate_http_url`.
   - Require `k6` in `PATH` whenever `a` or `b` is selected.
   - When `d` is selected, require either `--allow-chaos` (paired with a validated `--chaos-docker-service` containing `worker` XOR `--chaos-target-pid > 1` not matching self/parent PID, plus at least one validated recovery status URL `--tool-run-status-url` or `--batch-status-url`) OR explicit `--skip-chaos` (recording `chaos_skipped: true` without fabricating `mttr_seconds` or `leaked_quota_slots`).
3. **Honest Metric Aggregation**:
   - Collect real outputs from each executed scenario and merge Prometheus snapshot deltas (`prom_before.txt` -> `prom_after.txt`), computing worst-case (`max`) across overlapping measurements (`error_rate_pct`, `api_p99_ms`, `redis_pubsub_connections`, `q_io_cloud_wait_p95_ms`) and RSS slope/drift from `apf_process_rss_bytes`.
   - Never fabricate default passing values for unmeasured or skipped metrics; delegate final `PASS`/`FAIL` determination to `slo_gate.evaluate_artifact(..., strict=True)`.
