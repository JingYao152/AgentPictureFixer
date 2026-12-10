# Change Proposal: Scale Agent, VLM, and MCP Paths with Full Async Execution, Pooled Clients, and Event-Driven Concurrency

## Why

Source-level concurrency and latency auditing of the Agent planning, ReAct execution, VLM observation, post-execution verification, and MCP server paths identified five high-impact bottlenecks that cap throughput and destabilize the FastAPI event loop under concurrent load:

1. **Event-Loop Blocking Synchronous LLM/VLM Calls**: `clarify_instruction` (`backend/app/services/agent_svc.py:639`, `backend/app/agent/mode_router.py:511, 541`), `describe_canvas_with_vlm` (`backend/app/agent/react.py:431-436`, `backend/app/agent/planner.py:377, 421`), `plan_with_llm` (`backend/app/agent/planner.py:457, 494, 539, 549`), `plan_node` (`backend/app/agent/graph.py:240`), and `ground_region` (`backend/app/services/region_grounding.py:173, 196, 211`) execute synchronous `model.invoke(...)` calls directly on the async event loop, stalling unrelated API and SSE coroutines for seconds per request.
2. **Fragmented LLM Clients Without Pooled HTTP/2, Budgets, or Circuit Breaking**: `planner.py:333-371`, `mode_router.py:444-459`, `region_grounding.py:39-56`, and `verify_svc.py:412-434` independently instantiate `ChatOpenAI` via separate `@lru_cache` helpers without a shared `httpx.AsyncClient` HTTP/2 pool, consistent per-call timeouts, bounded retries, outer turn budgets, or sliding-window circuit breakers, risking connection exhaustion and cascading hangs when upstream providers degrade.
3. **Unprotected Concurrent Session Turns and Weak-Network Retries**: `POST /api/sessions/{session_id}/agent/turns` (`backend/app/api/agent.py:60-90`, `backend/app/services/agent_svc.py:412-443, 955-1297`) lacks both session-level mutual exclusion and `Idempotency-Key` deduplication, allowing overlapping turns on the same session to race on message ordering, duplicate plans, and double-bill upstream tokens.
4. **Redundant VLM, Rendering, and Database Amplification**:
   - ReAct recomputes `describe_canvas_with_vlm` and resends base64 thumbnails across iterations (`react.py:431-436, 616`), amplifying VLM RTTs up to 5x and base64 bandwidth up to 6x.
   - The `clarify` route invokes `observe_canvas` (`agent_svc.py:988, 1017-1034`) despite only needing a lightweight text layer summary.
   - `ground_region` base64-encodes full-resolution source images (`region_grounding.py:198-206`) without downsampling.
   - `vision_observe_svc.py` caches only `thumbnail_b64` (TTL 300s) and re-runs `pyvips` diagnostics and N+1 `db.get(Asset, ...)` queries (`vision_observe_svc.py:427-434, 628-634, 840-846, 927-982`).
   - `verify_svc.py` fetches `before_obs` and `after_obs` serially (`verify_svc.py:1626-1656`), repeatedly probes `with_structured_output` before falling back (`verify_svc.py:641-655, 748-757`), and lacks a tightened 30s total verification budget.
5. **MCP Server DB Connection Holding, Polling Storms, and Auth Overhead**: `backend/app/mcp/server.py` loads layer assets sequentially inside an open DB transaction (`352-364`), polls Postgres every 0.5s in `_wait_for_run` (`524-584`, generating ~200 QPS at 100 concurrent waiters), queries/writes Postgres on every HTTP request in `PatAuthASGI` (`1139-1142`), and disables DNS rebinding protection (`1072-1076`).

## What Changes

