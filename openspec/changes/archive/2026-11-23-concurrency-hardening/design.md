## Context

See `proposal.md` for motivation. The relevant current state:

- `EditSession.current_revision_id` is the only document pointer. Every writer calls `commit_revision`, which locks the session row and rejects a base that no longer matches (`app/services/revision_svc.py`).
- The API and the ARQ worker are separate processes with separate SQLAlchemy pools (`app/core/database.py`, `app/worker/worker.py:startup`). A connection checked out in one is invisible to the other.
- Session events flow through Redis Pub/Sub with a database snapshot replay on connect (`app/api/events.py`). Only tool progress and plan updates are published today.
- The ReAct runtime reuses the request-scoped `AsyncSession`; `load_snapshot` reads without committing and then the model call runs (`app/services/agent_svc.py:138`, `app/agent/react.py:1084`).
- Plan dispatch creates `ToolRun` rows from `PlanService.advance_plan` and can dispatch several independent ready steps in successive recursive calls.

## Goals / Non-Goals

**Goals:**

- No pooled database connection is checked out while any external model or provider call is in flight.
- At most one active asynchronous run per session, enforced across direct submissions, plan dispatch, and MCP clients.
- A run that loses a revision race leaves its produced assets discoverable so the result is not repurchased.
- Revision-writing plan steps never run concurrently with an in-flight run.
- An editor never conflicts with its own overlapping saves.
- Other tabs learn about revisions without polling or guessing.

**Non-Goals:**

- Making provider and user semaphores shared across replicas; the current deployment is single-replica per process and that constraint is documented, not removed.
- Interrupting an upstream provider call when a run is cancelled.
- Semantic or field-level merging of two diverging documents.
- Running independent DAG branches in parallel.

## Decisions

### 1. Release the connection inside `load_snapshot`

`_DbReactRuntime.load_snapshot` ends with `await self._db.commit()` after building the snapshot. The plan path already commits before model calls; this makes the ReAct path match the documented contract.

- Alternative: open a short-lived session for snapshot reads. Rejected because it complicates transaction identity and event ordering for no additional guarantee; a read-only commit ends the transaction cleanly.
- The `act` node calls `load_snapshot` again; the same commit prevents a transaction from surviving into the next reason call when the tool does not commit.

### 2. Enforce admission with a session-scoped advisory lock

Add `ensure_session_execution_slot(db, session_id)` next to the existing queue-slot guard: take `pg_advisory_xact_lock` on the session id, count `ToolRun` rows in `queued`/`running`, and raise `SessionBusyError` with the active run when the count is non-zero. The direct-submission transaction inserts the new run only after the check, so the lock and insert commit together.

- Alternative: a partial unique index on `(session_id)` for active statuses. Rejected because it needs a migration that would fail on any pre-existing duplicates, and it would turn a plan step that should wait into an error.
- All `ToolRun` creators call the helper: direct tool and generation endpoints, and plan dispatch (which treats busy as "wait", see decision 3).
- Lock order is fixed to plan row → session gate → session row → user quota. `ensure_queue_slot` keeps its own user lock; deadlocks are still possible in theory and are left to PostgreSQL's deadlock detector plus the existing request error path.

Rejected state: an in-memory semaphore in the API. It does not cover the worker or a second API process.

### 3. Plan dispatch waits; a terminal run resumes waiting plans

When `advance_plan` finds a ready step but the session has an active run, it persists the plan as `running` with the step still pending and returns without dispatching. After every terminal run, the worker calls a new `resume_session_plans(db, session_id)` that advances running plans for that session. The existing one-minute `recover_plans` cron remains the backstop for a missed wake-up.

While any step of the current plan is queued or running, no further revision-writing step from that plan is dispatched. This is stronger than "one async step" and also protects synchronous steps from advancing the revision under an in-flight run.

- Alternative: fail the step on a busy session. Rejected because a manually started task would fail an otherwise valid plan.
- Alternative: a Redis wake channel per session. Deferred; the worker already has the session id at terminal time and can call the resume helper directly.

### 4. Announce queued runs after commit

`run_queued` uses the same envelope as progress events (`event_type`, `session_id`, `tool_run_id`, `tool_name`, `status: "queued"`, `progress: 0`). It is published after the run row commits and before the HTTP 202 is returned. Reconnect replay already lists queued runs, so no snapshot change is needed.

### 5. Preserve artifacts by tracking them in the worker context

`_WorkerContext` gains `produced_asset_ids: list[uuid.UUID]`; `_save_asset` appends to it. On `RevisionConflictError`, the existing "commit assets before raising" behavior stays, and the failure `error_params` adds `produced_asset_ids`. The same list goes into the SSE error event and the persisted `ToolRun`.

Recovery reuses the existing client document path: the frontend can add the asset as a new raster layer at the latest revision and save normally. No new endpoint is introduced.

### 6. Publish `revision_updated` after every commit

Add `publish_revision_updated(redis, session_id, revision)` and call it after the transaction commits in each revision writer: session PATCH, revert, worker completion, ReAct `commit_document`, and plan synchronous steps. The event carries `session_id`, `revision_id`, and `revision_number`.

Clients dedupe by revision id. A client whose document equals its last persisted state adopts the revision; a dirty client keeps its document and raises the existing conflict resolution. The tab that produced the revision ignores the announcement because it matches `lastSavedRevisionId`.

- Alternative: a SQLAlchemy `after_commit` hook. Rejected because it would need Redis access and event-loop context inside ORM events, and would fire for reads or rollbacks that are not document revisions.
- Risk of a missed call site is mitigated by a test that exercises each revision writer and asserts exactly one announcement per new revision.

### 7. Single-flight persistence in the editor

`useDocumentHistory` keeps two refs: the in-flight promise (or a boolean) and the latest committed document. The save effect only reacts to committed history entries, never to a preview. When a save is in flight, a new committed document is stored as pending; on success, the pending document is sent once with the revision id returned by the previous save. On failure, the state becomes failed and the pending document is kept for retry. A 409 is only surfaced when the returned current revision differs from this hook's own last saved revision.

### 8. New error code and localized copy

Add `SESSION_EXECUTION_IN_PROGRESS = "session.execution_in_progress"` to the catalogue and both locale catalogues. The backend rejection includes `active_run_id` and `tool_name`; the client resolves it through the existing error path.

## Risks / Trade-offs

- **One long task blocks a session's plan.** → The API shows queued/active status; the user can cancel the active run; other sessions remain parallel.
- **Advisory-lock ordering can deadlock with quota or plan locks.** → Fixed acquisition order and PostgreSQL deadlock rollback; requests return the existing transient error path.
- **A revision writer forgets to announce.** → Central helper plus a test per writer; clients still converge on window focus via the existing session query.
- **Cross-tab adoption discards a clean tab's local undo stack.** → Only clean clients adopt; dirty clients keep their history and are prompted.
- **A busy plan can wait up to the cron interval if the resume hook misses.** → The backstop already exists; the hook is best-effort and idempotent.
- **Existing duplicate active runs at deploy time are not cleaned up.** → They finish under current behavior; the gate applies to new submissions only.

## Migration Plan

1. No database migration; admission uses an advisory lock and existing indexes.
2. Deploy API and worker together so the new event and code are emitted and handled in the same release. The event and error code are additive, so an older client degrades to the current behavior.
3. Roll back by reverting the release; no persisted state depends on the new fields.

## Open Questions

None that affect the specs or the task order.
