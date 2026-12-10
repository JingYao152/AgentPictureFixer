# async-pipeline-and-provider Specification

## Purpose

Defines the asynchronous background processing pipeline using ARQ and Redis, the resilient SSE event streaming channel with snapshot recovery, and the pluggable BaseVisionProvider with zero-cost MockVisionProvider.

## Requirements

### Requirement: BaseVisionProvider Contract & MockVisionProvider Pipeline
The system SHALL define an abstract asynchronous `BaseVisionProvider` interface specifying visual AI operations (`generate_image`, `remove_background`, `segment`, `decompose_layers`, `ocr`, `inpaint`, `relight`, `upscale`). Each provider SHALL declare the set of operations it can serve. A provider that declares an operation MUST execute it against a real upstream service; a provider MUST NOT silently delegate a declared operation to the mock implementation. The system SHALL retain a `MockVisionProvider` using `pyvips` that synthesizes resolution-accurate images, transparent alpha cutouts, grid coordinate markings, timestamps, and valid BlurHash strings in memory without invoking external paid APIs, and the mock SHALL be used only when explicitly selected for development or when every real provider for the requested operation fails. The mock OCR operation SHALL return an empty text-box list and MUST NOT fabricate text.

#### Scenario: Mock text-to-image synthesis
- **WHEN** `generate_image` is called with prompt text, aspect ratio, and count in mock mode
- **THEN** `MockVisionProvider` MUST generate the requested number of high-quality image binaries with gradient fills and watermark text, along with matching image metadata and valid BlurHash strings.

#### Scenario: Mock background removal with alpha cutout
- **WHEN** `remove_background` is called with an image asset in mock mode
- **THEN** `MockVisionProvider` MUST return an RGBA PNG with an elliptical center alpha cutout preserving foreground subject pixels and clearing background pixels to transparent zero.

#### Scenario: Mock OCR does not fabricate text
- **WHEN** `ocr` is called in mock mode
- **THEN** `MockVisionProvider` MUST return an empty text-box list and MUST NOT invent text or coordinates.

#### Scenario: Declared operation executes against a real upstream
- **WHEN** a provider declares `remove_background` and is selected for that task
- **THEN** it MUST call its upstream service and MUST NOT return a mock-synthesized result.

#### Scenario: Mock is an explicit fallback
- **WHEN** every real provider for a task fails or no real provider is configured
- **THEN** the system MUST use the mock provider and report a safe fallback reason.

### Requirement: ARQ Asynchronous Job Queue Execution
The backend SHALL execute long-running AI vision tasks using ARQ backed by Redis 7, assigning the `tool_runs.id` directly as the ARQ `job_id`. Each worker task MUST update the database execution record, track percentage progress from 0% to 100%, and publish real-time JSON event envelopes to the Redis Pub/Sub channel `session:{session_id}:events`.

The worker job dispatcher SHALL implement execution handlers for all registered asynchronous vision tools:
- `generate_image`: Text-to-image synthesis saving candidate assets or new base layers.
- `remove_background`: Isolate foreground subject with transparent alpha cutout and persist as new layer revision.
- `decompose_layers`: Semantic multi-object decomposition into isolated foreground/background layers.
- `select_region_by_prompt`: Text-guided segmentation producing a mask asset and committing the active selection for the current revision without a new revision.
- `extract_object_to_layer`: Cut the selected region from a source layer into a new object layer and remove that region from the source layer in the same new revision; repeated extraction with the same source and mask returns the existing layer.
- `erase_selection` and `replace_selection`: Inpainting using selection masks, persisting the result as a feathered masked `object` patch layer inheriting the target layer's transform and initialized with color-matched `ColorAdjustments`.
- `replace_background`: Foreground cutout followed by generation of a new background from the prompt and compositing; the target layer becomes the cutout and a new background layer is inserted at the bottom.
- `outpaint_and_upscale`: Target-dimension canvas expansion, prompt-guided infill of the new border region, and optional upscaling; the final canvas is the target size multiplied by the scale, preserving existing foreground and text layers shifted by the expansion offset and scaled proportionally.

Any registered asynchronous tool without an explicit handler MUST fail with a stable error instead of completing successfully.

On tool completion, the worker MUST write output image binaries to `StorageService`, register new `Asset` records, construct and persist a new `Revision` with the modified `LayerDocument` (except selection-only tools), update the session's `current_revision_id`, and emit a `step_completed` event via Redis Pub/Sub.

#### Scenario: Enqueue job with straight-through job identity
- **WHEN** an asynchronous tool execution is requested
- **THEN** the system MUST persist a `ToolRun` record, enqueue the job in ARQ using `tool_run.id` as `job_id`, and immediately return HTTP 202 Accepted with the job identifier.

#### Scenario: Asynchronous background removal execution and revision commit
- **WHEN** worker processes a `remove_background` job on an active layer
- **THEN** it MUST invoke provider's `remove_background`, persist the cutout asset, commit a new `Revision` mounting the new layer, and broadcast progress to 100%.

#### Scenario: Job failure handling and error emission
- **WHEN** an unhandled exception occurs during worker task execution
- **THEN** the worker MUST record status `failed` with the error trace on `ToolRun`, broadcast an `error` event via Redis Pub/Sub, and release connection resources.

#### Scenario: Prompt-guided selection completes without a revision
- **WHEN** the worker processes `select_region_by_prompt`
- **THEN** it MUST save the mask asset, commit the selection for the current revision, and MUST NOT change the session's current revision.

#### Scenario: Inpaint creates a feathered color-matched patch layer
- **WHEN** the worker processes `erase_selection` or `replace_selection`
- **THEN** it MUST preserve the source layer, append a masked `object` patch layer with feathered `mask_asset_id` and non-destructive color-match adjustments, and commit a new revision.

