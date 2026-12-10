## MODIFIED Requirements

### Requirement: ARQ Asynchronous Job Queue Execution
The backend SHALL execute long-running AI vision tasks using ARQ backed by Redis 7, assigning the `tool_runs.id` directly as the ARQ `job_id`. Each worker task MUST update the database execution record, track percentage progress from 0% to 100%, and publish real-time JSON event envelopes to the Redis Pub/Sub channel `session:{session_id}:events`.

The worker job dispatcher SHALL implement execution handlers for all registered asynchronous vision tools:
- `generate_image`: Text-to-image synthesis saving candidate assets or new base layers.
- `remove_background`: Isolate foreground subject with transparent alpha cutout and persist as new layer revision.
- `decompose_layers`: Semantic multi-object decomposition into isolated foreground/background layers.
- `erase_selection` and `replace_selection`: Inpainting using selection masks.
- `replace_background`: Relighting and background replacement.
- `outpaint_and_upscale`: Canvas expansion and high-resolution upscaling.

On tool completion, the worker MUST write output image binaries to `StorageService`, register new `Asset` records, construct and persist a new `Revision` with the modified `LayerDocument`, update the session's `current_revision_id`, and emit a `step_completed` event via Redis Pub/Sub.

#### Scenario: Enqueue job with straight-through job identity
- **WHEN** an asynchronous tool execution is requested
- **THEN** the system MUST persist a `ToolRun` record, enqueue the job in ARQ using `tool_run.id` as `job_id`, and immediately return HTTP 202 Accepted with the job identifier.

#### Scenario: Asynchronous background removal execution and revision commit
- **WHEN** worker processes a `remove_background` job on an active layer
- **THEN** it MUST invoke provider's `remove_background`, persist the cutout asset, commit a new `Revision` mounting the new layer, and broadcast progress to 100%.

#### Scenario: Job failure handling and error emission
- **WHEN** an unhandled exception occurs during worker task execution
- **THEN** the worker MUST record status `failed` with the error trace on `ToolRun`, broadcast an `error` event via Redis Pub/Sub, and release connection resources.
