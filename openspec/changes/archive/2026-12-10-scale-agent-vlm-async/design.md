# Design: Scale Agent, VLM, and MCP Paths (`scale-agent-vlm-async`)

## Context

`AgentPictureFixer` runs FastAPI on a single Python `asyncio` event loop per worker process, coordinating synchronous in-process `LayerDocument` edits (`<20ms`) with external LLM/VLM calls, `pyvips` rendering, Postgres (`asyncpg`), Redis 7, and an embedded Streamable HTTP MCP server.

Under concurrent multi-user load, five coupled bottlenecks degrade P99 latency and exhaust shared worker/DB capacity:
1. Synchronous `ChatOpenAI.invoke(...)` calls inside `async def` request and graph handlers block the entire event loop.
2. Each subsystem constructs its own `ChatOpenAI` instance via `@lru_cache` without shared HTTP/2 connection pooling, standardized timeouts, retry limits, turn-level budgets, or circuit breaking.
3. Concurrent `POST /api/sessions/{session_id}/agent/turns` calls on the same session can overlap, causing duplicate plans, out-of-order messages, and redundant LLM spend.
4. ReAct loops re-invoke VLM description and re-transmit base64 thumbnails per iteration; `clarify` triggers full canvas rendering; `region_grounding` encodes full-resolution images; `vision_observe_svc` re-runs `pyvips` diagnostics on thumbnail cache hits and executes N+1 `Asset` lookups; `verify_svc` fetches before/after observations sequentially and probes `with_structured_output` on every run.
5. `mcp/server.py` holds DB transactions open across storage I/O, polls Postgres every 0.5s in `_wait_for_run`, hits Postgres on every PAT-authenticated HTTP request, and disables DNS rebinding protection.

### Wave 1 Worktree Parallel Boundary & Zero-Conflict Contract

This change executes in **Wave 1** in parallel with three independent worktrees (Frontend, Worker/Provider, DB/Storage/Media). To guarantee merge-clean parallel execution:

- **Allowed exclusive files**:
  - `backend/app/agent/**` (new `llm_factory.py`; updates to `planner.py`, `mode_router.py`, `react.py`, `graph.py`)
  - `backend/app/services/agent_svc.py`
  - `backend/app/services/vision_observe_svc.py`
  - `backend/app/services/verify_svc.py`
  - `backend/app/services/region_grounding.py`
  - `backend/app/api/agent.py`
  - `backend/app/mcp/server.py`
  - Unit & integration tests under `backend/tests/` covering the above modules
- **Forbidden files (zero edits)**:
  - `backend/app/core/database.py`
  - `backend/app/models/**`
  - `backend/app/providers/**`
  - `backend/app/worker/worker.py`
  - `nginx.conf`
  - Any frontend files or Alembic migrations

All new configuration parameters (timeouts, circuit breaker thresholds, MCP allowed hosts) read from environment variables with safe defaults inside the owned modules (or existing `settings` attributes already present), avoiding cross-worktree edits to shared core config/DB/model files.

## Goals / Non-Goals

**Goals:**
- Eliminate all synchronous LLM/VLM `invoke()` calls on the `asyncio` event loop across Agent, VLM observation, grounding, and verification paths.
- Centralize all `ChatOpenAI` clients behind `LLMClientFactory` with shared HTTP/2 pooling, bounded timeouts/retries, outer turn/verify budgets, and sliding-window circuit breaking.
- Enforce per-session mutual exclusion and `Idempotency-Key` deduplication on `POST /api/sessions/{session_id}/agent/turns`.
- Eliminate redundant VLM calls, base64 re-sends, unnecessary `clarify` renders, full-res grounding uploads, N+1 `Asset` SQL queries, and serial verify observations.
- Decouple MCP DB transactions from storage I/O, replace `_wait_for_run` DB polling with Redis Pub/Sub wakeup, cache PAT auth with throttled `last_used_at` updates, and prepare standalone ASGI deployment with DNS rebinding protection.

**Non-Goals:**
- Changing `LayerDocument` schema, `ToolSpec` definitions, database tables, or Alembic migrations.
- Modifying ARQ worker job execution semantics (`backend/app/worker/worker.py`) or vision generation providers (`providers/`).
- Altering frontend UI components or SSE gateway proxy configuration (`nginx.conf`).

## Architectural Decisions

### 1. Native End-to-End Async LLM/VLM Execution