#### Scenario: Background replacement composes foreground and generated background
- **WHEN** the worker processes `replace_background`
- **THEN** it MUST cut out the foreground, generate a new background from the prompt, composite them into a new revision, and record provider provenance for both operations.

#### Scenario: Outpaint honors target dimensions
- **WHEN** the worker processes `outpaint_and_upscale` with target width and height on a multi-layer document
- **THEN** the final canvas MUST equal the target dimensions multiplied by the requested scale, the new border region MUST be filled by inpainting rather than left blank, and existing subject/text layers MUST remain preserved with shifted and scaled coordinates.

#### Scenario: Unhandled asynchronous tool fails
- **WHEN** the worker receives an asynchronous tool with no handler
- **THEN** the run MUST fail with a stable error and MUST NOT emit a success event.

### Requirement: Race-Free SSE Event Streaming & Snapshot Recovery
The system SHALL provide an SSE endpoint `GET /api/sessions/{session_id}/events`. When a client connects or reconnects, the endpoint MUST first subscribe to the Redis Pub/Sub channel before querying the PostgreSQL database for currently pending/running `tool_runs` snapshots, ensuring zero lost state transitions or progress messages.

#### Scenario: Connect and replay active tool runs
- **WHEN** a client initiates an EventSource connection to `/api/sessions/{session_id}/events`
- **THEN** the endpoint MUST subscribe to `session:{session_id}:events`, query any `running` or `queued` tool runs from the database, emit snapshot `progress` events, and then stream live events continuously.

#### Scenario: Live streaming progress updates
- **WHEN** an active worker updates job progress (e.g., 25%, 50%, 75%, 100%)
- **THEN** the SSE stream MUST forward each event formatted as `event: progress\ndata: {...}\n\n` with less than 100ms latency.

### Requirement: Session Candidate Generation API
The API SHALL provide `POST /api/sessions/{session_id}/generate` to trigger candidate image generation, saving generated assets with BlurHash in the database, appending their IDs to `session.candidate_asset_ids`, and emitting SSE completion events so clients can select a candidate image via `POST /api/sessions/{session_id}/select-candidate` either to replace the base canvas (`mode="replace"`, default) or insert as a new top raster layer (`mode="insert_layer"`).

#### Scenario: Generate 4 candidate images
- **WHEN** an authenticated user posts a prompt to `/api/sessions/{session_id}/generate`
- **THEN** the system MUST queue background generation of 4 images, stream progress to SSE, persist 4 `Asset` entities, and update session candidates.

#### Scenario: Select candidate image into canvas
- **WHEN** a client selects a generated candidate asset ID with default `mode="replace"`
- **THEN** the system MUST update the session's base layer asset and create a new Revision referencing the selected image.

#### Scenario: Insert candidate image as a new layer
- **WHEN** a client selects a generated candidate asset ID with `mode="insert_layer"`
- **THEN** the system MUST append a new raster layer referencing the candidate asset above existing layers and create a new Revision without discarding existing layers.

### Requirement: Frontend SSE Subscription and Dynamic Island Status
The frontend SHALL maintain an active SSE subscription with automatic backoff reconnection, streaming live percentage progress to the bottom Dynamic Island AgentBar, and reflecting completed tool runs in the canvas state without manual page refresh.

#### Scenario: Streaming progress bar display
- **WHEN** an async tool run is active
- **THEN** the Dynamic Island AgentBar MUST display the active tool name, an animated shimmering progress bar, and percentage completion.

#### Scenario: Automatic reconnection recovery
- **WHEN** the browser tab loses network connectivity and reconnects
- **THEN** the `useSSE` hook MUST re-establish the EventSource connection and resynchronize task progress without user intervention.

### Requirement: Editor generation uses the active session
The editor SHALL submit nonempty prompts to the active authenticated session's generation endpoint, show actual task status and display persisted generated assets as candidates.

#### Scenario: Submit a prompt
- **WHEN** a user submits a prompt in an active session
- **THEN** the editor MUST enqueue generation for that session and show real task progress and resulting candidate assets.

#### Scenario: Task failure
- **WHEN** session creation, generation submission or the background task fails
- **THEN** the editor MUST show an actionable error and allow retry without presenting fabricated candidates.

#### Scenario: Select a candidate
- **WHEN** the user selects a generated candidate
- **THEN** the editor MUST apply the actual candidate to the session canvas and persist the selection.

### Requirement: Plan Continuation from Worker Completion
When an ARQ tool run belongs to an execution plan, the worker SHALL advance its parent plan after the run reaches a terminal state: update the matching step by `run_id`, persist the result or failure, dispatch any newly ready steps (synchronous steps in-process, asynchronous steps through ARQ), and settle the plan only when no step remains open. The worker MUST broadcast a `plan_updated` event carrying the plan id, plan status, and per-step statuses in addition to the existing `step_completed` or `error` event. If the plan cannot be found, the worker MUST still finish the tool run and emit its existing tool-level events without failing the job.

#### Scenario: Async step completion advances the plan
- **WHEN** a worker finishes an asynchronous step whose `ToolRun.plan_id` is set
- **THEN** the worker MUST mark that step `succeeded` with its `run_id`, dispatch newly ready dependent steps, and broadcast a `plan_updated` event.

#### Scenario: Async step failure fails the plan branch
- **WHEN** an asynchronous step raises an error and its plan exists
- **THEN** the worker MUST mark the step and plan `failed`, leave dependent steps pending, and broadcast both the `error` and `plan_updated` events.

#### Scenario: Final async step settles the plan
- **WHEN** the last open step of a plan finishes successfully in the worker
- **THEN** the worker MUST settle the plan to `completed` and include that status in the `plan_updated` event.

