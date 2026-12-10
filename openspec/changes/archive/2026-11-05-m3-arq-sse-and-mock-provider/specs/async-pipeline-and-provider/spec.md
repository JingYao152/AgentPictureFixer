## Purpose

Defines the asynchronous background processing pipeline using ARQ and Redis, the resilient SSE event streaming channel with snapshot recovery, and the pluggable BaseVisionProvider with zero-cost MockVisionProvider.

## ADDED Requirements

### Requirement: BaseVisionProvider Contract & MockVisionProvider Pipeline
The system SHALL define an abstract asynchronous `BaseVisionProvider` interface specifying visual AI operations (`generate_image`, `remove_background`, `decompose_layers`, `inpaint`, `relight`, `upscale`), and SHALL provide a default `MockVisionProvider` using `pyvips` that synthesizes resolution-accurate images, transparent alpha cutouts, grid coordinate markings, timestamps, and valid BlurHash strings in memory without invoking external paid APIs.

#### Scenario: Mock text-to-image synthesis
- **WHEN** `generate_image` is called with prompt text, aspect ratio, and count
- **THEN** `MockVisionProvider` MUST generate the requested number of high-quality image binaries with gradient fills and watermark text, along with matching image metadata and valid BlurHash strings.

#### Scenario: Mock background removal with alpha cutout
- **WHEN** `remove_background` is called with an image asset
- **THEN** `MockVisionProvider` MUST return an RGBA PNG with an elliptical center alpha cutout preserving foreground subject pixels and clearing background pixels to transparent zero.

### Requirement: ARQ Asynchronous Job Queue Execution
The backend SHALL execute long-running AI vision tasks using ARQ backed by Redis 7, assigning the `tool_runs.id` directly as the ARQ `job_id`. Each worker task MUST update the database execution record, track percentage progress from 0% to 100%, and publish real-time JSON event envelopes to the Redis Pub/Sub channel `session:{session_id}:events`.

#### Scenario: Enqueue job with straight-through job identity
- **WHEN** an asynchronous tool execution is requested
- **THEN** the system MUST persist a `ToolRun` record, enqueue the job in ARQ using `tool_run.id` as `job_id`, and immediately return HTTP 202 Accepted with the job identifier.

#### Scenario: Job failure handling and error emission
- **WHEN** an unhandled exception occurs during worker task execution
- **THEN** the worker MUST record status `failed` with the error trace on `ToolRun`, broadcast an `error` event via Redis Pub/Sub, and release connection resources.

### Requirement: Race-Free SSE Event Streaming & Snapshot Recovery
The system SHALL provide an SSE endpoint `GET /api/sessions/{session_id}/events`. When a client connects or reconnects, the endpoint MUST first subscribe to the Redis Pub/Sub channel before querying the PostgreSQL database for currently pending/running `tool_runs` snapshots, ensuring zero lost state transitions or progress messages.

#### Scenario: Connect and replay active tool runs
- **WHEN** a client initiates an EventSource connection to `/api/sessions/{session_id}/events`
- **THEN** the endpoint MUST subscribe to `session:{session_id}:events`, query any `running` or `queued` tool runs from the database, emit snapshot `progress` events, and then stream live events continuously.

#### Scenario: Live streaming progress updates
- **WHEN** an active worker updates job progress (e.g., 25%, 50%, 75%, 100%)
- **THEN** the SSE stream MUST forward each event formatted as `event: progress\ndata: {...}\n\n` with less than 100ms latency.

### Requirement: Session Candidate Generation API
The API SHALL provide `POST /api/sessions/{session_id}/generate` to trigger candidate image generation, saving generated assets with BlurHash in the database, appending their IDs to `session.candidate_asset_ids`, and emitting SSE completion events so clients can select a candidate image to initialize or swap the base layer.

#### Scenario: Generate 4 candidate images
- **WHEN** an authenticated user posts a prompt to `/api/sessions/{session_id}/generate`
- **THEN** the system MUST queue background generation of 4 images, stream progress to SSE, persist 4 `Asset` entities, and update session candidates.

#### Scenario: Select candidate image into canvas
- **WHEN** a client selects a generated candidate asset ID
- **THEN** the system MUST update the session's base layer asset and create a new Revision referencing the selected image.

### Requirement: Frontend SSE Subscription and Dynamic Island Status
The frontend SHALL maintain an active SSE subscription with automatic backoff reconnection, streaming live percentage progress to the bottom Dynamic Island AgentBar, and reflecting completed tool runs in the canvas state without manual page refresh.

#### Scenario: Streaming progress bar display
- **WHEN** an async tool run is active
- **THEN** the Dynamic Island AgentBar MUST display the active tool name, an animated shimmering progress bar, and percentage completion.

#### Scenario: Automatic reconnection recovery
- **WHEN** the browser tab loses network connectivity and reconnects
- **THEN** the `useSSE` hook MUST re-establish the EventSource connection and resynchronize task progress without user intervention.
