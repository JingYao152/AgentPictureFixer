# ai-tool-entries Delta

## Purpose

Lets editors discover and run the studio's asynchronous AI tools directly from the editor, with inline parameters, capability-aware availability, and the same progress and error feedback as Agent-triggered work.

## ADDED Requirements

### Requirement: Direct asynchronous tool entries

The editor SHALL expose direct entries for `remove_background`, `decompose_layers`, `erase_selection`, `replace_selection`, `replace_background`, `relight`, and `upscale`. Each entry SHALL show a human-readable name and a short description, and SHALL invoke the existing asynchronous tool execution endpoint with the corresponding tool name and validated parameters when run.

#### Scenario: AI tools are discoverable in the editor

- **WHEN** the user opens the editor's AI tool surface
- **THEN** the seven listed tools MUST be visible with localized names
- **AND** each MUST have a run action.

#### Scenario: Running an entry queues the matching tool

- **WHEN** the user runs the "Remove background" entry
- **THEN** the editor MUST POST to the session's execute-tool endpoint with `tool_name="remove_background"`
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

The AI tool surface SHALL use the existing session event stream for progress and completion, and SHALL show localized errors from the shared error envelope. While a queued or running task is active, or while a submission is pending, the surface SHALL NOT allow another submission.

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

### Requirement: Accessible and localized controls

The AI tool surface SHALL provide accessible names for every run action and parameter control, SHALL explain disabled states in visible text, and SHALL provide Chinese and English copy for all labels, statuses, and hints.

#### Scenario: Disabled controls explain why

- **WHEN** a run action is disabled because a selection is missing
- **THEN** the entry MUST display a visible hint explaining the requirement
- **AND** the button MUST expose the same explanation through its accessible name or description.

#### Scenario: Both locales are complete

- **WHEN** the interface language is Chinese or English
- **THEN** every AI entry name, parameter label, status, and hint MUST render in that language.
