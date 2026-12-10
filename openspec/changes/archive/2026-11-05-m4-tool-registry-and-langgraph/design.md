## Context

Natural language editing commands (such as "Remove background, horizontal flip, and boost warm highlights") involve multi-step transformations spanning both instantaneous document manipulations (`SYNC_DOCUMENT`) and long-running GPU operations (`ASYNC_WORKER`). Milestone 1 defined the `execution_plans` and `tool_runs` tables, Milestone 2 built the 60FPS client workspace, and Milestone 3 established the ARQ background worker and SSE event streaming. Milestone 4 constructs the planning brain: a typed registry for all 21 tools and a LangGraph state machine orchestrating DAG generation, validation, cycle detection, and Human-in-the-Loop (HITL) execution.

## Goals / Non-Goals

**Goals:**
- Implement the centralized `ToolRegistry` with typed `ToolSpec` definitions and Pydantic v2 argument schemas for all 21 editing tools.
- Implement the LangGraph DAG state machine (`Plan -> Validate -> Execute`) managing `ExecutionPlan` lifecycle states (`pending_confirm`, `running`, `completed`, `failed`, `cancelled`).
- Build the DAG plan validator: verify tool existence, validate input parameter schemas, detect cyclic dependencies via topological sort, and enforce a maximum step limit of 8.
- Implement Human-in-the-Loop (HITL): single-step plans execute automatically; multi-step plans enter `pending_confirm` and require user approval (`POST /api/sessions/{session_id}/plans/{plan_id}/confirm`).
- Provide an execution engine that executes synchronous tools in-process (<20ms) and dispatches asynchronous tools to ARQ, emitting SSE step transitions.
- Build frontend plan review card in the Dynamic Island AgentBar showing step breakdown with one-click confirmation and cancellation.

**Non-Goals:**
- Real SAM-2 ONNX point-click segmentation in browser — deferred to Milestone 5.
- Real cloud provider billing/API keys — deferred to Milestone 5.

## Decisions

### 1. Centralized 21-Tool Registry (`ToolRegistry`)
- **Decision**: Define a single source of truth for all tools in `backend/app/tools/registry.py`. Each tool defines:
  ```python
  class ToolSpec(BaseModel):
      name: str
      category: Literal["geometry", "color", "layer", "segmentation", "inpaint", "generate"]
      execution_mode: Literal["SYNC_DOCUMENT", "ASYNC_WORKER"]
      description: str
      params_schema: type[BaseModel]
      handler: Callable[..., Any] | None = None
  ```
- **Rationale**: Eliminates ad-hoc `if-else` dispatching and allows the LangGraph planner, API endpoints, and validation guards to share identical tool schemas and docstrings.

### 2. LangGraph State Machine Architecture
- **Decision**: Construct a LangGraph `StateGraph(PlanState)`:
  - `PlanState`: `session_id`, `user_prompt`, `base_revision_id`, `plan_id`, `steps`, `status`, `error`.
  - **Plan Node**: Translates natural language prompt into an ordered list of `DAGStep` objects with unique `step_id`, `tool_name`, `input_params`, and `depends_on`.
  - **Validate Node**: Validates tool availability, verifies parameter types, applies topological sort (Kahn's algorithm) to guarantee an acyclic graph, and checks that `len(steps) <= 8`.
  - **Conditional Router**:
    - If `len(steps) == 1`: transitions directly to `Execute Node`.
    - If `len(steps) > 1`: sets status to `pending_confirm` and pauses at `Confirm Node` (yielding execution control until confirmed).
  - **Execute Node**: Iterates over topologically sorted steps, executing synchronous tools in-process and dispatching asynchronous tools to ARQ.

### 3. Topological Sorting & Cycle Detection
- **Decision**: Implement in-degree dependency tracking using Kahn's algorithm:
  - Calculate in-degree for every `step_id`.
  - Queue steps with 0 in-degrees.
  - Dequeue and decrement neighbor in-degrees.
  - If the count of sorted steps does not match total steps, a cycle is present, and the validator rejects the plan with `CyclicDependencyError`.

### 4. Human-in-the-Loop (HITL) Execution Confirmation REST API
- **Decision**: Provide plan management routes:
  - `POST /api/sessions/{session_id}/plans`: Generates and validates a DAG plan.
  - `POST /api/sessions/{session_id}/plans/{plan_id}/confirm`: Authorizes and begins execution of a `pending_confirm` plan.
  - `POST /api/sessions/{session_id}/plans/{plan_id}/cancel`: Rejects and cancels a proposed plan.
- **Rationale**: Prevents destructive or unwanted multi-step modifications without human review, while preserving frictionless instant execution for simple single-step commands.

## Risks / Trade-offs

- **[Risk] Partial Plan Failure Leaving Inconsistent State**: If step 3 of a 5-step plan fails, what happens to steps 1 and 2?
  - *Mitigation*: Each step produces an immutable `Revision` node linked to its predecessor. Completed steps remain valid snapshots in PostgreSQL; the failed step halts downstream execution and records `error_message`, allowing the user to undo or retry without data corruption.
- **[Risk] Complex Dependency Deadlocks**: Users could prompt incompatible operations.
  - *Mitigation*: Validation node checks prerequisite layers and asset presence before allowing execution to proceed.