- **End-to-End Native Async LLM/VLM Execution**: Convert `plan_with_llm`, `describe_canvas_with_vlm`, `clarify_instruction`, `ground_region`, and `graph.py:plan_node` to native `async def` using `await model.ainvoke(...)` across all callers in `agent_svc.py`, `react.py`, and `graph.py`.
- **Unified `LLMClientFactory` (`backend/app/agent/llm_factory.py`)**: Centralize `ChatOpenAI` construction over a shared long-lived `httpx.AsyncClient(http2=True, limits=Limits(max_connections=200, max_keepalive_connections=50))`, cache clients by `(model, base_url, api_key_hash)`, enforce `httpx.Timeout(connect=5.0, read=25.0, write=10.0, pool=5.0)` and `max_retries=1`, apply an outer `asyncio.wait_for(..., timeout=45.0)` budget on `create_turn` / `run_react_loop`, and add a sliding-window circuit breaker (5 consecutive 5xx/Timeout failures open for 30s with fast degradation).
- **Session Concurrency Lock & `Idempotency-Key` Protection**: Guard `create_turn` with a Redis distributed lock `lock:agent_turn:{session_id}` (TTL 60s with automatic renewal; return HTTP 409 on contention) and support the `Idempotency-Key` header via Redis `SET NX EX 300` response caching in `api/agent.py` / `agent_svc.py`.
- **Eliminate VLM, Rendering, and Query Amplification**:
  - Initialize `vlm_desc` once per ReAct turn and store it in `ReactGraphState`.
  - Skip `observe_canvas` on the `clarify` branch, using a text-only layer summary.
  - Downsample images in `region_grounding` via `pyvips` to longest edge `<= 1024px` JPEG `Q=80` prior to base64 encoding.
  - Co-cache `ImageDiagnostics` with `thumbnail_b64` in Redis (TTL 1800s), batch `Asset` queries via `WHERE id IN (...)`, and add a short-TTL objective canvas description cache in `describe_canvas_with_vlm`.
  - Parallelize `before_obs` and `after_obs` via `asyncio.gather` in `verify_svc.py`, cache per-model `structured_output` support flags, and cap total verification execution at 30s.
- **MCP Server Decoupling, Event-Driven Wait, and Isolation Readiness**:
  - Refactor `_load_asset_bytes` to batch-query `storage_key`, `db.commit()` immediately to release the connection, and fetch storage bytes concurrently via `asyncio.gather` + `asyncio.Semaphore(8)`.
  - Replace `_wait_for_run`'s 0.5s DB polling loop with Redis Pub/Sub event wakeup on the session event channel.
  - Add a 60s Redis/memory cache and throttled `last_used_at` updates to `PatAuthASGI`, expose a standalone ASGI entrypoint for isolated deployment, and enable configurable `TransportSecuritySettings` DNS rebinding protection.

## Capabilities

### New Capabilities

None (all changes harden and scale existing capabilities without introducing new product surfaces or altering `LayerDocument` / `ToolSpec` contracts).

### Modified Capabilities

- `agent-execution-modes`: Native async LLM/VLM execution across `plan`, `react`, and `clarify` modes; unified `LLMClientFactory` with HTTP/2 pooling, per-call/turn timeouts, and circuit breaking; ReAct single-init `vlm_desc` caching; `clarify` text-only bypass; session-scoped Redis turn lock (409 on contention) and `Idempotency-Key` deduplication.
- `vlm-canvas-observation`: Co-cached `ImageDiagnostics` and `thumbnail_b64` in Redis (TTL 1800s), batched `Asset` SQL lookup eliminating N+1 queries, short-TTL objective VLM canvas description cache, and `pyvips` `<= 1024px` JPEG `Q=80` downsampling for async `region_grounding`.
- `agent-verify-loop`: Concurrent `before_obs`/`after_obs` observation via `asyncio.gather`, cached model `structured_output` capability flag eliminating repeated fallback failures, shared `LLMClientFactory` integration, and tightened 30s total verification timeout budget.
- `mcp-server-bridge`: Transaction-decoupled batched `_load_asset_bytes` with `Semaphore(8)` storage reads, Redis Pub/Sub event-driven `_wait_for_run` eliminating 0.5s DB polling, 60s cached PAT auth with throttled `last_used_at` updates, standalone ASGI entrypoint, and `TransportSecuritySettings` DNS rebinding protection.

## Impact

- **Wave & Parallel Worktree Boundary (Wave 1 — 100% parallel with Frontend, Worker, and DB worktrees)**:
  - **Exclusive file domain**: `backend/app/agent/**` (including new `backend/app/agent/llm_factory.py`), `backend/app/services/agent_svc.py`, `backend/app/services/vision_observe_svc.py`, `backend/app/services/verify_svc.py`, `backend/app/services/region_grounding.py`, `backend/app/api/agent.py`, `backend/app/mcp/server.py`, and corresponding tests under `backend/tests/`.
  - **Strict zero-touch boundary**: MUST NOT modify `backend/app/core/database.py`, `backend/app/models/**`, `backend/app/providers/**`, `backend/app/worker/worker.py`, or `nginx.conf`.
- **Contract Compatibility**: Preserves `LayerDocument`, `ToolSpec`, and `AgentTurnResponse` schemas; `Idempotency-Key` is an optional standard HTTP request header; HTTP `409` on concurrent session turn contention uses the existing `AppError` envelope.
