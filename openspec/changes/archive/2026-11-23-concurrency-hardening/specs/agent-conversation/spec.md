# agent-conversation Delta

## MODIFIED Requirements

### Requirement: Atomic Turn Persistence Across External Model Calls

When processing `POST /api/sessions/{session_id}/agent/turns`, the system SHALL release any database transaction before invoking any external model, including every planning-model call and every ReAct reason or observation call. It SHALL persist the user message, any generated `ExecutionPlan`, and the assistant message in a single atomic transaction after the model responds. If the model fails and no deterministic fallback applies, no orphaned user message SHALL remain persisted.

#### Scenario: Successful turn persists user and assistant messages atomically

- **WHEN** a user submits a valid turn and the planner produces a reply or plan
- **THEN** the database MUST contain both the user message and the assistant message (plus the linked plan when applicable) after the request completes.

#### Scenario: Failed turn leaves no orphaned user message

- **WHEN** the planning model fails and deterministic fallback cannot map the instruction
- **THEN** the system MUST return an error response and MUST NOT persist an orphaned user message without a paired response.

#### Scenario: ReAct iteration holds no database connection during a model call

- **WHEN** a ReAct turn executes one or more reasoning iterations, with or without an intervening tool commit
- **THEN** no database connection SHALL remain checked out while any model call is in flight, so unrelated API requests can still acquire a pooled connection.