#### Scenario: Orphaned run stays safe
- **WHEN** a worker completes a tool run whose parent plan no longer exists
- **THEN** the worker MUST complete the run and emit the existing tool-level event without raising a plan error.

### Requirement: Durable Plan Dispatch Recovery
The system SHALL persist a unique logical ToolRun and step association before attempting delivery, and SHALL periodically reconcile confirmed active plans, their ToolRuns, and active BatchJobs under a Redis leader lock (`SET lock:recover_plans NX EX 55`) with `LIMIT 200` bounds. Queue delivery MAY repeat with the same run id, but claimed or terminal runs MUST NOT restart. Interrupted attempts MUST expire via missing 30s heartbeat lease or hard deadline without repeating external calls, and late results MUST NOT overwrite terminal state.

#### Scenario: Process exits before enqueue
- **WHEN** a process exits after committing a queued ToolRun but before delivering it to ARQ
- **THEN** reconciliation MUST enqueue that same run and MUST NOT create a second logical ToolRun.

#### Scenario: Worker completion is not propagated
- **WHEN** a worker commits its terminal ToolRun status but exits before advancing its plan
- **THEN** reconciliation MUST apply the run status and advance eligible dependent steps.

#### Scenario: Plan advancement is interrupted
- **WHEN** a confirmed plan or an updated step is persisted but the process exits before dispatching a ready dependent step
- **THEN** reconciliation MUST advance the plan without repeating completed steps.

#### Scenario: Interrupted worker attempt
- **WHEN** a worker attempt either loses its 30-second Redis heartbeat lease past the grace window or exceeds its configured execution deadline without reaching a terminal state
- **THEN** the run MUST become visibly failed via CAS update and the plan MUST permit an explicit retry without accepting a late result from that attempt. Expiry does not assert that the external provider call has stopped.

### Requirement: Task-level execution guarantees
For every asynchronous visual task, the worker SHALL record which provider produced the result, map upstream progress into the existing 0–100% progress channel, apply a configured timeout and bounded retry policy, and surface a stable error code when the task fails. A task failure MUST NOT be reported as success.

The per-tool deadline SHALL be large enough to cover the selected provider's worst-case retry budget: `timeout × (max_retries + 1)` plus retry backoff plus local processing headroom. A deadline that can expire before the provider finishes its final permitted attempt is a configuration defect and MUST be rejected by a configuration test.

#### Scenario: Provider provenance is recorded
- **WHEN** an asynchronous visual task completes
- **THEN** the tool run MUST record the provider and model that produced the result without exposing credentials.

#### Scenario: Upstream timeout
- **WHEN** a provider call exceeds the configured timeout
- **THEN** the task MUST fail with a timeout error code and the plan MUST follow its existing failure path.

#### Scenario: No silent mock success
- **WHEN** a real provider is configured for a task but the call fails and mock fallback is disabled
- **THEN** the task MUST fail rather than return a mock result.

#### Scenario: Progress reflects upstream stages
- **WHEN** a provider reports intermediate stages for a task
- **THEN** the worker MUST publish monotonically non-decreasing progress values between 0 and 100.

#### Scenario: Retry budget fits before the deadline
- **WHEN** a selection-editing task is configured with a provider timeout and retry count
- **THEN** the task's configured deadline MUST exceed the full retry budget plus backoff and local processing, so a transient upstream timeout can still complete or fail cleanly within the deadline.

#### Scenario: A transient timeout is not reported as a job deadline
- **WHEN** a provider's first attempt times out and its retry succeeds within the full retry budget
- **THEN** the task MUST complete successfully rather than fail with a job deadline error.

### Requirement: Prompt-guided and point-guided segmentation

The segmentation contract SHALL accept an optional text prompt together with zero or more positive and negative click points. A provider that supports prompt-guided segmentation MUST use the prompt to isolate the described region; a provider that does not support prompts MUST reject a prompt-only request with a safe error so the task router can try the next provider. Segmented masks MUST be returned as 8-bit alpha PNG at the source image resolution.

A mask whose alpha channel contains no non-zero pixel represents no selected region. The system MUST NOT treat such a mask as a valid selection: it MUST fail with the stable `selection.empty` error before committing the selection or calling a downstream provider. It MUST NOT convert an empty mask into a full-image selection.

#### Scenario: Prompt-guided mask

- **WHEN** segmentation is requested with a text prompt and no points
- **THEN** the provider MUST return a mask isolating the described region at source resolution.

#### Scenario: Points and prompt combined

- **WHEN** segmentation is requested with both points and a prompt
- **THEN** the provider MUST use both hints in the same request.

#### Scenario: Prompt unsupported

- **WHEN** the selected provider cannot honor a prompt
- **THEN** the request MUST fail with a safe error and MUST NOT return a placeholder mask.

#### Scenario: Mask normalization

- **WHEN** an upstream returns a mask in any supported format
- **THEN** the system MUST normalize it to an 8-bit alpha PNG matching the source dimensions.

#### Scenario: Empty mask is rejected

- **WHEN** a segmentation provider returns a mask whose alpha is zero at every pixel
- **THEN** the selection step MUST fail with `selection.empty` and MUST NOT commit the selection or enqueue the downstream edit.

### Requirement: Mask consumers read the alpha channel

Every component that consumes a selection mask for compositing or provider input SHALL interpret the mask through its alpha channel, not its RGB luminance. A mask encoded as white RGB with a sparse alpha channel MUST affect only the pixels where alpha is non-zero. A mask consumer MUST NOT interpret an all-zero alpha mask as "select the whole image".

#### Scenario: Alpha-encoded mask limits the composited region

