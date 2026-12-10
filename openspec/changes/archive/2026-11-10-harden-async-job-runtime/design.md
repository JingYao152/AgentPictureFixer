## Context

The API and worker run as single processes in development. The database pool uses SQLAlchemy defaults (5 + 10 overflow). SSE generators receive the request-scoped `AsyncSession`, and several endpoints call external services inside an open transaction. ARQ uses `job_timeout=300`, default retries, and the worker's retry path returns success for an already-running run. Only plan-bound runs have a recovery scan. Provider calls retry immediately and have no concurrency cap. See `proposal.md` for motivation.

## Goals / Non-Goals

**Goals:**
- A stream or slow external call never pins a database connection.
- Every standalone or plan-bound run reaches a terminal state.
- Long tasks cannot be killed by a deadline shorter than their own worst case.
- Cancellation is possible and late results cannot overwrite it.
- Provider pressure is bounded and retries are polite.

**Non-Goals:**
- Exactly-once provider execution.
- Multi-region queueing or autoscaling.
- Distributed tracing/metrics platform; only stable errors and logs.

## Decisions

### 1. SSE owns no request-scoped database session

The SSE route must not depend on `get_db_session`. Authentication uses a short-lived session dependency that loads the user and closes before the response starts. The generator opens `async_session_factory()` only to query the snapshot, closes it, then streams from Redis. This is the single highest-leverage fix: idle streams stop consuming pool slots.

### 2. Explicit pool configuration and fail-fast

Configure `pool_size`, `max_overflow`, and `pool_timeout` from settings (defaults sized for the deployment: 10 + 20, 5s timeout). Timeout maps to a stable `service.unavailable` error instead of an opaque 500. **Alternative:** a dedicated read replica for SSE — unnecessary at this scale.

### 3. Commit before external calls, fresh transaction after

For plan creation: load the session and canvas context, commit/close, call the LLM, then open a new transaction to persist the plan. For export: load document and asset bytes, close, render, stream. For segmentation: read the asset, close, call the provider, then persist. Sync CPU-heavy work (pyvips, blurhash, bcrypt) runs via `asyncio.to_thread`; async endpoints and workers both use this rule.

### 4. Per-tool deadlines, `max_tries=1`, and one watchdog for all runs

- ARQ `max_tries=1`; an interrupted attempt must not be retried automatically.
- Register per-function timeouts (ARQ `Function(timeout=...)`) sized to the handler's worst case. `outpaint_and_upscale` either gets a deadline covering both provider calls or is split into two runs. Global `job_timeout` is a backstop, not the primary budget.
- A periodic scan (existing recovery loop) covers all `ToolRun`s with `status in (queued, running)` and `started_at + deadline < now`, marks them `failed` with `job.timeout`, and advances any parent plan. Updates are conditional on the current status so duplicate scanners are harmless.
- The retry path checks an "already claimed/terminal" rule and never reports success without executing.

### 5. Cancellation is a terminal intent, not a process kill

Add owner-scoped `GET /api/tool-runs/{id}` and `POST /api/tool-runs/{id}/cancel`. A queued run becomes `cancelled` before execution. A running run becomes `cancelled` immediately in the database; the existing `_lock_running_run` guard rejects subsequent progress/result writes, so a late provider result is discarded. The provider call itself is not forcibly aborted. Plan cancellation uses the same run-level path and reports the settled status.

### 6. Provider retry, backoff, and quotas

Retry only retryable errors (429, timeout, transient 5xx) with `delay = min(cap, base * 2^attempt) + jitter`, honoring `Retry-After` when present, and a configured attempt limit. Add an `asyncio.Semaphore` per provider (and per user) held across the call. Per-user queue quota is enforced with a Postgres advisory transaction lock around count + insert, so concurrent submissions cannot overshoot.

### 7. Replay only actionable snapshots

Snapshot query becomes `queued`/`running` plus terminal runs updated within a short window (2 minutes). The client dedupes by `run_id` and terminal status; no completion/error UI is triggered twice.

## Risks / Trade-offs

- [Thread offload adds latency/overhead] → Only for known CPU-bound calls; measure export duration.
- [Cancelled-in-DB while provider still runs] → Cost is still incurred; documented. This is the pragmatic alternative to killing a remote HTTP call.
- [Watchdog duplicates across worker replicas] → Conditional status update; only one update wins.
- [Pool sizing too small for worker concurrency] → Expose settings and size pool ≥ API concurrency + worker `max_jobs` + headroom.
- [Quota advisory lock adds a brief serialization per user] → Only around enqueue, not execution.

## Migration Plan

1. Add settings with safe defaults; deploy backend without changing endpoints.
2. Enable per-function timeouts and `max_tries=1`; watch for failed runs that previously stuck.
3. Add tool-run endpoints and cancellation; update the frontend.
4. Increase pool size only after confirming Postgres connection limits.
5. Rollback is config-level except the new endpoints, which are additive.

## Open Questions

- Whether `outpaint_and_upscale` should become two runs is deferred to implementation measurement; both satisfy the deadline requirement.
