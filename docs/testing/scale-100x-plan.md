# AgentPictureFixer 100x Scale Acceptance Plan & Runbook

This document defines the tiered **10x / 50x / 100x** release-gate SLO matrix, internal Prometheus scrape topology, staging checklist, Scenario A–D load & chaos execution runbook, PromQL dashboard queries, and the standardized acceptance sign-off report template.

## 1. Tiered SLO Release-Gate Matrix (`10x` / `50x` / `100x`)

| Metric / Invariant | `10x` Tier | `50x` Tier | `100x` Tier (Release Gate) |
| :--- | :--- | :--- | :--- |
| Concurrent SSE Connections (Scenario A) | `500` | `2,500` | `>= 5,000` |
| Redis Pub/Sub Physical Conns / Node (`apf_redis_pubsub_connections`) | `<= 4` | `<= 4` | `<= 4` |
| Graceful Rolling Drain Time | `<= 15s` | `<= 15s` | `<= 15s` |
| Reconnect Read Avalanche Multiplier | `< 2.0x` (never `>= 5x`) | `< 2.0x` (never `>= 5x`) | `< 2.0x` (never `>= 5x`) |
| Nginx `worker_connections` / 502-504 Errors | `0` | `0` | `0` |
| Mixed API Throughput (Scenario B) | `200 QPS` | `1,000 QPS` | `>= 2,000 QPS` |
| Mixed API P99 Latency (`apf_http_request_duration_seconds`) | `< 150ms` | `< 150ms` | `< 150ms` |
| DB `PoolTimeoutError` Count (`apf_db_pool_timeout_total`) | `0` | `0` | `0` |
| PAT `last_used_at` DB Writes / PAT / 300s | `<= 1` | `<= 1` | `<= 1` |
| HTTP 5xx Error Rate (`apf_http_requests_total`) | `< 0.1%` | `< 0.1%` | `< 0.1%` |
| EventLoop Lag P99 (`apf_eventloop_lag_ms`) | `< 50ms` | `< 50ms` | `< 50ms` |
| Interactive `q:io_cloud` P95 Queue Wait under Batch Load (Scenario C) | `< 500ms` | `< 500ms` | `< 500ms` |
| Provider Circuit-Breaker Failover Time | `< 1.0s` | `< 1.0s` | `< 1.0s` |
| Container RSS Stability (30m soak, `apf_process_rss_bytes`) | Non-monotonic (`slope <= 0.5 MB/min`, `drift < 10%`) | Non-monotonic (`slope <= 0.5 MB/min`, `drift < 10%`) | Non-monotonic (`slope <= 0.5 MB/min`, `drift < 10%`) |
| Chaos Worker `SIGKILL` / OOM MTTR (Scenario D) | `< 45s` + `0` leaked quota | `< 45s` + `0` leaked quota | `< 45s` + `0` leaked quota |

All thresholds are machine-enforced by `scripts/loadtest/slo_gate.py` using `scripts/loadtest/config/tiers.json`.

## 2. Internal Prometheus Scrape Setup (`http://api:8000/metrics`)

Prometheus MUST scrape the FastAPI backend directly over the internal Docker/Kubernetes service network at `http://api:8000/metrics`, **bypassing public Nginx `location /`** (which serves the SPA `index.html` fallback and MUST NOT proxy `/metrics` to the public internet).

### Security & Environment Controls
- `METRICS_BEARER_TOKEN`: Optional shared secret verified in constant time via `hmac.compare_digest`.
- `METRICS_ALLOWED_CIDRS`: Comma-separated internal CIDRs (defaults to `127.0.0.1/32,::1/128,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`).
- `METRICS_TRUST_PROXY_HEADERS`: Defaults to `false` (ignores spoofed `X-Forwarded-For` headers unless explicitly set to `true` behind a trusted internal ingress).
- `PROMETHEUS_MULTIPROC_DIR`: Set to a shared tmpfs directory when running multi-worker Uvicorn so `MultiProcessCollector` aggregates counters/histograms across worker PIDs.
- `PGBOUNCER_ADMIN_DSN`: Optional internal PgBouncer admin DSN enabling fault-isolated `SHOW POOLS` polling.

