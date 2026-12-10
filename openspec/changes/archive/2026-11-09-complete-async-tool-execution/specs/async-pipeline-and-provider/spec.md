# async-pipeline-and-provider Delta

## MODIFIED Requirements

### Requirement: ARQ Asynchronous Job Queue Execution

The backend SHALL execute long-running AI vision tasks using ARQ backed by Redis 7, assigning the `tool_runs.id` directly as the ARQ `job_id`. Each worker task MUST update the database execution record, track percentage progress from 0% to 100%, and publish real-time JSON event envelopes to the Redis Pub/Sub channel `session:{session_id}:events`.

The worker job dispatcher SHALL implement execution handlers for all registered asynchronous vision tools:
- `generate_image`: Text-to-image synthesis saving candidate assets or new base layers.
- `remove_background`: Isolate foreground subject with transparent alpha cutout and persist as new layer revision.
- `decompose_layers`: Semantic multi-object decomposition into isolated foreground/background layers.
- `select_region_by_prompt`: Text-guided segmentation producing a mask asset and committing the active selection for the current revision without a new revision.
- `extract_object_to_layer`: Cut the selected region from a source layer into a new object layer and remove that region from the source layer in the same new revision; repeated extraction with the same source and mask returns the existing layer.
- `erase_selection` and `replace_selection`: Inpainting using selection masks.
- `replace_background`: Foreground cutout followed by generation of a new background from the prompt and compositing; the target layer becomes the cutout and a new background layer is inserted at the bottom.
- `outpaint_and_upscale`: Target-dimension canvas expansion, prompt-guided infill of the new border region, and optional upscaling; the final canvas is the target size multiplied by the scale.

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

#### Scenario: Background replacement composes foreground and generated background

- **WHEN** the worker processes `replace_background`
- **THEN** it MUST cut out the foreground, generate a new background from the prompt, composite them into a new revision, and record provider provenance for both operations.

#### Scenario: Outpaint honors target dimensions

- **WHEN** the worker processes `outpaint_and_upscale` with target width and height
- **THEN** the final canvas MUST equal the target dimensions multiplied by the requested scale, and the new border region MUST be filled by inpainting rather than left blank.

#### Scenario: Unhandled asynchronous tool fails

- **WHEN** the worker receives an asynchronous tool with no handler
- **THEN** the run MUST fail with a stable error and MUST NOT emit a success event.