Convert every LLM/VLM entry point to native `async def` using `await model.ainvoke(...)`:
- `backend/app/agent/planner.py`:
  - `async def describe_canvas_with_vlm(...) -> str | None` using `await vlm.ainvoke([message])`.
  - `async def plan_with_llm(...) -> PlannerOutcome` awaiting `describe_canvas_with_vlm(...)` and `await planner.ainvoke(messages)`.
- `backend/app/agent/mode_router.py`:
  - `async def clarify_instruction(...) -> ClarificationResult` using `await active_model.ainvoke(messages)`.
- `backend/app/agent/graph.py`:
  - `async def plan_node(state: PlanGraphState) -> dict[str, Any]` awaiting `plan_with_llm(...)`, invoked via LangGraph's `await graph.ainvoke(...)`.
- `backend/app/services/agent_svc.py`:
  - `_run_clarify_turn` awaits `clarify_instruction(...)`.
  - Plan graph execution uses `await graph.ainvoke(...)`.
- `backend/app/agent/react.py`:
  - `reason_node` and initial observation preparation await `describe_canvas_with_vlm(...)` and `await active_model.ainvoke(...)`.
- `backend/app/services/region_grounding.py`:
  - `async def ground_region(image_data: bytes, prompt: str, invoke: AsyncGroundingInvoke | None = None) -> BBox | None` awaiting `model.ainvoke([message])` (supporting both async and legacy sync test callables via `inspect.isawaitable` for clean test migration).

**Rationale**: LangGraph natively supports `async def` nodes under `ainvoke`, and FastAPI endpoints are already `async def`. Native `ainvoke` with `httpx.AsyncClient` avoids thread-pool starvation that `asyncio.to_thread(model.invoke)` would still incur under high concurrency.

### 2. Unified `LLMClientFactory`, Budgets, and Circuit Breaker (`backend/app/agent/llm_factory.py`)

Create `backend/app/agent/llm_factory.py` as the single source of truth for all `ChatOpenAI` instances across `planner.py`, `mode_router.py`, `region_grounding.py`, and `verify_svc.py`:

- **Shared HTTP/2 Transport Pool & Lifespan Hooks**:
  - Module-managed singleton `httpx.AsyncClient(http2=importlib.util.find_spec("h2") is not None, limits=httpx.Limits(max_connections=200, max_keepalive_connections=50))` initialized lazily on the active event loop (prerequisite: install `httpx[http2]` in backend dependencies so `h2` is present in production; when `h2` is absent in minimal test environments, gracefully falls back to HTTP/1.1 instead of raising `ImportError`).
  - Explicitly expose `async def startup() -> None` (pre-warms the shared `httpx.AsyncClient` on process boot) and `async def shutdown() -> None` (delegates to `await close_llm_http_client()`) so Wave 2 `main.py` lifespan integration can wire them directly without signature drift.
  - Passed to `ChatOpenAI(..., http_async_client=shared_client)`.
- **Client Cache**:
  - Keyed by `(model_name, normalized_base_url, api_key_sha256_prefix, temperature, bound_tools_fingerprint)` where `api_key_hash = hashlib.sha256(api_key.encode()).hexdigest()[:16]` (never storing or logging raw API keys).
  - Replaces separate `@lru_cache` factories in `planner.py`, `mode_router.py`, `region_grounding.py`, and `verify_svc.py`, while preserving cache-clear helpers (`clear_llm_client_cache()`) for deterministic unit tests.
- **Standardized Timeouts & Retries**:
  - Every `ChatOpenAI` instance MUST be configured with:
    - `timeout=httpx.Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)`
    - `max_retries=1`
- **Outer Total-Budget Guards**:
  - Wrap `create_turn` execution and `run_react_loop` with `asyncio.wait_for(..., timeout=45.0)`. On `TimeoutError`, cleanly stop and return a structured fallback / `stop_reason="model_unavailable"` (preserving any already-committed ReAct revisions and never leaving an orphaned user message).
  - Wrap `verify_plan_job` / `verify_plan` end-to-end execution with `asyncio.wait_for(..., timeout=30.0)`. On `TimeoutError`, mark `plan.verify_status = "skipped"` while keeping `plan.status = "completed"`.
