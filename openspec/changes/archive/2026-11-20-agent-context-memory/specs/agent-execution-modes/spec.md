# agent-execution-modes Specification — Delta

## MODIFIED Requirements

### Requirement: ReAct Conversation Context

Every ReAct iteration SHALL receive the recent conversation window and current canvas summary. The history passed to the model SHALL summarize earlier ReAct steps as compact text containing the tool, relevant parameters, result status, and revision; it MUST NOT include full documents or assets. A follow-up turn SHALL default to `auto` and may resolve to a different mode based on the new instruction; an explicit mode applies only to that turn.

When a supported follow-up resolves a target through `agent-context-window`, ReAct SHALL receive the resolved target and its current values. Mutating tool calls addressing that reference MUST use the resolved target and pass existing layer and revision checks.

#### Scenario: Follow-up incremental edit
- **WHEN** the user follows a ReAct exposure edit with "再亮一点，大小保持"
- **THEN** the next turn's context MUST expose the current exposure and scale so the model can add a delta without changing size.

#### Scenario: Mode is per turn
- **WHEN** the user selected ReAct for one turn and then sends a new multi-action instruction without an explicit mode
- **THEN** the next turn MUST re-route under `auto` rather than inheriting ReAct implicitly.

#### Scenario: ReAct cannot edit a different layer for a resolved reference
- **WHEN** a follow-up binds "它" to the portrait layer and the model proposes changing the background layer for that reference
- **THEN** target validation MUST block the proposed change before it creates a revision
