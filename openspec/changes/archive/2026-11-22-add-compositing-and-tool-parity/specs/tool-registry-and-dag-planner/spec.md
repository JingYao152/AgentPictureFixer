# tool-registry-and-dag-planner Specification — Delta

## MODIFIED Requirements

### Requirement: Unified 21 ToolRegistry Architecture
The system SHALL provide a centralized `ToolRegistry` housing typed `ToolSpec` definitions for all 28 editing tools (17 `SYNC_DOCUMENT` operations and 11 `ASYNC_WORKER` operations). Each `ToolSpec` MUST specify a tool name, description, execution mode (`SYNC_DOCUMENT` or `ASYNC_WORKER`), and a Pydantic v2 argument validation schema. The synchronous registry SHALL include `add_text_layer`, `update_text_layer`, `revert_revision`, `set_blend_mode`, and `apply_layer_mask`. The asynchronous registry SHALL include `relight` and `upscale` so the existing worker handlers are reachable.

#### Scenario: Tool registration and argument schema retrieval
- **WHEN** a client or planning agent queries `ToolRegistry.get_spec(tool_name)`
- **THEN** the system MUST return the registered `ToolSpec` including its parameter schema and execution mode without dynamic branching.

#### Scenario: Invalid tool argument rejection
- **WHEN** tool invocation parameters fail Pydantic model validation (such as out-of-range color adjustment, unsupported blend mode, or invalid crop dimensions)
- **THEN** the registry validator MUST raise a validation exception and reject execution before mutating document or queue state.

#### Scenario: Text layer tools are registered
- **WHEN** a client or planning agent queries the registry for `add_text_layer` or `update_text_layer`
- **THEN** both MUST exist with `SYNC_DOCUMENT` mode and a parameter schema covering text content, font family, font size, and font color.

#### Scenario: Text update rejects a raster layer
- **WHEN** `update_text_layer` targets a layer whose kind is `raster`
- **THEN** execution MUST be rejected before any document mutation.

#### Scenario: Blend mode and layer mask tools are registered
- **WHEN** a client or planning agent queries the registry for `set_blend_mode` or `apply_layer_mask`
- **THEN** both MUST exist with `SYNC_DOCUMENT` mode, validate `blend_mode` or `mask_asset_id`/`clear`/`inverted` parameters, and mutate the target layer non-destructively.

#### Scenario: Relight and upscale are registered
- **WHEN** a client or planning agent inspects the registry
- **THEN** `relight` and `upscale` MUST exist with `ASYNC_WORKER` mode and validated parameter schemas.

#### Scenario: Revision revert tool is registered
- **WHEN** a client or planning agent queries the registry for `revert_revision`
- **THEN** it MUST exist with `SYNC_DOCUMENT` mode and an optional non-negative `target_revision_number` parameter.