- **Sliding-Window Circuit Breaker**:
  - Per `(model_name, normalized_base_url)` breaker state machine (`CLOSED` -> `OPEN` -> `HALF_OPEN`):
    - **Failure criteria**: HTTP 5xx (`APIStatusError` with `status_code >= 500`), `TimeoutError`, `APITimeoutError`, `APIConnectionError`. (4xx client/validation errors do NOT trip the breaker.)
    - **Trip threshold**: `5` consecutive qualifying failures within the active window transition state to `OPEN`.
    - **Open cooldown**: `30.0s`. While `OPEN`, calls fail fast with `LLMCircuitOpenError` without issuing network I/O, triggering fast degradation (`_deterministic_clarification`, `PlannerOutcome(mode="unavailable")`, `verify_status="skipped"`, or `ground_region -> None`).
    - **Half-open recovery**: After `30.0s`, allow 1 probe call; success resets failure count and returns to `CLOSED`, failure re-opens for another `30.0s`.

#### Timeout & Resilience Budget Table

| Layer | Parameter | Value | Behavior on Breach |
|---|---|---|---|
| `httpx.AsyncClient` | `http2` | `importlib.util.find_spec("h2") is not None` (`httpx[http2]` prerequisite) | Multiplex concurrent LLM/VLM calls over HTTP/2 when `h2` is installed; safe HTTP/1.1 fallback otherwise |
| `httpx.Limits` | `max_connections` / `max_keepalive_connections` | `200` / `50` | Bounds sockets while supporting high concurrency |
| `ChatOpenAI` | `httpx.Timeout` | `connect=5.0s, read=25.0s, write=10.0s, pool=5.0s` | Raises `APITimeoutError` / `TimeoutError`, increments breaker |
| `ChatOpenAI` | `max_retries` | `1` | Avoids exponential retry storms during upstream stalls |
| `create_turn` / `run_react_loop` | `asyncio.wait_for` | `45.0s` | Graceful fallback/stop; preserves committed revisions |
| `verify_svc` | `asyncio.wait_for` | `30.0s` | Sets `verify_status="skipped"`; `plan.status` stays `"completed"` |
| Circuit Breaker | Consecutive 5xx/Timeout threshold / cooldown | `5` failures / `30.0s` | Fast-fail `LLMCircuitOpenError` -> deterministic degradation |

### 3. Session-Scoped Agent Concurrency Lock & `Idempotency-Key` Protection

#### Session Turn Lock (`lock:agent_turn:{session_id}`)
- Implemented as an async context manager in `backend/app/services/agent_svc.py` using the shared async Redis client (`get_redis_client()`).
- **Acquire**: `SET lock:agent_turn:{session_id} {owner_token} NX EX 60`.
  - If acquire fails, raise `AgentTurnConflictError` -> `backend/app/api/agent.py` returns HTTP `409 Conflict` with error code `agent.turn_in_progress` (MUST NOT reuse `session.execution_in_progress`, which belongs to DAG plan/tool execution) without mutating DB or creating messages/plans.
- **Auto-Renewal**: Spawn a background `asyncio.Task` every `20s` executing a Lua compare-and-expire script (`if GET key == token then EXPIRE key 60 else return 0 end`) so long multi-iteration turns up to 45s never lose the lock prematurely, and cancel the renewal task in `finally`.
- **Release**: Execute a Lua compare-and-delete script (`if GET key == token then DEL key else return 0 end`) in `finally` so a slow turn can never delete another turn's lock.
- **Redis Unavailability**: If Redis is unreachable in local/dev fallback, log a warning and degrade gracefully rather than hard-crashing single-instance dev runs (while enforcing strict lock behavior whenever Redis is available).

