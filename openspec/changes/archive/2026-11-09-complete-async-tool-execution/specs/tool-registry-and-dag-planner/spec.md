# tool-registry-and-dag-planner Delta

## ADDED Requirements

### Requirement: Asynchronous tool execution completeness

Every tool registered with execution mode `ASYNC_WORKER` SHALL have an explicit worker execution path that produces a document, selection, or asset result. A tool without an execution path MUST fail with a stable error and MUST NOT report success. A tool whose result is a selection only MAY persist selection state without creating a document revision.

#### Scenario: Registered asynchronous tool executes

- **WHEN** any registered `ASYNC_WORKER` tool is dispatched
- **THEN** the worker MUST execute its explicit handler and persist the produced result.

#### Scenario: Unhandled asynchronous tool fails

- **WHEN** an `ASYNC_WORKER` tool has no explicit handler
- **THEN** the run MUST fail with a stable error code and MUST NOT emit a success event.

#### Scenario: Selection-only tool

- **WHEN** `select_region_by_prompt` completes
- **THEN** it MUST persist a mask asset and selection state for the current revision without creating a new revision.

#### Scenario: Object extraction is idempotent

- **WHEN** `extract_object_to_layer` is repeated for the same source layer and mask in the same revision
- **THEN** the worker MUST return the existing extracted layer and MUST NOT create a duplicate layer.

#### Scenario: Extraction inherits source appearance

- **WHEN** an object is extracted to a new layer
- **THEN** the new layer MUST inherit the source layer's transform, opacity, and color adjustments.

#### Scenario: Extraction rejects a non-raster source

- **WHEN** the source layer is a text layer or has no asset
- **THEN** extraction MUST fail without creating a layer.

#### Scenario: Outpaint respects document limits

- **WHEN** target dimensions multiplied by the requested scale exceed the document canvas maximum
- **THEN** the run MUST fail validation without modifying the document.

### Requirement: Asynchronous tool dispatch validation

The execute-tool API SHALL accept only tools registered with `ASYNC_WORKER` mode and SHALL validate `input_params` against the tool's Pydantic schema before creating a `ToolRun` or enqueueing a job. Unknown tools, synchronous tools, and invalid parameters MUST be rejected with a stable validation error and MUST NOT enqueue work.

#### Scenario: Unknown or synchronous tool rejected

- **WHEN** a client submits an unregistered tool name or a `SYNC_DOCUMENT` tool to the execute-tool endpoint
- **THEN** the request MUST be rejected before any ToolRun or queue entry is created.

#### Scenario: Invalid parameters rejected

- **WHEN** `input_params` fail the ToolSpec schema
- **THEN** the request MUST return a stable validation error and MUST NOT enqueue work.

#### Scenario: Valid asynchronous tool enqueued

- **WHEN** a registered `ASYNC_WORKER` tool receives valid parameters
- **THEN** the system MUST persist one ToolRun and enqueue it with the run id as the job id.
