## 1. Database connections and streaming

- [x] 1.1 Add explicit `pool_size`, `max_overflow`, and `pool_timeout` settings to the database engine and map acquire timeout to a stable service-unavailable error; verify the engine is created with configured values and an exhaustion test fails fast.
- [x] 1.2 Remove the request-scoped database dependency from the SSE route, use a short-lived session for authentication and snapshot, and close it before streaming; verify with a test that opens more streams than the pool size while other database requests still succeed.
- [x] 1.3 Move LLM, provider, and renderer calls outside open transactions in plan creation, segmentation, and export; verify with tests that the connection is released before the external call (instrument the pool checkout count).
- [x] 1.4 Offload pyvips, blurhash, and bcrypt work to threads; verify a concurrent request is served while a large export or login hash is running.
- [x] 1.5 Add a pool-exhaustion regression test and document the recommended pool size relative to API concurrency and worker `max_jobs`.

## 2. Job lifecycle

- [x] 2.1 Set ARQ `max_tries=1`, configure per-tool/function timeouts sized to worst-case execution, and ensure a multi-call task either fits its deadline or is split; verify a timed-out run becomes `failed` and is not retried automatically.
- [x] 2.2 Extend the recovery/watchdog scan to all `ToolRun` records in `queued`/`running`, using a conditional status update so multiple worker replicas are safe; verify a killed worker leaves no permanently running run.
- [x] 2.3 Fix the retry path so an already-claimed or terminal run never reports success without executing; verify with a repeated-delivery test.
- [x] 2.4 Add owner-scoped `GET /api/tool-runs/{run_id}` and `POST /api/tool-runs/{run_id}/cancel`; verify queued cancellation prevents execution and running cancellation rejects later writes.
- [x] 2.5 Align plan cancellation with run cancellation and return the real resulting status instead of `running`; verify the API response and SSE event.
- [x] 2.6 Bound SSE snapshots to queued/running plus terminal runs updated within a short window; verify a reconnect does not replay old completions.
- [x] 2.7 Add tests for late provider results, terminal-state immutability, and cancellation races.

## 3. Provider pressure

- [x] 3.1 Implement exponential backoff with jitter, `Retry-After` handling, and a bounded attempt count for retryable provider errors; verify a 429 does not retry immediately and a non-retryable error does not retry.
- [x] 3.2 Add per-provider and per-user concurrency semaphores around provider calls; verify calls never exceed the configured limit.
- [x] 3.3 Enforce a per-user queued-run quota with an advisory transaction lock around count + insert; verify concurrent submissions cannot overshoot the limit.
- [x] 3.4 Add stable error codes `job.timeout`, `job.cancelled`, `job.not_found`, `job.queue_full`, and `provider.rate_limited` with structured params, and update frontend messages.

## 4. Frontend runtime states

- [x] 4.1 Consume `cancelled` and timeout terminal states in the AgentBar and stop showing progress; verify with component tests.
- [x] 4.2 Deduplicate replayed terminal events by run ID and terminal status; verify a reconnect does not show duplicate completion or error toasts.
- [x] 4.3 Add a cancel action for the active standalone run and reflect the server-confirmed status; verify against the cancel endpoint.

## 5. Verification

- [x] 5.1 Add a load test with at least 15 concurrent SSE connections and assert database-backed requests remain healthy.
- [x] 5.2 Add a worker-kill integration test that asserts the run becomes failed within the watchdog window and the plan advances.
- [x] 5.3 Add a long-task test covering the worst-case multi-provider tool and assert it completes or fails cleanly within its configured deadline.
- [x] 5.4 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`; verify all pass.