#### `Idempotency-Key` Header Deduplication (`idemp:agent_turn:{session_id}:{key_hash}`)
- `POST /api/sessions/{session_id}/agent/turns` (`backend/app/api/agent.py`) accepts optional `Idempotency-Key: str | None = Header(default=None, alias="Idempotency-Key")`, resolving the cache Redis handle via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`.
- Normalize and hash the key (`sha256(key.strip())[:32]`) scoped by `session_id` (preventing cross-session leakage).
- **Protocol**:
  1. Attempt `SET idemp:agent_turn:{session_id}:{key_hash} '{"state":"in_progress"}' NX EX 300`.
  2. If `NX` fails, `GET` the existing record:
     - If `state == "completed"`, deserialize and return the cached `AgentTurnResponse` immediately (skipping LLM execution, plan creation, and DB writes).
     - If `state == "in_progress"`, return HTTP `409 Conflict` with error code `agent.turn_in_progress` indicating the same idempotent turn is still running.
  3. On successful `create_turn(...)`, overwrite `idemp:agent_turn:{session_id}:{key_hash}` with `{"state": "completed", "payload": response.model_dump(mode="json")}` (`EX 300`).
  4. On unhandled failure before completion (or 422 validation error), `DEL` the `in_progress` marker so the client can safely retry.

### 4. Eliminating VLM, Rendering, and Query Amplification

#### 4.1 ReAct Single-Init `vlm_desc` in `ReactGraphState`
- Extend `ReactGraphState` (`backend/app/agent/react.py`) with `vlm_description: str | None` and `vlm_description_resolved: bool`.
- Before iteration 0 (or lazily once on iteration 0 inside `reason_node`), if `settings.planner_vision_enabled` and `observation.thumbnail_b64` are present and a separate `vlm_model` is configured, call `await describe_canvas_with_vlm(...)` **once** and persist the result in `ReactGraphState`.
- On iterations `>= 1`, reuse `state["vlm_description"]` directly without re-calling `describe_canvas_with_vlm`.
- When using a single multimodal `planner_model` (no separate `vlm_model`), attach the base64 `image_url` block **only** on iteration 0 (or when a new revision thumbnail is explicitly refreshed); subsequent iterations rely on the compact textual observation & tool result deltas, eliminating up to 6x base64 payload re-transmission.

#### 4.2 `clarify` Branch Text-Only Bypass
- In `backend/app/services/agent_svc.py:create_turn`, check `decision.resolved_mode == "clarify"` **before** calling `load_planner_canvas_context` / `observe_canvas`.
- For `clarify`, load only the current `LayerDocument` (lightweight JSONB read) and construct a pure-text layer summary via `build_canvas_context(...)`, skipping `observe_canvas`, storage I/O, and `pyvips` rendering entirely.

#### 4.3 `region_grounding` `pyvips` Downsampling
- In `backend/app/services/region_grounding.py`, add `_prepare_grounding_image_sync(image_data: bytes) -> tuple[bytes, str]` run via `await asyncio.to_thread(...)`:
  - Decode via `pyvips.Image.new_from_buffer(image_data, "")`.
  - If `max(width, height) > 1024`, compute `scale = 1024.0 / max(width, height)` and resize with `img.resize(scale)`.
  - Flatten alpha if needed and encode via `jpegsave_buffer(Q=80, strip=True)`.
  - Return `(jpeg_bytes, "image/jpeg")` for base64 encoding.
  - Because normalized bounding boxes `(x0, y0, x1, y1)` in `[0, 1]` are scale-invariant, aspect-preserving downsampling preserves coordinate fidelity while cutting payload size by 5x–15x.

#### 4.4 `vision_observe_svc` Co-Cached Diagnostics, Batched Assets & Objective VLM Cache
- **Co-Cached Diagnostics (`obs:thumb:{revision_id}:{mask_key}`, TTL `1800s`)**:
  - Resolve the large-cache Redis client via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()` so Wave 2 cache-pool separation is picked up automatically without modifying `queue_svc.py`.
  - Upgrade `_THUMB_CACHE_TTL_SECONDS` from `300` to `1800`.
  - Store `diagnostics` (`ImageDiagnostics.model_dump(mode="json")`) alongside `thumbnail_b64`, `width`, and `height` in the Redis JSON payload.
  - On cache hit with `diagnostics` present, return the complete `CanvasObservation` immediately—skipping all `Asset` DB queries, storage reads, and `pyvips` diagnostics computation. Maintain backward compatibility with legacy cache payloads lacking `diagnostics` by computing diagnostics on demand.
- **Batched `Asset` Query**:
  - Replace the per-ID `for asset_id in asset_ids: await db.get(Asset, asset_id)` loop in `_load_asset_bytes_by_id` with a single `select(Asset).where(Asset.id.in_(asset_ids))` query, filter ownership in Python, `await db.commit()` immediately if `commit_before_io=True`, and fetch storage bytes concurrently with `asyncio.gather` + `asyncio.Semaphore(8)`.
- **Objective VLM Canvas Description Cache**:
  - In `planner.py:describe_canvas_with_vlm`, prompt the VLM for an objective, prompt-independent visual summary of the canvas (subject, lighting, composition, visible text) and cache it in Redis (using `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`) under `obs:vlm_desc:{revision_id}:{mask_key}:{model_hash}` (or content SHA-256 hash when `revision_id` is absent) with TTL `600s`. Follow-up turns or retries on the same revision reuse the cached description without another VLM RTT.

