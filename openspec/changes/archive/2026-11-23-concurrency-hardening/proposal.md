## Why

Every writer to a session serializes on one `current_revision_id` pointer, but the system currently lets an LLM turn hold a pooled database connection across model calls, lets multiple asynchronous tasks race toward the same revision, and discards a completed provider result when the user edits during the run. Under real concurrency this surfaces as global 503s, paid work thrown away, and conflict dialogs caused by the editor's own overlapping saves.

## What Changes

- **ReAct turns release the database connection before every external model call**, including the first iteration and each subsequent loop iteration, matching the guarantee already documented and tested for the plan path. **BREAKING** for nothing user-visible; it restores the stated contract.
- **Session-scoped execution admission**: at most one queued or running asynchronous tool run per session. A second submission is rejected with a stable `session.execution_in_progress` error carrying the active run id instead of queuing an inevitably conflicting run. **BREAKING** for clients that relied on submitting parallel runs to one session.
- **Queued runs are announced**: a submitted run becomes visible to the editor and other session subscribers as `queued` before the worker claims it, through a `run_queued` event plus the existing snapshot replay.
- **Conflict artifact recovery**: when a worker cannot apply its result because the session advanced, the produced assets stay registered and the failure payload includes `produced_asset_ids`, so the client can apply the result to the latest revision instead of paying for the provider again.
- **DAG dispatch serializes asynchronous steps**: at most one asynchronous step runs per plan at a time; independent branches queue behind it instead of racing to commit the same base revision.
- **Client autosave is single-flight**: at most one document PATCH is in flight per editor; trailing edits coalesce and are resent with the returned revision id, and transient gesture previews are never persisted. An editor no longer conflicts with itself.
- **Cross-client revision announcements**: every revision commit broadcasts `revision_updated` on the session channel. Clean clients adopt the new revision silently; clients with unsaved edits keep the existing explicit conflict resolution.

## Capabilities

### New Capabilities

- `client-revision-sync`: serialized document persistence within one editor and revision adoption across tabs or clients sharing a session.

### Modified Capabilities

- `agent-conversation`: the atomic-turn contract now requires that no database connection is checked out during any external model call of a ReAct turn, not only during plan generation.
- `async-pipeline-and-provider`: adds session-scoped admission, a queued-state event, and conflict-time artifact recovery with `produced_asset_ids`.
- `tool-registry-and-dag-planner`: asynchronous plan steps are dispatched one at a time per plan even when several become ready together.
- `error-contract`: adds `session.execution_in_progress` and extends revision-conflict parameters with produced asset ids.

## Impact

- Backend: `app/services/agent_svc.py` and `app/agent/react.py` (connection release), `app/worker/worker.py` (queued announcement, conflict payload), `app/services/plan_svc.py` (serialized dispatch), `app/api/sessions.py` (admission rejection), `app/services/revision_svc.py` and event helpers (`revision_updated`), `app/core/errors.py`.
- API: one new 409 error code, one new SSE event type, extended `params` on `job.revision_conflict`; no schema migration.
- Frontend: `useDocumentHistory` (single-flight persistence), `useSSE` (revision adoption), conflict/dirty handling in the editor.
- Operational: provider and user semaphores remain process-local. This change documents the single-replica assumption; a shared limiter is a separate follow-up needed only when the API or worker scales horizontally.
- Not included: interrupting an in-flight provider call on cancellation. Cancellation keeps its current "discard result at the next guarded write" semantics.
