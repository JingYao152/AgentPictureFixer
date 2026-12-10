## MODIFIED Requirements

### Requirement: Frontend Mode Selection and Trace Display

The AgentBar SHALL expose a mode selector for `auto`, `react`, and `plan`; send the selected mode with each turn; disable mode changes while a turn or tool run is active; and display the resolved mode. ReAct turns SHALL render a readable step trace with localized human-readable action titles and concise parameter summaries instead of raw internal tool identifiers in the default view, allow expanding truncated step observations, and offer interactive revision actions on steps linked to a revision to compare or revert to that revision. Terminal Plan-And-Execute cards (`completed` or `cancelled`) inside conversation history SHALL collapse to a compact single-line summary expandable on demand, while `pending_confirm`, `queued`, `running`, and `failed` plan cards remain expanded. Labels MUST be localized in English and Simplified Chinese, and the selector MUST default to `auto`.

#### Scenario: Select and run ReAct
- **WHEN** the user selects ReAct and submits an instruction
- **THEN** the request MUST include `mode="react"` and the drawer MUST render the resulting step trace using localized action titles without raw internal tool identifiers in the default view.

#### Scenario: Plan mode renders the plan card
- **WHEN** the resolved mode is `plan` and the plan requires confirmation
- **THEN** the drawer MUST render the existing PlanReviewCard and MUST NOT render a ReAct step list for that turn.

#### Scenario: Interactive revision inspection on a ReAct step
- **WHEN** a ReAct trace step reports a linked revision number
- **THEN** activating the step's revision action MUST let the user either enter Split View comparing against that revision or revert the canvas to that revision.

#### Scenario: Completed plan card collapses in conversation history
- **WHEN** a plan inside the conversation drawer settles to `completed` or `cancelled`
- **THEN** its inline card MUST collapse to a compact expandable summary row so older turns do not crowd the thread.

#### Scenario: Mode switching is disabled while running
- **WHEN** a turn or asynchronous tool run is active
- **THEN** the mode selector MUST be disabled until the turn settles.

#### Scenario: Resolved mode survives refresh
- **WHEN** the user reloads after a turn
- **THEN** the selector and drawer MUST show the persisted resolved mode and trace.

## ADDED Requirements

### Requirement: Resilient Multi-Line Agent Composer
The `AgentBar` composer SHALL use an auto-sizing multi-line text input that submits on `Enter` (outside IME composition), inserts a newline on `Shift+Enter`, restores the previous user prompt on `ArrowUp` when the input is empty, and preserves the unsent prompt text in the input whenever turn submission fails or the event stream is disconnected.

#### Scenario: Failed turn submission preserves composer draft
- **WHEN** the user submits a prompt and the turn request fails or the session stream is disconnected
- **THEN** the submitted prompt text MUST remain editable in the composer so the user can retry without retyping.

#### Scenario: Multi-line entry and history recall
- **WHEN** the user presses `Shift+Enter` while typing in `AgentBar`
- **THEN** a newline MUST be inserted without submitting the turn
- **AND** pressing `ArrowUp` while the composer is empty MUST populate the most recent user prompt from the active session.

### Requirement: In-Flight Turn Cancellation
While a conversational turn request is pending (including multi-iteration ReAct reasoning), the `AgentBar` SHALL display an explicit stop action that aborts the pending client request and restores composer interactivity cleanly.

#### Scenario: User stops a long-running ReAct turn
- **WHEN** a turn submission is pending and the user activates the stop action
- **THEN** the client MUST abort the pending turn request and re-enable the composer without losing the conversation history.

### Requirement: Context-Aware Empty-Canvas Quick Prompts
When an editor session has no conversation messages yet and the document contains zero layers (`layers.length === 0`), the quick prompt chips SHALL present generation-oriented prompts suitable for an empty canvas instead of image-editing prompts that assume an existing photo.

#### Scenario: Blank canvas displays generation quick prompts
- **WHEN** a user opens a blank canvas session with zero layers and zero conversation messages
- **THEN** the quick prompt chips MUST offer blank-canvas creation prompts rather than background-removal or color-grading prompts.
