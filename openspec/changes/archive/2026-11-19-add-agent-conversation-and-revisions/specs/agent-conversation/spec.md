## Purpose

Provides persistent multi-turn conversational editing threads per session, atomic turn persistence, intent routing between conversational replies and DAG plans, and non-ping-pong revision revert semantics.

## ADDED Requirements

### Requirement: Persistent Session Conversation Thread
The system SHALL persist user prompts, assistant replies, and plan references as ordered `AgentMessage` records scoped to an `EditSession`. Clients SHALL be able to retrieve the ordered conversation history via `GET /api/sessions/{session_id}/agent/messages` and submit a new conversational turn via `POST /api/sessions/{session_id}/agent/turns`.

#### Scenario: Retrieve ordered conversation history
- **WHEN** an authenticated session owner requests `GET /api/sessions/{session_id}/agent/messages`
- **THEN** the system MUST return all persisted messages for that session in ascending creation order, embedding any linked `ExecutionPlan` summary.

#### Scenario: Unauthorized session conversation access rejected
- **WHEN** a user requests or posts conversation turns for a session owned by another user
- **THEN** the system MUST reject the request with `session.not_found` without exposing messages.

### Requirement: Atomic Turn Persistence Across External Model Calls
When processing `POST /api/sessions/{session_id}/agent/turns`, the system SHALL release any database transaction before invoking the planning model and SHALL persist the user message, any generated `ExecutionPlan`, and the assistant message in a single atomic transaction after the model responds. If the planning model fails and no deterministic fallback applies, no orphaned user message SHALL remain persisted.

#### Scenario: Successful turn persists user and assistant messages atomically
- **WHEN** a user submits a valid turn and the planner produces a reply or plan
- **THEN** the database MUST contain both the user message and the assistant message (plus the linked plan when applicable) after the request completes.

#### Scenario: Failed turn leaves no orphaned user message
- **WHEN** the planning model fails and deterministic fallback cannot map the instruction
- **THEN** the system MUST return an error response and MUST NOT persist an orphaned user message without a paired response.

### Requirement: Intent Routing Between Conversational Reply and Plan Execution
The planning engine SHALL distinguish four explicit outcomes: `plan` (tool calls produced), `reply` (valid conversational answer, diagnosis, or clarification without tool calls), `unsupported` (out-of-domain request), and `unavailable` (model unconfigured or transport failure). A `reply` outcome MUST be persisted as an assistant message without invoking deterministic keyword fallback or creating an `ExecutionPlan`. An `unsupported` outcome MUST return a polite refusal on `/agent/turns` while preserving `plan.instruction_unrecognized` on `POST /api/sessions/{session_id}/plans`.

#### Scenario: Advisory question returns conversational reply without plan
- **WHEN** a user asks an advisory or diagnostic question (such as asking what adjustments would improve the image) and the model responds without tool calls
- **THEN** `/agent/turns` MUST persist and return an assistant reply with `plan: null` and MUST NOT fall back to deterministic keyword rules.

#### Scenario: Out-of-domain request preserves plan endpoint rejection
- **WHEN** a user submits an out-of-domain request (such as writing a poem or resume) to `POST /api/sessions/{session_id}/plans`
- **THEN** the endpoint MUST fail with `plan.instruction_unrecognized`.

#### Scenario: Multi-turn window resolves follow-up references
- **WHEN** a user submits a follow-up turn referencing an earlier turn or adjustment (such as asking to make the image warmer again)
- **THEN** the planner MUST receive the recent conversation window alongside current layer adjustment values so relative edits accumulate rather than regressing.