### Example `prometheus.yml` Scrape Job

```yaml
scrape_configs:
  - job_name: "agent-picture-fixer-api"
    scrape_interval: 15s
    metrics_path: /metrics
    static_configs:
      - targets: ["api:8000"]
    authorization:
      type: Bearer
      credentials_file: /run/secrets/metrics_bearer_token
```

## 3. Staging Topology Checklist

Before running `10x`, `50x`, or `100x` live tiers, verify:

- [ ] **API Gateway**: Multiple Uvicorn workers behind Nginx (`worker_connections >= 16384`), `/api/health/live` and `/api/health/ready` returning `200`, and `/metrics` unreachable from public internet (`401`/`403`).
- [ ] **Database & PgBouncer**: PostgreSQL behind PgBouncer in Transaction Pooling mode (`DB_PGBOUNCER_MODE=true`, `statement_cache_size=0`), `PGBOUNCER_ADMIN_DSN` reachable internally.
- [ ] **Redis Split**: Separate Queue Redis (`REDIS_URL`) and Cache/PubSub Redis (`CACHE_REDIS_URL`), `SSE_PUBSUB_SHARDS <= 4`.
- [ ] **4-Queue ARQ Workers**: Independent worker pools running for `q:io_cloud`, `q:local_cv`, `q:batch_item`, and `q:control` with 30s heartbeat leases.
- [ ] **Object Storage**: S3/R2/RustFS presigned upload URLs active and direct client PUT verified.

## 4. Scenario A–D Execution Runbook

### Local / CI Dry-Run Validation (No Live Infrastructure Required)

```bash
python3 scripts/loadtest/run_suite.py --tier smoke --dry-run
python3 scripts/loadtest/slo_gate.py --self-test
```

### Unified Live Suite Orchestration (`run_suite.py`)

```bash
# Scenarios A–C + Prometheus before/after scrape + strict SLO gate (chaos skipped)
LOADTEST_JWT="$LOADTEST_JWT" METRICS_BEARER_TOKEN="$METRICS_TOKEN" HOT_PAT_POOL="$HOT_PATS" \
  python3 scripts/loadtest/run_suite.py \
  --tier 100x \
  --base-url https://staging.example.com \
  --metrics-url http://api:8000/metrics \
  --skip-chaos \
  --output-dir /tmp/loadtest-100x
```

### Scenario A: 5,000+ Concurrent SSE + Rolling-Restart Reconnect Storm

```bash
TIER=100x BASE_URL=https://staging.example.com METRICS_URL=http://api:8000/metrics \
  JWT_TOKEN="$LOADTEST_JWT" METRICS_BEARER_TOKEN="$METRICS_TOKEN" \
  SUMMARY_OUTPUT=/tmp/scenario_a.json \
  k6 run scripts/loadtest/scenario_a_sse_storm.js
```

### Scenario B: 2,000+ QPS Mixed Read / Sync Write / Hot-PAT / Presigned Upload

```bash
TIER=100x BASE_URL=https://staging.example.com \
  JWT_TOKEN="$LOADTEST_JWT" HOT_PAT_POOL="$HOT_PATS" \
  SUMMARY_OUTPUT=/tmp/scenario_b.json \
  k6 run scripts/loadtest/scenario_b_mixed_qps.js
```

### Scenario C: 50–100 req/s Async AI Tasks + 20-Image Batch Isolation & Failover

```bash
python3 scripts/loadtest/scenario_c_async_batch_mix.py \
  --tier 100x \
  --base-url https://staging.example.com \
  --metrics-url http://api:8000/metrics \
  --jwt-token "$LOADTEST_JWT" \
  --metrics-token "$METRICS_TOKEN" \
  --output /tmp/scenario_c.json
```

### Scenario D: Chaos Worker `SIGKILL` / OOM Recovery (`MTTR < 45s`)