- **WHEN** an inpaint provider returns a replacement image and the mask has non-zero alpha only inside a small rectangle
- **THEN** the composited output MUST keep the original pixels outside that rectangle unchanged.

#### Scenario: Empty alpha mask leaves the image unchanged

- **WHEN** the mask alpha is zero at every pixel
- **THEN** the composited output MUST equal the original image and the task MUST NOT report a successful edit.

#### Scenario: RGB white does not select the image

- **WHEN** the mask has white RGB values and an alpha channel that selects only part of the image
- **THEN** the consumer MUST use the alpha channel and MUST NOT replace the entire image.

### Requirement: Composed layer decomposition

The `decompose_layers` operation SHALL return both a subject cutout and a repaired background image at the source resolution. A provider that implements decomposition by composition MUST execute each component operation against its real upstreams and MUST NOT return mock-synthesized layers. The repaired background MUST NOT retain opaque pixels covered by the subject mask.

#### Scenario: Subject and background are returned

- **WHEN** decomposition is requested for an image
- **THEN** the result MUST contain both `subject` and `background` image byte payloads.

#### Scenario: Background repair removes the subject

- **WHEN** the subject cutout covers a region of the source image
- **THEN** the returned background MUST fill that region from surrounding pixels rather than leave the subject visible.

#### Scenario: Composition failure fails the task

- **WHEN** either the cutout or the background repair fails
- **THEN** the decomposition MUST fail rather than return a partial or mock result.

### Requirement: Background repair blends the subject boundary

The repaired background produced by layer decomposition SHALL cover the subject region and SHALL NOT leave opaque subject pixels, dark holes, or hard seams at the subject boundary. When the subject mask is dilated or feathered for repair, the returned subject cutout and background MUST remain registered to the same source coordinates.

#### Scenario: No dark hole remains around the subject

- **WHEN** decomposition removes a subject from a textured background
- **THEN** the returned background MUST fill the subject footprint with surrounding content and MUST NOT expose a black or near-black void at the boundary.

#### Scenario: Subject and background stay aligned

- **WHEN** the repair mask is dilated before inpainting
- **THEN** the returned subject and background MUST use the original source dimensions and the same coordinate origin.

### Requirement: Worker completion respects newer revisions

A worker or synchronous plan step that produces a new document SHALL commit it only when the session still matches the revision from which the task was derived. On a mismatch, the worker MUST NOT overwrite the session document, MUST mark the run failed with a stable revision-conflict error, and MUST keep the produced asset recorded so the user can retry. A completed run whose revision was applied MUST emit an event that causes the editor to reconcile the document.

#### Scenario: Completion applies to the expected base

- **WHEN** a worker finishes and the session is still at the revision the task started from
- **THEN** the worker MUST persist the new revision, update the session, and emit the completion event

#### Scenario: Completion conflicts with a newer edit

- **WHEN** a worker finishes and the session has advanced past the task's base revision
- **THEN** the worker MUST fail the run with a revision-conflict error, MUST leave the session document unchanged, and MUST keep the produced asset available for retry

#### Scenario: Completion event triggers reconciliation

- **WHEN** the editor receives a completion event for a revision it has not loaded
- **THEN** the editor MUST fetch and reconcile the session document as defined by the canvas external-revision contract

### Requirement: Generation honors the requested aspect ratio

The generation request's `aspect_ratio` SHALL determine the requested image dimensions when explicit width and height are absent. The provider request, the persisted candidate assets, the candidate display, and the session canvas after selection MUST agree on the resulting dimensions within rounding. An unsupported ratio MUST be rejected with a stable validation error rather than silently ignored.

#### Scenario: 16:9 generation produces 16:9 candidates

- **WHEN** a user requests generation with `aspect_ratio` 16:9 and no explicit dimensions
- **THEN** the worker MUST request 16:9 dimensions from the provider, persist candidates at that ratio, and selecting one MUST set a canvas of the same ratio

#### Scenario: Explicit dimensions take precedence

- **WHEN** a request supplies both `aspect_ratio` and explicit width and height
- **THEN** the explicit dimensions MUST be used and the resulting assets MUST match them

#### Scenario: Unsupported ratio is rejected

- **WHEN** a request supplies an aspect ratio outside the supported set
- **THEN** the system MUST reject the request before enqueueing work

### Requirement: Layer decomposition preserves unrelated layers

`decompose_layers` SHALL replace only the source layer it decomposes. Existing text layers and previously extracted object layers MUST be preserved. The repaired background MUST fill the region covered by the subject rather than leave a transparent hole.

#### Scenario: Text layer survives decomposition

- **WHEN** a document with a text layer is decomposed
- **THEN** the text layer MUST remain in the new revision

#### Scenario: Extracted object survives decomposition

- **WHEN** a document with an extracted object layer is decomposed
- **THEN** the extracted layer MUST remain in the new revision

#### Scenario: Background is repaired

- **WHEN** decomposition removes the subject from the source
- **THEN** the resulting background MUST fill the subject region from surrounding pixels

### Requirement: Mock results are never presented as real edits

When a segmentation, extraction, or decomposition task resolves to the mock provider, the system SHALL NOT present the synthetic output as a real selection or layer without disclosure. It MUST either fail the task with a stable error or persist the mock provenance and surface it persistently in the plan card, selection state, and layer metadata. A transient toast alone is insufficient.

#### Scenario: Mock selection is disclosed

- **WHEN** a selection task resolves to the mock provider and is committed
- **THEN** the selection state and any plan card MUST persistently identify the result as simulated

#### Scenario: Mock extraction is disclosed

- **WHEN** an extraction or decomposition layer is produced by the mock provider
- **THEN** the layer metadata and plan card MUST identify it as simulated rather than real

#### Scenario: Strict mode fails instead

