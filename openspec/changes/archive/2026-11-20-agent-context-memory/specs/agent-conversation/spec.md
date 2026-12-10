# agent-conversation Specification — Delta

## MODIFIED Requirements

### Requirement: Intent Routing Between Conversational Reply and Plan Execution

The planning engine SHALL distinguish four explicit outcomes: `plan` (tool calls produced), `reply` (valid conversational answer, diagnosis, or clarification without tool calls), `unsupported` (out-of-domain request), and `unavailable` (model unconfigured or transport failure). A `reply` outcome MUST be persisted as an assistant message without invoking deterministic keyword fallback or creating an `ExecutionPlan`. An `unsupported` outcome MUST return a polite refusal on `/agent/turns` while preserving `plan.instruction_unrecognized` on `POST /api/sessions/{session_id}/plans`.

In conversational editing, the agent SHALL resolve supported back-references using `agent-context-window` and bind the planned edit to the resolved layer or selection.

#### Scenario: Advisory question returns conversational reply without plan
- **WHEN** a user asks an advisory or diagnostic question (such as asking what adjustments would improve the image) and the model responds without tool calls
- **THEN** `/agent/turns` MUST persist and return an assistant reply with `plan: null` and MUST NOT fall back to deterministic keyword rules.

#### Scenario: Out-of-domain request preserves plan endpoint rejection
- **WHEN** a user submits an out-of-domain request (such as writing a poem or resume) to `POST /api/sessions/{session_id}/plans`
- **THEN** the endpoint MUST fail with `plan.instruction_unrecognized`.

#### Scenario: Multi-turn window resolves follow-up references
- **WHEN** a user submits a follow-up turn referencing an earlier turn or adjustment (such as asking to make the image warmer again)
- **THEN** the planner MUST receive the recent conversation window alongside current layer adjustment values so relative edits accumulate rather than regressing.

#### Scenario: Plan step respects the resolved layer
- **WHEN** a user asks in plan mode to scale the person they just edited
- **THEN** the validated plan step MUST target the prior portrait layer by ID, even if a different layer is currently selected