#### 4.5 `verify_svc` Concurrent Observation, Structured-Output Flag Cache & 30s Budget
- **Concurrent `before_obs` & `after_obs`**:
  - Pre-load `before_doc` and `after_doc` in the initial DB read and `await db.commit()`.
  - Launch `observe_canvas` for `before_obs` and `after_obs` concurrently via `asyncio.gather(..., return_exceptions=True)` using independent short-lived DB sessions (from `async_session_factory()`) so two coroutines never share a single SQLAlchemy `AsyncSession`.
  - Short-circuit when `completed_rev_id == started_rev_id` to reuse `before_obs`.
- **Cached `structured_output` Capability Flag**:
  - Maintain a process-local cache `_STRUCTURED_OUTPUT_SUPPORT: dict[tuple[str, str], bool]` keyed by `(model_name, normalized_base_url)`.
  - If a model fails `with_structured_output(VerifyVerdict)` with a non-timeout schema/unsupported error, record `False` so subsequent verifications skip directly to plain JSON `ainvoke`, eliminating a wasted RTT on every verify call.
- **30s Verification Budget**:
  - Wrap the verification pipeline (`observe_canvas` + `evaluate_with_vlm`) in `asyncio.wait_for(..., timeout=30.0)` and align `_VERIFY_VLM_TIMEOUT_SECONDS` with `LLMClientFactory` (`read=25.0s`).

### 5. MCP Server Transaction Decoupling, Event-Driven Wakeup & Isolation Readiness (`backend/app/mcp/server.py`)

#### 5.1 Batched `_load_asset_bytes` with Immediate Commit & `Semaphore(8)`
- Collect all unique `(layer.asset_id, layer.mask_asset_id)` UUIDs from `document.layers`.
- Execute one batched query: `select(Asset.id, Asset.storage_key, Asset.user_id).where(Asset.id.in_(unique_ids))`.
- Immediately call `await db.commit()` to return the Postgres connection to the pool before any storage I/O.
- Fetch bytes concurrently via `asyncio.gather` guarded by `asyncio.Semaphore(8)`.

#### 5.2 Event-Driven `_wait_for_run` via Redis Pub/Sub
- Look up the owned `ToolRun` once (obtaining `run.session_id` and checking if already in `TERMINAL_RUN_STATUSES`). Commit and release the DB connection.
- Subscribe to the existing session Redis Pub/Sub channel `session:{session_id}:events` **before** performing a second quick DB check (eliminating the subscribe-vs-complete race window).
- Wait on `pubsub.get_message(ignore_subscribe_messages=True, timeout=...)` until the remaining deadline expires:
  - When an event matches `tool_run_id == str(run_id)` and `event_type in {"step_completed", "error", "cancelled"}` (or `status in TERMINAL_RUN_STATUSES`), perform one final DB read to return authoritative `ToolRun` fields (`status`, `progress`, `output_revision_id`, `result_data`, `error_code`, `error_message`, `timed_out=False`).
  - If Redis Pub/Sub is unavailable or disconnects mid-wait, fall back gracefully to a coarse backoff poll (e.g., `2.0s` interval) instead of 0.5s tight polling.
- Always `unsubscribe` and close the `pubsub` object in `finally`.

#### 5.3 `PatAuthASGI` 60s Auth Cache & Throttled `last_used_at`
- Compute `token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()` and resolve Redis via `getattr(queue_svc, "get_cache_redis_client", queue_svc.get_redis_client)()`.
- Unify the PAT cache namespace to `auth:pat:{token_hash}` and `auth:pat_touch:{token_hash}` (never `mcp:pat_*`) so Wave 2 PAT revocation in auth endpoints evicts MCP cache entries immediately without split-brain.
- Lookup order:
  1. Bounded in-process TTL cache (e.g., max 1024 entries, TTL `60s`, keyed by `token_hash`) -> hit returns `user_id` with zero Redis/DB I/O.
  2. Redis key `auth:pat:{token_hash}` (TTL `60s`) -> hit populates in-process cache and returns `user_id` with zero DB I/O.
  3. Cache miss -> open short-lived DB session, call `authenticate_token(db, raw_token)` (skipping `last_used_at` write if throttled), store `user_id` in Redis (`EX 60`) and in-process cache.
