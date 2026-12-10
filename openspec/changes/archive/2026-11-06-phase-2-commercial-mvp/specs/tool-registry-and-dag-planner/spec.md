## MODIFIED Requirements

### Requirement: Human-in-the-Loop (HITL) Execution Confirmation
For plans containing more than 1 step, the system MUST pause execution in state `pending_confirm` and return or broadcast a plan proposal. The frontend `AgentBar` SHALL render the spring-animated `PlanReviewCard` displaying the proposed DAG steps, input arguments, and dependencies. The plan SHALL NOT execute until an authorized user sends confirmation via `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`. Single-step plans SHALL execute immediately without pause.

#### Scenario: Multi-step plan confirmation gate
- **WHEN** a plan with 2 or more steps is validated
- **THEN** the system MUST set plan status to `pending_confirm`, emit a `plan_proposed` event via SSE, and wait for client confirmation.

#### Scenario: Client confirmation triggers plan execution
- **WHEN** the user approves the proposed plan in `PlanReviewCard` and sends `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`
- **THEN** the engine MUST transition plan status to `running` and begin topological DAG step execution.

#### Scenario: Single-step auto execution
- **WHEN** a plan with exactly 1 step is validated
- **THEN** the system MUST immediately transition to execution without requiring manual user confirmation.
