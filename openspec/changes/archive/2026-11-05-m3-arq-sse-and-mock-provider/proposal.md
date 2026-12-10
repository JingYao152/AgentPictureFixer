## Why

Asynchronous AI vision operations (such as text-to-image generation, background removal, SAM-2 segmentation, and inpainting) require 1 to 15 seconds of execution time, which causes connection timeouts and resource exhaustion if handled via synchronous HTTP request-response cycles. Implementing an asynchronous task execution engine with ARQ and Redis Pub/Sub coupled with a resilient FastAPI SSE streaming channel ("subscribe-first, then read snapshot") ensures reliable progress tracking and automatic reconnect recovery, while a pluggable `MockVisionProvider` enables end-to-end development and automated testing with zero cloud API costs.

## What Changes

- **Vision Provider Abstraction & Mock Provider**: Define the abstract `BaseVisionProvider` interface for vision AI tasks and implement `MockVisionProvider` using `pyvips` to synthesize high-quality test images (procedural grids, timestamps, alpha cutouts) and compute BlurHash placeholders in memory without external API costs.
- **ARQ Worker & Straight-Through Job Pipeline**: Configure ARQ background worker tasks (`backend/app/worker/`) where `tool_runs.id == ARQ job_id`, updating execution status and streaming granular percentage progress to Redis Pub/Sub channels (`session:{session_id}:events`).
- **FastAPI SSE Event Stream**: Implement `GET /api/sessions/{session_id}/events` implementing the strict "subscribe to Redis channel first, then query database snapshots for running tool runs" pattern to guarantee zero lost progress events across reconnections.
- **Async Execution Trigger APIs**: Implement `POST /api/sessions/{session_id}/generate` (text-to-image mock generation returning candidate assets) and `POST /api/sessions/{session_id}/execute-tool` to enqueue background AI jobs.
- **Frontend Real-Time Progress & Candidate Picker**: Provide a React SSE subscriber hook (`useSSE`), animated streaming progress bar in the bottom dock, and candidate image selection drawer entering the canvas.

## Capabilities

### New Capabilities

- `async-pipeline-and-provider`: Defines the asynchronous background processing pipeline using ARQ and Redis, the SSE event streaming protocol with race-free snapshot recovery, and the pluggable `BaseVisionProvider` contract with zero-cost `MockVisionProvider`.

### Modified Capabilities

*(None)*

## Impact

- **Backend Architecture**: Introduces `backend/app/providers/` (BaseVisionProvider, MockVisionProvider), `backend/app/worker/` (ARQ worker settings and task functions), and `backend/app/api/events.py` (FastAPI SSE streaming).
- **Infrastructure**: Requires Redis 7 instance (already configured in `docker-compose.yml`) for ARQ message queue and Pub/Sub broadcasting.
- **OpenAPI & Frontend**: Generates updated TypeScript SDK for event payload types and new async trigger routes.