- **WHEN** the system runs in real-only mode and no real provider serves the task
- **THEN** the task MUST fail with a stable error and MUST NOT commit a mock selection or layer

### Requirement: Tool runs have a closed lifecycle
Every tool run SHALL reach a terminal state (`succeeded`, `failed`, or `cancelled`) without manual intervention. Interrupted attempts (missing heartbeat lease or exceeded deadline) MUST become `failed` with a timeout error, and late results MUST NOT overwrite terminal state. Runs deferred via ARQ `_defer_by` for `Retry-After > 15s` or async upstream polling MUST persist runtime state in `ToolRun.result_data["_runtime"]` and enqueue with a unique `_job_id` to release worker slots cleanly.

#### Scenario: Interrupted attempt becomes failed
- **WHEN** a worker attempt is cancelled by its execution deadline or the worker process exits and its Redis lease expires
- **THEN** the run MUST become `failed` with a timeout error and MUST NOT remain `running`.

#### Scenario: Automatic retry cannot report success without execution
- **WHEN** a queue delivery is repeated for a run that is already claimed or terminal
- **THEN** the repeated attempt MUST NOT execute the task again and MUST NOT mark the run succeeded.

#### Scenario: Late result cannot overwrite a terminal state
- **WHEN** a provider returns after the run has been failed or cancelled
- **THEN** the late result MUST be discarded and the terminal status MUST remain unchanged.

#### Scenario: Long multi-call task fits its deadline
- **WHEN** a task requires multiple sequential provider calls
- **THEN** its configured deadline MUST cover the worst-case sum of those calls, or the task MUST be split into separate runs.

#### Scenario: Deferred rate-limit or async-poll continuation releases worker slot
- **WHEN** an active run receives an upstream `Retry-After > 15s` or submits an async upstream task ID
- **THEN** the worker MUST record bounded deferral/poll state in `ToolRun.result_data["_runtime"]`, release its Redis heartbeat lease, and re-enqueue `execute_tool_job` via ARQ `_defer_by` with a unique `_job_id` (such as `f"{tool_run_id}:defer:{defer_count}"` or `f"{tool_run_id}:poll:{poll_count}"`) so `max_tries=1` does not drop it.

### Requirement: Tool runs are queryable and cancellable

The system SHALL expose an owner-scoped tool-run query and cancellation endpoint. A queued run MUST be cancellable before it starts. A running run MUST accept a cancellation request, transition to `cancelled` at the next safe point, and ignore any provider result that arrives afterwards. Cancelling a plan SHALL report the real resulting status rather than reporting the plan as still running.

#### Scenario: Query a tool run

- **WHEN** the owner requests a tool run by identifier
- **THEN** the system MUST return its status, progress, error, and result metadata without exposing credentials

#### Scenario: Cancel a queued run

- **WHEN** the owner cancels a run that has not started
- **THEN** the run MUST become `cancelled` and MUST NOT execute

#### Scenario: Cancel a running run

- **WHEN** the owner cancels a running run
- **THEN** the run MUST become `cancelled` at its next safe point and the provider result produced afterwards MUST NOT modify the session

#### Scenario: Cancel a plan with a running step

- **WHEN** the owner cancels a plan whose step is running
- **THEN** the response MUST report either the cancelled terminal state or an explicit cancellation-in-progress state, and MUST NOT report the plan as normally running

### Requirement: SSE replay is bounded to actionable events

The SSE endpoint SHALL replay only runs that are queued or running, plus terminal runs recent enough to be relevant to an open editor. Historical succeeded or failed runs MUST NOT be replayed as new events, and a reconnect MUST NOT re-trigger completion or error UI for runs the client already observed.

#### Scenario: Connect with only historical runs

- **WHEN** a client connects to a session whose runs all reached a terminal state before the connection
- **THEN** the endpoint MUST NOT emit those historical runs as fresh completion or error events

#### Scenario: Connect during active work

- **WHEN** a client connects while a run is queued or running
- **THEN** the endpoint MUST replay that run's current status as a progress event

#### Scenario: Reconnect does not duplicate completion

- **WHEN** a client reconnects after already receiving a completion event
- **THEN** the reconnect snapshot MUST NOT cause the client to present the same completion again

### Requirement: Agent Message SSE Event and Verification Worker Job
`WorkerSettings.functions` SHALL register `verify_plan_job` alongside `execute_tool_job`. The session SSE stream (`GET /api/sessions/{session_id}/events`) SHALL forward `event_type: "agent_message"` envelopes published on `session:{session_id}:events`, carrying the persisted `AgentMessage` payload and a `revision_updated` boolean indicating whether the client should refresh the session document.

#### Scenario: Verification emits agent_message SSE event
- **WHEN** `verify_plan_job` persists a `verify` message (with or without a synchronous refinement revision)
- **THEN** it MUST publish an `agent_message` event on `session:{session_id}:events` with `revision_updated: true` when a refinement revision was committed and `false` otherwise.

#### Scenario: Client refreshes canvas when revision_updated is true
- **WHEN** the frontend SSE listener receives an `agent_message` event with `revision_updated: true`
- **THEN** it MUST invalidate both the conversation messages query and the session document query so the canvas reflects the refined revision.

### Requirement: Upscale Preserves Appearance and Composition

The `upscale` asynchronous tool SHALL resolve an explicit `layer_id` or the active raster layer as its source. If no raster layer with an asset can be resolved, the run MUST fail with a stable error and MUST NOT generate or synthesize a replacement source image. Upscaling SHALL be produced by deterministic local resampling of the source pixels and MUST NOT depend on a generative model, prompt, or remote image-edit call; the resulting canvas dimensions MUST equal the original dimensions multiplied by the requested scale.

