# loadtest-live-runner Specification

## Purpose
Defines the live orchestration mode, fail-closed preflight and chaos safety gates, and zero-leak secret handling of `scripts/loadtest/run_suite.py`.

## Requirements

### Requirement: Live Loadtest Suite Orchestration and Artifact Persistence
`scripts/loadtest/run_suite.py` SHALL support a live orchestration mode alongside `--dry-run`, scraping before/after Prometheus snapshots, executing selected Scenarios A–D, persisting per-scenario outputs plus `prom_before.txt`, `prom_after.txt`, `combined_artifact.json`, `slo_report.md`, and `slo_verdict.json`, and evaluating real metrics via `slo_gate.py` in strict mode (`0` on PASS, `1` on FAIL).

#### Scenario: Full live run passes strict SLO gate and persists all artifacts
- **WHEN** `run_suite.py` runs in live mode with valid `http`/`https` URLs, selected scenarios `a,b,c,d`, valid chaos opt-in, and all measured scenario and Prometheus delta metrics within tier SLO thresholds
- **THEN** the runner MUST write `prom_before.txt`, `prom_after.txt`, per-scenario JSON files, `combined_artifact.json`, `slo_report.md`, and `slo_verdict.json` to `--output-dir` and exit with code `0`

#### Scenario: Live run fails with exit code 1 when any SLO threshold is breached
- **WHEN** `run_suite.py` runs in live mode and any measured metric from scenarios or Prometheus deltas breaches a tier SLO threshold (or is missing under strict evaluation)
- **THEN** the runner MUST persist `slo_report.md` and `slo_verdict.json` with `verdict: "FAIL"` and exit with code `1`

#### Scenario: Dry-run mode remains 100% backward compatible with CI loadtest-gate
- **WHEN** `python3 scripts/loadtest/run_suite.py --tier smoke --dry-run` is executed without live URLs or `k6`
- **THEN** the runner MUST validate configs, ESM scripts, dry-run scenarios, and SLO gate fixtures and exit with code `0`

### Requirement: Fail-Closed Preflight and Chaos Safety Gate
`scripts/loadtest/run_suite.py` SHALL fail closed with exit code `2` before launching any workload when required URLs are missing, any URL uses a non-`http`/`https` scheme, `k6` is absent while `a` or `b` is selected, or Scenario `d` is selected without explicit `--allow-chaos` (with validated worker target and recovery status URL) or `--skip-chaos`. When `--skip-chaos` is set, the runner MUST record `chaos_skipped: true` without fabricating chaos metrics.

#### Scenario: Missing configuration or invalid URL scheme fails closed with exit code 2
- **WHEN** `run_suite.py` is invoked without `--dry-run` and either `--base-url`/`--metrics-url` is missing, a URL uses `file://` or `ftp://`, or `k6` is missing while `a` or `b` is selected
- **THEN** the runner MUST exit with code `2` before executing any scenario or HTTP request

#### Scenario: Scenario D chaos execution is blocked without explicit opt-in and valid target
- **WHEN** `d` is included in `--scenarios` and `--allow-chaos` is omitted without `--skip-chaos` (or `--allow-chaos` is given without a valid worker target and recovery status URL)
- **THEN** the runner MUST refuse execution with exit code `2` and MUST NOT dispatch `SIGKILL`

### Requirement: Environment-First Secret Injection and Zero Token Leakage
`scripts/loadtest/run_suite.py` SHALL prefer `LOADTEST_JWT`, `METRICS_BEARER_TOKEN`, and `HOT_PAT_POOL` environment variables, pass secrets to child processes via environment variables only, and redact all configured secrets from stdout, stderr, and persisted artifacts.

#### Scenario: Secrets are never leaked to child argv, console output, or persisted files
- **WHEN** `run_suite.py` executes with `LOADTEST_JWT`, `METRICS_BEARER_TOKEN`, and `HOT_PAT_POOL` set
- **THEN** none of those token values MUST appear in subprocess command-line arguments, stdout, stderr, or any file written inside `--output-dir`
