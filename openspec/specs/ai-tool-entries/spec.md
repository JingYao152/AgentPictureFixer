# ai-tool-entries Specification

## Purpose

Lets editors discover and run the studio's asynchronous AI tools directly from the editor, with inline parameters, capability-aware availability, and the same progress and error feedback as Agent-triggered work.

## Requirements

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

### Requirement: Capability-aware availability

The AI tool surface SHALL consume the provider capability report and use it to disclose mock-backed tasks and to disable actions that cannot succeed. A tool that requires an active selection MUST be disabled when no selection mask exists. The OCR text-extraction option MUST be disabled when the `ocr` task resolves only to the mock provider. A tool that requires an active raster layer MUST be disabled when no active layer exists.

#### Scenario: Mock-backed task is disclosed

- **WHEN** a listed task reports `resolves_to_mock: true`
- **THEN** its entry MUST visibly identify the result as simulated or mock-backed
- **AND** the run action MAY remain available.

#### Scenario: OCR option is disabled without a real provider

- **WHEN** the capability report marks `ocr` as mock-only
- **THEN** the "extract text" checkbox MUST be disabled
- **AND** the entry MUST explain that a real OCR provider is required.

#### Scenario: Selection tools require a selection

- **WHEN** no selection mask exists
- **THEN** the erase-selection and replace-selection entries MUST be disabled
- **AND** each MUST explain that the user must paint or click a selection first.

#### Scenario: Selection tools enable after a selection exists

- **WHEN** a selection mask exists for the current revision
- **THEN** the erase-selection and replace-selection entries MUST become available.

#### Scenario: Capability report is unavailable

- **WHEN** the capability report cannot be fetched
- **THEN** ordinary tools MUST remain available
- **AND** mock/real status MUST be shown as unknown rather than blocking execution.

### Requirement: Inline parameter controls

The AI tool surface SHALL edit tool parameters in place. `decompose_layers` SHALL expose an `include_text` checkbox. `replace_selection`, `replace_background`, and `relight` SHALL expose a prompt field and MUST NOT run with a trimmed-empty prompt. `upscale` SHALL offer 2x and 4x factors. Selection-based and layer-based tools SHALL pass the active layer id and the current selection mask id required by their backend schemas.

#### Scenario: Prompt tool refuses empty input

- **WHEN** a prompt-based entry has an empty or whitespace-only prompt
- **THEN** its run action MUST be disabled
- **AND** no execute-tool request MUST be sent.

#### Scenario: Selection parameters are populated

- **WHEN** the user runs erase-selection or replace-selection with an active selection and layer
- **THEN** the request MUST carry the active layer id and the selection mask asset id
- **AND** the request MUST match the tool's declared parameter schema.

#### Scenario: Upscale factor is selected

- **WHEN** the user chooses 2x or 4x for the upscale entry
- **THEN** the request MUST carry the selected scale factor.

### Requirement: Execution feedback and duplicate prevention

The AI tool surface SHALL use the existing session event stream for progress and completion, and SHALL show localized errors from the shared error envelope. While a queued or running task is active, or while a submission is pending, the surface SHALL NOT allow another submission. An accepted submission SHALL present the run as queued immediately from the 202 response, without waiting for the first worker progress event. A submission rejected because another run holds the session SHALL render the localized `session.execution_in_progress` message and identify the active tool.

#### Scenario: Active task blocks duplicate submission

- **WHEN** a queued or running tool task exists
- **THEN** every AI entry's run action MUST be disabled until it reaches a terminal state.

#### Scenario: Pending submission blocks duplicate clicks

- **WHEN** an execute-tool request is in flight
- **THEN** the run actions MUST be disabled until the request settles.

#### Scenario: Error is shown in the panel

- **WHEN** an execute-tool request fails with the shared error envelope
- **THEN** the panel MUST show the localized error message
- **AND** the run actions MUST become available again after the failure.

#### Scenario: Progress remains in the Agent Bar

- **WHEN** a directly submitted task emits progress events
- **THEN** the existing Agent Bar MUST display the progress
- **AND** the panel MUST NOT render a second progress bar.

#### Scenario: Accepted submission shows queued immediately

- **WHEN** an execute-tool request returns 202 while the worker has not started the run
- **THEN** the interface MUST show the run as queued before any progress event arrives.

#### Scenario: Busy session rejection explains the active task

- **WHEN** the server rejects a submission with `session.execution_in_progress`
- **THEN** the panel MUST show the localized message, name the active tool, and keep its run actions disabled until that task settles.

### Requirement: Accessible and localized controls

The AI tool surface SHALL provide accessible names for every run action and parameter control, SHALL explain disabled states in visible text, and SHALL provide Chinese and English copy for all labels, statuses, and hints.

#### Scenario: Disabled controls explain why

- **WHEN** a run action is disabled because a selection is missing
- **THEN** the entry MUST display a visible hint explaining the requirement
- **AND** the button MUST expose the same explanation through its accessible name or description.

#### Scenario: Both locales are complete

- **WHEN** the interface language is Chinese or English
- **THEN** every AI entry name, parameter label, status, and hint MUST render in that language.

### Requirement: Candidate Insert-as-Layer Action

The `CandidateDrawer` SHALL allow the user to either replace the canvas base or insert a generated candidate image as a new raster layer on top of the existing document.

#### Scenario: Insert generated candidate as a new layer

- **WHEN** the user chooses "Insert as Layer" on a candidate thumbnail in `CandidateDrawer`
- **THEN** the editor MUST invoke `POST /api/sessions/{session_id}/select-candidate` with `mode="insert_layer"` and preserve all existing layers in the resulting revision.

### Requirement: Categorized Collapsible AI Tool Sections
The `AiToolsPanel` inside the 288px Inspector SHALL organize its 11 direct AI tools into collapsible task categories (Matting & Layers, Local Selection Edits, Scene & Enhancement) with a single shared reference-layer picker state, and SHALL automatically prioritize the local selection category when a committed selection mask is active.

#### Scenario: Tools render in collapsible groups and prioritize active selection
- **WHEN** a committed selection mask exists and the user opens the Inspector AI tab
- **THEN** the 11 tools MUST be grouped into collapsible categories with the selection-based tools section expanded and prioritized at the top.

### Requirement: Contextual Selection Tool Handoff
When a user commits a selection mask and selects a quick local-edit handoff (`Erase Selection` or `Replace Selection`), the editor SHALL open the Inspector AI tab focused on the corresponding tool entry (or execute directly for `Erase Selection` when enabled) with the active layer and selection mask pre-bound.

#### Scenario: Post-selection handoff opens Replace Selection in Inspector
- **WHEN** a selection mask is active and the user clicks the quick `Replace Selection` action
- **THEN** the Inspector MUST switch to the AI tab with the `replace_selection` prompt input focused and ready for submission.