The resulting document MUST preserve the visual composition and tone of the pre-upscale canvas: the source layer's opacity, color adjustments, and visual geometry MUST remain; other layers' transforms and text font sizes MUST scale with the canvas so their relative position and size do not change; stacking order MUST remain; and the run MUST NOT add a duplicate layer with default transform or adjustment values. The tool result MUST continue to report provider provenance and fallback information.

#### Scenario: Adjusted single layer upscales without tone loss
- **WHEN** a single raster layer with non-zero exposure or color adjustments is upscaled by 2×
- **THEN** the canvas MUST double, the layer's adjustments and relative position MUST be preserved, and the exported/composited tone MUST match the pre-upscale document apart from resampling.

#### Scenario: Multi-layer composition survives upscale
- **WHEN** the document contains a base image, an overlay layer, and a text layer, and the base is upscaled by 2×
- **THEN** the overlay and text MUST scale with the canvas, the text font size MUST double, stacking order MUST remain, and no duplicate default layer may cover the composition.

#### Scenario: Explicit layer selection is respected
- **WHEN** `upscale` receives a `layer_id`
- **THEN** that layer's asset MUST be upscaled and the other layers' assets or visual geometry MUST remain consistent with the new canvas.

#### Scenario: Missing raster source fails cleanly
- **WHEN** `upscale` cannot resolve a raster layer with an asset
- **THEN** the run MUST fail with a stable error, MUST NOT create a revision, and MUST NOT synthesize a new source image.

#### Scenario: Mock provenance remains visible
- **WHEN** the upscale runs through the Mock provider
- **THEN** the result MUST still report `source=mock` and its fallback reason, and the visual verification MUST only flag the mock nature rather than an unintended brightness or composition change.

#### Scenario: Upscale does not call a generative provider
- **WHEN** the upscale runs with the local provider configured
- **THEN** the result MUST be produced by pixel resampling, MUST report the local provider as its source, and MUST NOT issue a generation or image-edit request to any upstream model.

### Requirement: Session-scoped Asynchronous Execution Admission

The system SHALL allow at most one queued or running asynchronous tool run per editing session, regardless of whether the run was submitted directly, by a plan step, or by an external MCP client. A submission that arrives while another run holds the session SHALL be rejected without creating a `ToolRun`; the rejection SHALL use the stable code `session.execution_in_progress` and SHALL carry the active run id and tool name in `params`. The admission slot SHALL be released when the active run reaches a terminal state.

#### Scenario: First submission is admitted

- **WHEN** a session has no queued or running asynchronous run and the user submits one
- **THEN** the system MUST create and enqueue the run and return HTTP 202.

#### Scenario: Second submission is rejected while a run is active

- **WHEN** a session already has a queued or running asynchronous run and another submission arrives
- **THEN** the system MUST return HTTP 409 with `error_code: "session.execution_in_progress"`, include `active_run_id` and `tool_name` in `params`, and MUST NOT create a second `ToolRun`.

#### Scenario: Slot frees after a terminal state

- **WHEN** the active run succeeds, fails, or is cancelled
- **THEN** the next submission for that session MUST be admitted.

### Requirement: Queued Run Announcement

An admitted run SHALL become observable as `queued` before the worker claims it. The session event stream SHALL deliver a `run_queued` event carrying the session id, run id, and tool name, and reconnect snapshots SHALL continue to include queued runs. A `run_queued` event for a given run MUST precede that run's first `progress` event.

#### Scenario: Connected client sees the queued state

- **WHEN** a client submits a run while subscribed to the session event stream
- **THEN** it MUST receive a `run_queued` event for that run before any progress event for it.

#### Scenario: Reconnect shows the queued run

- **WHEN** a client reconnects while a run is still queued
- **THEN** the snapshot replay MUST include that run with status `queued`.

### Requirement: Conflict Artifact Recovery

When a worker cannot apply its result because the session advanced past the run's base revision, the produced assets SHALL remain registered and reachable, and the persisted run plus the emitted error event SHALL include their identifiers under `produced_asset_ids`. The run MUST still be reported as failed, and no revision SHALL be written from the stale document.

#### Scenario: Produced asset survives a revision conflict

- **WHEN** a run produces an asset but its revision commit is rejected because the session advanced
- **THEN** the asset record MUST remain in storage and the failure MUST report its id in `produced_asset_ids`.

#### Scenario: Recovery applies to the latest revision

- **WHEN** the client uses a reported `produced_asset_ids` entry after a conflict
- **THEN** it MUST be able to mount that asset on the session's latest revision without re-running the provider.

### Requirement: OCR task contract

The system SHALL expose an `ocr` visual task that accepts encoded image bytes and returns a normalized, ordered list of detected text boxes. Each text box SHALL carry non-empty `text`, integer `x`, `y`, `width`, and `height` values in source-image pixel coordinates, and an optional `confidence` in the range 0 to 1. The system SHALL discard boxes whose text is empty or whitespace, whose width or height is 2 pixels or less, or whose reported confidence is below 0.5. A box without a reported confidence MUST be kept. The system SHALL return coordinates at the source image resolution and MUST NOT resize or crop the analyzed image. A provider that declares `ocr` MUST execute the task against its upstream and MUST NOT fabricate text.

#### Scenario: Text boxes are returned at source resolution

- **WHEN** OCR is requested for an image of a given width and height
- **THEN** every returned box MUST lie within those dimensions and use those pixel coordinates.

#### Scenario: Empty and degenerate boxes are discarded

- **WHEN** an upstream returns a box with whitespace text or a width or height of 2 pixels or less
- **THEN** the system MUST remove that box from the result.

#### Scenario: Low-confidence boxes are discarded

