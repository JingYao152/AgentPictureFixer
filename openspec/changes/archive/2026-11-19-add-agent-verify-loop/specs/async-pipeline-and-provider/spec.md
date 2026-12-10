## ADDED Requirements

### Requirement: Agent Message SSE Event and Verification Worker Job
`WorkerSettings.functions` SHALL register `verify_plan_job` alongside `execute_tool_job`. The session SSE stream (`GET /api/sessions/{session_id}/events`) SHALL forward `event_type: "agent_message"` envelopes published on `session:{session_id}:events`, carrying the persisted `AgentMessage` payload and a `revision_updated` boolean indicating whether the client should refresh the session document.

#### Scenario: Verification emits agent_message SSE event
- **WHEN** `verify_plan_job` persists a `verify` message (with or without a synchronous refinement revision)
- **THEN** it MUST publish an `agent_message` event on `session:{session_id}:events` with `revision_updated: true` when a refinement revision was committed and `false` otherwise.

#### Scenario: Client refreshes canvas when revision_updated is true
- **WHEN** the frontend SSE listener receives an `agent_message` event with `revision_updated: true`
- **THEN** it MUST invalidate both the conversation messages query and the session document query so the canvas reflects the refined revision.
