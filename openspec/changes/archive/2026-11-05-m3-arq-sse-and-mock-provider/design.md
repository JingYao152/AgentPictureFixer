## Context

AI vision operations such as text-to-image generation, background removal, SAM-2 segmentation, and inpainting require 1 to 15 seconds of GPU execution time. Milestone 1 locked the data models (including `execution_plans` and `tool_runs`), while Milestone 2 completed the client-side 60FPS workspace. Milestone 3 implements the asynchronous execution spine: connecting FastAPI to ARQ (Redis 7), establishing live progress push via Redis Pub/Sub and Server-Sent Events (SSE), and providing an offline `MockVisionProvider` using `pyvips` for zero-cost end-to-end verification.

## Goals / Non-Goals

**Goals:**
- Define the `BaseVisionProvider` abstraction and implement a high-fidelity `MockVisionProvider` with `pyvips` that generates images, alpha masks, timestamps, and BlurHash codes in memory.
- Configure the ARQ worker (`backend/app/worker/`) with straight-through job identity (`tool_runs.id == ARQ job_id`), updating PostgreSQL task status and publishing real-time percentage progress (0%~100%) to Redis channel `session:{session_id}:events`.
- Implement `GET /api/sessions/{session_id}/events` using the race-free "subscribe Redis first, then query database snapshots" pattern.
- Implement session candidate generation API `POST /api/sessions/{session_id}/generate` and async tool trigger API `POST /api/sessions/{session_id}/execute-tool`.
- Implement frontend `useSSE` hook with auto-reconnection and the Apple HIG AgentBar progress indicator in the bottom floating dock.

**Non-Goals:**
- Production cloud model APIs (FLUX.1, Seedream, BiRefNet on GPU) — deferred to Milestone 5.
- LangGraph multi-step DAG planner and validation graph — deferred to Milestone 4.

## Decisions

### 1. Straight-Through Job Identity (`tool_runs.id == ARQ job_id`)
- **Decision**: Use the `UUID` of the `ToolRun` entity directly as the ARQ `job_id` string when enqueuing background tasks.
- **Rationale**: Eliminates task-to-job mapping lookup tables and secondary indices. Any API route or worker receiving a `job_id` immediately knows the primary key of the `ToolRun` row in PostgreSQL.
- **Alternatives considered**:
  - *Internal ARQ auto-generated IDs with foreign key lookup*: Rejected due to unnecessary database roundtrips and synchronization latency.

### 2. Race-Free SSE Event Streaming ("Subscribe First, Query Snapshot Second")
- **Decision**: In `GET /api/sessions/{session_id}/events`, the SSE handler MUST:
  1. Open a Redis Pub/Sub subscription to `session:{session_id}:events`.
  2. Query PostgreSQL for all `ToolRun` records belonging to `session_id` with `status IN ('queued', 'running')`.
  3. Yield initial snapshot events for these in-flight tasks.
  4. Stream real-time messages from the Redis Pub/Sub subscription.
- **Rationale**: If an SSE connection queries the database first and then subscribes to Redis, any progress update emitted between the database query and the channel subscription is permanently dropped. Reversing the order eliminates this race condition.
- **Alternatives considered**:
  - *Polling Redis list or DB*: Rejected due to database connection churn and non-instantaneous updates.

### 3. Zero-Cost MockVisionProvider using pyvips
- **Decision**: Implement `MockVisionProvider` inheriting from `BaseVisionProvider`. For `generate_image`, it uses `pyvips` to render a gradient canvas with watermark text and grid lines, creates an `Asset` entity, computes BlurHash, and sleeps with realistic intervals (e.g. 1.5s total) while updating progress: 25% -> 50% -> 75% -> 100%. For `remove_background`, it cuts a central elliptical alpha hole to simulate foreground subject isolation.
- **Rationale**: Allows comprehensive testing of asynchronous queues, progress bars, reconnections, and candidate image pickers without incurring external cloud API fees or requiring GPU hardware.

### 4. SSE Event Envelope Schema
- **Decision**: All messages published to Redis and forwarded to SSE share a unified JSON structure:
  ```json
  {
    "event_type": "progress" | "step_completed" | "plan_completed" | "error",
    "session_id": "uuid",
    "tool_run_id": "uuid",
    "tool_name": "string",
    "progress": 0,
    "status": "running" | "succeeded" | "failed",
    "data": {}
  }
  ```

## Risks / Trade-offs

- **[Risk] Redis Pub/Sub Connection Leaks on Sudden Client Disconnect**: Abruptly closing browser tabs could leave Redis pubsub listeners dangling.
  - *Mitigation*: Implement the SSE generator with an explicit `try ... finally:` block that always executes `await pubsub.unsubscribe()` and `await pubsub.close()`.
- **[Risk] Event Resynchronization Duplication**: Reading DB snapshot after subscribing to Redis could emit a progress event twice (once from snapshot, once from live stream).
  - *Mitigation*: The frontend tracks `tool_run_id` and ignores events with `progress <= currentProgress`.