- **WHEN** an upstream returns a box with a confidence below 0.5
- **THEN** the system MUST remove that box
- **AND** a box with no confidence field MUST be kept.

#### Scenario: OCR without a real provider

- **WHEN** the system runs in real-only mode and no configured provider declares `ocr`
- **THEN** the task MUST fail with a stable `ocr.provider_unavailable` error rather than return fabricated or mock text.

### Requirement: Optional text extraction during layer decomposition

`decompose_layers` SHALL accept an optional `include_text` flag that defaults to `false`. When `include_text` is `false`, decomposition SHALL preserve its current behavior and MUST NOT call OCR. When `include_text` is `true`, after producing the subject and background the system SHALL:

1. Run `ocr` against the decomposed source image.
2. Sort boxes top-to-bottom, then left-to-right, and map their coordinates from source-image pixels to canvas coordinates.
3. Remove the original text pixels: punch the text boxes out of the subject's alpha and inpaint the text region on the background using the existing `inpaint` task.
4. Insert one editable text layer per remaining box above the subject layer, with `kind="text"`, `role="text"`, the recognized `text_content`, the mapped `x`/`y` position, and a font size derived from the box height.
5. Record a stable `source_hash` on every text layer it creates.

If `ocr` resolves to the mock provider while `include_text` is `true`, the run MUST fail with the stable `ocr.provider_unavailable` error and MUST NOT silently return a decomposition without text layers. If a real OCR provider returns zero boxes, the run MUST succeed with zero text layers. Repeated extraction MUST replace only OCR-created text layers and MUST preserve user-created text layers.

#### Scenario: Text layers are created from recognized text

- **WHEN** decomposition runs with `include_text=true` on an image containing readable text
- **THEN** the new revision MUST contain one editable text layer per recognized box, positioned over the corresponding source region
- **AND** each text layer MUST carry the recognized text as its content.

#### Scenario: Original text is removed from raster layers

- **WHEN** text layers are created during decomposition
- **THEN** the subject layer MUST have the text regions punched out
- **AND** the background layer MUST have those regions repaired rather than retaining the original glyphs.

#### Scenario: Coordinates are mapped to the canvas

- **WHEN** the analyzed source image dimensions differ from the canvas dimensions
- **THEN** the text layer positions and sizes MUST be scaled proportionally to the canvas.

#### Scenario: User text layers survive repeated extraction

- **WHEN** a document already contains a user-created text layer and decomposition runs again with `include_text=true`
- **THEN** the user-created text layer MUST remain
- **AND** previously OCR-created text layers MUST be replaced rather than duplicated.

#### Scenario: Mock OCR fails the extraction request

- **WHEN** `include_text=true` and OCR resolves to the mock provider
- **THEN** the run MUST fail with `ocr.provider_unavailable`
- **AND** the subject and background layers MUST NOT be committed as a successful decomposition.

#### Scenario: No detected text is a successful result

- **WHEN** a real OCR provider returns zero boxes
- **THEN** the decomposition MUST succeed with the subject and background layers and zero text layers.

#### Scenario: Text extraction is opt-in

- **WHEN** `include_text` is omitted or `false`
- **THEN** the decomposition MUST not call OCR and MUST preserve the existing subject/background result.

### Requirement: Multi-Queue ARQ Workload Isolation
The worker subsystem SHALL partition jobs across four ARQ `WorkerSettings` classes with explicit `queue_name` attributes: `q:io_cloud` (`max_jobs=100` default), `q:local_cv` (`max_jobs` in `1`–`2`), `q:batch_item`, and `q:control`. Worker `startup`/`shutdown` SHALL call `configure_pyvips_runtime()` and `ctx["storage"].startup()/shutdown()` (when present), resolve cache Redis via `get_cache_redis_client` fallback, and run storage I/O outside DB transactions.

#### Scenario: Cloud I/O and local CV run in isolated queues
- **WHEN** the specialized worker settings classes are inspected or started
- **THEN** `CloudIOWorkerSettings` MUST set `queue_name = "q:io_cloud"` (`max_jobs=100` default), `LocalCVWorkerSettings` MUST set `queue_name = "q:local_cv"` (`max_jobs` in `1`–`2`), `BatchItemWorkerSettings` MUST set `queue_name = "q:batch_item"`, and `ControlWorkerSettings` MUST set `queue_name = "q:control"` running `verify_plan_job` and `recover_plans`.

#### Scenario: Object storage I/O and lifecycle hooks run safely
- **WHEN** a worker starts, executes a handler that reads or writes object storage, and shuts down
- **THEN** `startup` MUST invoke `configure_pyvips_runtime()` and `ctx["storage"].startup()` (if defined), any active DB transaction MUST commit before storage I/O begins, and `shutdown` MUST invoke `ctx["storage"].shutdown()` (if defined).

### Requirement: Asynchronous Export Worker Jobs
The worker subsystem SHALL register `execute_export_composite_job` on `q:io_cloud` and `execute_export_batch_zip_job` on `q:batch_item` (plus the unified `WorkerSettings`). Both handlers SHALL track status in Redis under `export:job:{job_id}` (`queued` -> `running` -> `completed` or `failed`) with progress and output metadata, and SHALL stream encoded export artifacts to `ctx["storage"]` outside open database transactions.

#### Scenario: Composite export job updates Redis status and writes to storage
- **WHEN** `execute_export_composite_job` runs for a valid session revision
- **THEN** it MUST release its DB transaction before rendering/uploading, stream the rendered composite to `ctx["storage"]`, and update `export:job:{job_id}` to `completed` with `storage_key`, `mime_type`, and `file_size`.