- **Throttled `last_used_at`**: Use `SET auth:pat_touch:{token_hash} 1 NX EX 300`; only update `last_used_at` in Postgres when `NX` succeeds (at most once every 5 minutes per active PAT).
- **Revocation note**: Shared `auth:pat:{token_hash}` enables immediate Redis eviction upon Wave 2 PAT revocation, while in-process cache entries expire within at most 60s; expose `invalidate_pat_cache(token_hash)` for same-process tests and revocation hooks.

#### 5.4 Standalone ASGI Entrypoint & DNS Rebinding Protection
- Provide `create_mcp_asgi_app(allowed_hosts: list[str] | None = None) -> ASGIApp` and export `mcp_standalone_app` in `backend/app/mcp/server.py` so MCP can be run in an isolated Uvicorn process (`uvicorn app.mcp.server:mcp_standalone_app`) without sharing the main API event loop.
- Configure `StreamableHTTPSessionManager` with `TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=...)`, resolving `allowed_hosts` from `MCP_ALLOWED_HOSTS` env var (defaulting to `["127.0.0.1:*", "localhost:*", "[::1]:*"]` plus any configured public host).

## Redis Key & Pub/Sub Contract

| Key / Channel | Type | TTL | Purpose | Fallback on Redis Error |
|---|---|---|---|---|
| `lock:agent_turn:{session_id}` | String (owner UUID) | `60s` (renewed every `20s`) | Session-level mutual exclusion for `create_turn` | Log warning, allow request in degraded single-node mode |
| `idemp:agent_turn:{session_id}:{key_hash}` | String (JSON state + response) | `300s` | `Idempotency-Key` deduplication for `POST /agent/turns` | Log warning, execute turn without caching |
| `obs:thumb:{revision_id}:{mask_key}` | String (JSON: `thumbnail_b64`, `width`, `height`, `diagnostics`) | `1800s` | Co-cached thumbnail and `ImageDiagnostics` | Re-render and compute diagnostics via `pyvips` |
| `obs:vlm_desc:{revision_or_hash}:{mask_key}:{model_hash}` | String (UTF-8 <=120 chars) | `600s` | Objective VLM canvas description cache | Call `vlm.ainvoke(...)` directly |
| `auth:pat:{token_hash}` | String (`user_id` UUID) | `60s` | Unified PAT -> `user_id` auth cache shared by `PatAuthASGI` and Wave 2 revocation | Fallback to in-process cache / Postgres `authenticate_token` |
| `auth:pat_touch:{token_hash}` | String (`"1"`) | `300s` | Unified throttle for `last_used_at` DB writes per PAT | Allow normal DB update on cache miss |
| `session:{session_id}:events` | Pub/Sub Channel | N/A | Event-driven wakeup for MCP `_wait_for_run` | Coarse 2.0s DB fallback poll until deadline |

## Risks / Trade-offs

- **PAT Cache Staleness (up to 60s)**: Revoking a PAT may remain valid on cached MCP HTTP requests for up to 60 seconds. Mitigation: 60s is acceptable for PAT revocation SLA and `invalidate_pat_cache` allows immediate eviction when called in-process.
- **SQLAlchemy `AsyncSession` Concurrency in `verify_svc`**: Passing the same `AsyncSession` into `asyncio.gather(observe_canvas(...), observe_canvas(...))` causes `InvalidRequestError: concurrent operations are not permitted`. Mitigation: open two independent short-lived sessions via `async_session_factory()` inside each concurrent observation task (and release the parent lock before gathering).
- **Async Signature Change in Tests**: Converting `plan_with_llm`, `describe_canvas_with_vlm`, `clarify_instruction`, `ground_region`, and `plan_node` to `async def` requires updating unit tests and mock runnables to `await` / `ainvoke`. Mitigation: update all corresponding tests in `backend/tests/` within the same Wave 1 branch and verify via `uv run pytest` + `uv run pyright`.
- **Circuit Breaker False Trips**: Misclassifying 4xx validation/auth errors as upstream outages could unnecessarily open the breaker. Mitigation: trip only on HTTP 5xx, `TimeoutError`, `APITimeoutError`, and `APIConnectionError`.

## Open Questions

None. All contracts, Redis keys, timeouts, and Wave 1 file boundaries are fully specified and self-contained.