**Chaos Safety Rules**:
1. `scenario_d_chaos_worker_kill.py` defaults to `--dry-run` whenever `--allow-chaos` is absent and MUST NEVER be run with `--allow-chaos` against production hosts.
2. Live chaos requires BOTH `--allow-chaos` AND an explicit target (`--target-pid <pid>` or `--docker-service <name>`).

```bash
# Safe dry-run simulation (default)
python3 scripts/loadtest/scenario_d_chaos_worker_kill.py --dry-run

# Staging live chaos test (explicit opt-in)
python3 scripts/loadtest/scenario_d_chaos_worker_kill.py \
  --allow-chaos \
  --docker-service apf-worker-io-cloud \
  --jwt-token "$LOADTEST_JWT" \
  --tool-run-status-url "https://staging.example.com/api/tool-runs/$RUN_ID" \
  --batch-status-url "https://staging.example.com/api/batch/$BATCH_ID" \
  --output /tmp/scenario_d.json
```

### Automated SLO Gate Evaluation

```bash
python3 scripts/loadtest/slo_gate.py \
  --tier 100x \
  --input /tmp/combined_run_artifact.json \
  --prom-before /tmp/prom_before.txt \
  --prom-after /tmp/prom_after.txt \
  --markdown-out /tmp/slo_report.md \
  --json-out /tmp/slo_verdict.json
```

## 5. Key Prometheus PromQL Dashboard Queries

```promql
# API P99 latency (seconds) — SLO < 0.15s
histogram_quantile(0.99, sum by (le) (rate(apf_http_request_duration_seconds_bucket[5m])))

# HTTP 5xx error rate (%) — SLO < 0.1%
100 * sum(rate(apf_http_requests_total{status_code=~"5.."}[5m])) / clamp_min(sum(rate(apf_http_requests_total[5m])), 1)

# EventLoop Lag P99 (ms) — SLO < 50ms
histogram_quantile(0.99, sum by (le, process_role) (rate(apf_eventloop_lag_ms_bucket[5m])))

# Redis Pub/Sub physical connections per node — Invariant <= 4
max by (node_id) (apf_redis_pubsub_connections)

# SQLAlchemy PoolTimeoutError increase — SLO == 0
sum(increase(apf_db_pool_timeout_total[15m]))

# Interactive q:io_cloud P95 queue wait (seconds) — SLO < 0.5s
histogram_quantile(0.95, sum by (le) (rate(apf_arq_queue_wait_seconds_bucket{queue="q:io_cloud"}[5m])))

# Provider circuit breaker OPEN state (1 = OPEN)
max by (provider) (apf_provider_circuit_breaker_state{state="OPEN"})

# Container RSS memory (MB) & pyvips cache (MB)
apf_process_rss_bytes / 1048576
apf_pyvips_cache_bytes / 1048576
```

## 6. 100x Acceptance Sign-Off Report Template

```markdown
# 100x Scale Acceptance Sign-Off Report

- **Release / Commit**: `<git-sha>`
- **Environment**: `staging-100x`
- **Target Tier**: `10x` / `50x` / `100x`
- **Execution Window (UTC)**: `YYYY-MM-DD HH:MM` -> `YYYY-MM-DD HH:MM`
- **Operator**: `<name>`
- **Overall SLO Gate Verdict**: `PASS` / `FAIL`

## SLO Gate Summary Table
<!-- Paste Markdown output from scripts/loadtest/slo_gate.py --markdown-out -->

## Scenario Observations
- **Scenario A (SSE Storm & Rolling Drain)**: `<notes>`
- **Scenario B (Mixed QPS & Hot-PAT)**: `<notes>`
- **Scenario C (Async AI + 20-Img Batch & CB Failover)**: `<notes>`
- **Scenario D (Chaos Worker SIGKILL & 30s Lease MTTR)**: `<notes>`

## Memory Soak & Anomaly Review
- **30-min RSS Slope (MB/min)**: `<value>` (Non-monotonic: `Yes` / `No`)
- **Slow Queries (`apf_db_slow_queries_total`)**: `<summary>`
- **Follow-up Action Items**: `<none or ticket links>`

## Sign-Off
- Backend Lead: ______________________ Date: __________
- SRE / Infra Lead: __________________ Date: __________
```