#### Scenario: Batch ZIP export job packs succeeded items and streams archive
- **WHEN** `execute_export_batch_zip_job` runs for a batch with succeeded items
- **THEN** it MUST read item keys in a short DB transaction, stream item outputs into a ZIP archive uploaded to `ctx["storage"]`, clean up temporary files, and update `export:job:{job_id}` monotonically to `completed` (or `failed` with a safe error code on error).

### Requirement: BatchJob Item Fan-Out and Atomic Counter Settlement
The batch pipeline SHALL fan out each `BatchJob` into independent single-item ARQ jobs on `q:batch_item`. Each item job MUST release its DB transaction before provider/storage I/O, update `completed_items` or `failed_items` via atomic SQL increment (`+ 1`), and atomically settle `BatchJob.status` with a CAS guard once `completed_items + failed_items >= total_items` unless already `cancelled`.

#### Scenario: Batch job fans out to per-item queue jobs
- **WHEN** a `BatchJob` containing `N` queued items is dispatched
- **THEN** the coordinator MUST enqueue `N` independent item jobs onto `q:batch_item` with idempotent per-item job IDs and MUST NOT block a worker slot for all `N` items.

#### Scenario: Concurrent item completions update counters atomically
- **WHEN** multiple `q:batch_item` workers finish different items of the same `BatchJob` concurrently
- **THEN** each worker MUST increment `completed_items` or `failed_items` atomically in SQL without lost updates, and exactly one worker MUST settle `BatchJob.status` and emit `batch_completed`.

#### Scenario: Cancelled batch stops remaining queued items
- **WHEN** a `BatchJob` is marked `cancelled` while per-item jobs remain queued on `q:batch_item`
- **THEN** subsequent item jobs MUST observe `cancelled` before starting provider calls and exit without overwriting `cancelled`.

### Requirement: Redis Heartbeat Lease Crash Recovery
Workers executing a `ToolRun` or `BatchJobItem` SHALL maintain a 30-second Redis heartbeat lease (`run:lease:{id}` or `batch:lease:{batch_id}:{item_id}`) renewed every 10 seconds and deleted on exit. `plan_recovery` SHALL expire running `ToolRun` and `BatchJobItem` rows whose lease is absent past a 35-second grace window via CAS update (crash MTTR < 45s), falling back to hard deadlines if Redis is unreachable.

#### Scenario: OOM-killed ToolRun recovers in under 45 seconds
- **WHEN** a worker executing a `running` `ToolRun` dies and `run:lease:{run_id}` expires after 30 seconds
- **THEN** `expire_stale_runs` MUST detect the missing lease after the 35-second grace window, CAS-fail the `ToolRun` with a timeout error, emit the error event, and advance or resume its parent plan within 45 seconds.

#### Scenario: OOM-killed BatchJobItem is expired by watchdog
- **WHEN** a `BatchJobItem` remains `running` after its `batch:lease:{batch_id}:{item_id}` expires without a live worker
- **THEN** `expire_stale_batches` MUST CAS-mark the item `failed`, atomically increment `BatchJob.failed_items`, and settle the parent `BatchJob` if no active items remain.

#### Scenario: Healthy long-running job stays alive via lease renewal
- **WHEN** a `ToolRun` executes longer than 30 seconds while its worker is healthy
- **THEN** the background heartbeat task MUST renew `run:lease:{run_id}` every 10 seconds so `expire_stale_runs` MUST NOT expire it before its hard deadline.

### Requirement: Leader-Locked and Bounded Recovery Reconciliation
`recover_plans` SHALL acquire a Redis leader mutex (`SET lock:recover_plans <owner> NX EX 55`) at entry so at most one control-plane replica runs recovery per tick. Every recovery query in `expire_stale_runs`, `expire_stale_batches`, and active plan reconciliation MUST be bounded with `LIMIT 200` ordered by `created_at ASC`.

#### Scenario: Concurrent control replicas skip duplicate recovery
- **WHEN** two `q:control` workers trigger `recover_plans` concurrently
- **THEN** only the worker acquiring `lock:recover_plans` MUST run recovery, and the other MUST exit immediately without querying PostgreSQL.

#### Scenario: Recovery scan respects page limit
- **WHEN** more than 200 stale runs or active plans exist in PostgreSQL
- **THEN** a single `recover_plans` tick MUST process at most 200 rows per query and leave remaining rows for subsequent ticks.

### Requirement: Local CV Thread Bounding, SAM Singleflight, and pyvips OCR Sampling
Local CV ONNX Runtime sessions (`rembg`, `RapidOCR`, `SAM`) SHALL cap `intra_op_num_threads` to `2`–`4`. `sam_embedding_svc` SHALL compute `sha256` off the event loop, deduplicate concurrent cache misses per `digest` via singleflight locking, and store gzip binary payloads directly in Redis. `ocr_svc.sample_text_colors` SHALL use `pyvips` instead of Pillow full-image decoding.

#### Scenario: ONNX sessions apply explicit thread limits
- **WHEN** `local_cv_adapter` initializes `rembg`, `RapidOCR`, or `SAM` ONNX sessions
- **THEN** each session MUST configure `intra_op_num_threads` within `[2, 4]` rather than leaving thread count unbounded.

#### Scenario: Concurrent SAM embedding requests for identical image compute once
- **WHEN** two concurrent callers request `get_or_compute_sam_embedding` for the same uncached image bytes
- **THEN** the `sha256` digest MUST be computed via `asyncio.to_thread`, the ONNX encoder MUST execute only once via singleflight coordination, and the gzip binary payload MUST be stored directly in Redis.

#### Scenario: OCR color sampling avoids Pillow full-image decode
- **WHEN** `ocr_svc.sample_text_colors` samples text box colors for an image
- **THEN** it MUST decode and crop regions using `pyvips` and MUST NOT require `PIL.Image.open` on the full source image.
