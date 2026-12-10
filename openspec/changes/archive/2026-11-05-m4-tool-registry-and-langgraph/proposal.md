## Why

Natural language photo editing instructions (such as "Remove background, flip horizontally, and increase warmth and brightness") require reliable, deterministic orchestration across both synchronous in-memory document mutations and asynchronous serverless vision workers. Implementing a centralized `ToolRegistry` with all 21 typed `ToolSpec` schemas alongside a LangGraph multi-step DAG state machine provides parameter validation, cycle prevention, execution boundaries (max 8 steps), and human-in-the-loop (HITL) confirmation for multi-step plans before modifying user canvas states.

## What Changes

- **Unified ToolRegistry**: Define Pydantic v2 argument schemas and metadata for all 21 editing tools (12 `SYNC_DOCUMENT` tools and 9 `ASYNC_WORKER` tools) in `backend/app/tools/`, eliminating hardcoded conditionals.
- **LangGraph Multi-Step Planning Engine**: Implement a LangGraph state machine (`Plan -> Validate -> Execute`) in `backend/app/agent/` converting user prompts into validated Directed Acyclic Graphs (`ExecutionPlan`).
- **DAG Validator & Topological Sequencer**: Validate tool presence in `ToolRegistry`, verify input parameters against Pydantic schemas, detect cyclic dependencies, enforce a maximum limit of 8 steps, and resolve execution order.
- **Human-in-the-Loop (HITL) Confirmation Flow**: Single-step commands execute immediately without interruption; multi-step plans enter `pending_confirm` state, broadcasting a plan summary card to clients and waiting for confirmation (`POST /api/sessions/{session_id}/plans/{plan_id}/confirm`) or cancellation.
- **Step-by-Step Execution Engine**: Execute synchronous tools in-process (<20ms) against the current `LayerDocument` snapshot and dispatch asynchronous tasks to ARQ, relaying step-by-step transitions to Redis Pub/Sub.
- **Frontend Plan Review Card**: Render an interactive step confirmation card in the Dynamic Island AgentBar showing planned steps, allowing one-click approval, modification, or cancellation.

## Capabilities

### New Capabilities

- `tool-registry-and-dag-planner`: Defines the 21 typed `ToolSpec` schemas in `ToolRegistry` and the LangGraph multi-step DAG planning engine with cycle detection, parameter validation, and human-in-the-loop confirmation.

### Modified Capabilities

*(None)*

## Impact

- **Backend Architecture**: Implements `backend/app/tools/` (ToolRegistry and ToolSpecs), `backend/app/agent/` (LangGraph graph, state, and nodes), and `backend/app/api/plans.py` (plan generation and confirmation endpoints).
- **Database**: Populates and advances the `execution_plans` and `tool_runs` tables created in Milestone 1.
- **OpenAPI & Frontend**: Generates TypeScript SDK definitions for plan structures and provides plan confirmation UI in `frontend/src/features/agent-bar/`.
