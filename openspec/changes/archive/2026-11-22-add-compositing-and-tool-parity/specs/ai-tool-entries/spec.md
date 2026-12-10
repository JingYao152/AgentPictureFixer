# ai-tool-entries Specification — Delta

## MODIFIED Requirements

### Requirement: Direct asynchronous tool entries

The editor SHALL expose direct entries for `generate_image`, `remove_background`, `decompose_layers`, `select_region_by_prompt`, `extract_object_to_layer`, `erase_selection`, `replace_selection`, `replace_background`, `relight`, `upscale`, and `outpaint_and_upscale`. Each entry SHALL show a human-readable name and a short description, and SHALL invoke the corresponding asynchronous execution endpoint (`POST /api/sessions/{session_id}/generate` for `generate_image`, or `POST /api/sessions/{session_id}/execute-tool` for the remaining tools) with validated parameters when run.

#### Scenario: AI tools are discoverable in the editor

- **WHEN** the user opens the editor's AI tool surface
- **THEN** all eleven listed tools MUST be visible with localized names
- **AND** each MUST have a run action.

#### Scenario: Running an entry queues the matching tool

- **WHEN** the user runs the "Extract object to layer" or "Outpaint & upscale" entry
- **THEN** the editor MUST POST to the session's execute-tool endpoint with the matching `tool_name` and validated parameters
- **AND** the queued ToolRun MUST appear through the existing session event stream.

#### Scenario: Decompose entry extracts text only when requested

- **WHEN** the user runs the decompose entry
- **THEN** the request MUST include `include_text` matching the entry's checkbox state
- **AND** the default state MUST be `false`.

## ADDED Requirements

### Requirement: Candidate Insert-as-Layer Action
The `CandidateDrawer` SHALL allow the user to either replace the canvas base or insert a generated candidate image as a new raster layer on top of the existing document.

#### Scenario: Insert generated candidate as a new layer
- **WHEN** the user chooses "Insert as Layer" on a candidate thumbnail in `CandidateDrawer`
- **THEN** the editor MUST invoke `POST /api/sessions/{session_id}/select-candidate` with `mode="insert_layer"` and preserve all existing layers in the resulting revision.
