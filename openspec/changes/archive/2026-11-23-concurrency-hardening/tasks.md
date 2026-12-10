## 1. Connection lifecycle

- [x] 1.1 End `_DbReactRuntime.load_snapshot` with a commit so no pooled connection survives into the model call; verify `cd backend && uv run pytest tests/test_agent_react.py -q` passes.
- [x] 1.2 Add a regression test that records commit order for a multi-iteration ReAct turn (snapshot read → commit → model call → tool commit) and proves the plan-equivalent invariant; verify `cd backend && uv run pytest tests/test_runtime_hardening.py -q`.
- [x] 1.3 Audit the other external-call paths (plan creation, canvas observation, export rendering) for a missing pre-call commit and add a test only where one is missing; verify `cd backend && uv run pytest tests/test_runtime_hardening.py -q`.

## 2. Session execution admission

- [x] 2.1 Add `SESSION_EXECUTION_IN_PROGRESS` to the error catalogue, a `SessionBusyError` carrying the active run and tool, and `ensure_session_execution_slot(db, session_id)` using `pg_advisory_xact_lock` plus an active-run count; verify with a new backend test that two concurrent submissions yield one run and one 409.
- [x] 2.2 Call the admission helper in both direct submission endpoints before inserting the `ToolRun`, preserving the design's lock order; verify the 409 body carries `active_run_id` and `tool_name` in a backend test.
- [x] 2.3 Make plan dispatch defer instead of error when the session slot is busy, and add a `resume_session_plans(db, session_id)` hook called after every terminal run (cron recovery stays the backstop); verify a plan with a ready step waits for a manual run and resumes after it in `cd backend && uv run pytest tests/test_plan_engine.py -q`.
- [x] 2.4 Publish `run_queued` after the run row commits and before returning 202; verify with a test that a subscribed client receives `run_queued` before the run's first `progress` event.
- [x] 2.5 Add the localized `session.execution_in_progress` copy to both locale catalogues; verify `cd frontend && npx @biomejs/biome check src && pnpm exec vitest run --environment jsdom src/i18n` passes.

## 3. Conflict artifact recovery

- [x] 3.1 Track produced asset ids on the worker context and include `produced_asset_ids` in the `job.revision_conflict` params and SSE error event; verify with a worker test that a conflicting run keeps the asset row, writes no revision, and reports the id.
- [x] 3.2 Add the editor action that mounts a reported produced asset as a new raster layer on the latest revision; verify with a component test that the layer is added and saved with the current base revision.
- [x] 3.3 Verify the full conflict path with `cd backend && uv run pytest tests/test_revision_sync.py tests/test_worker.py -q`.

## 4. DAG dispatch serialization

- [x] 4.1 Stop dispatching a revision-writing step while any step of the same plan is in flight or the session slot is busy; verify `cd backend && uv run pytest tests/test_plan_engine.py -q` covers two independent asynchronous steps dispatching in sequence.
- [x] 4.2 Add a scenario test that a synchronous step ready during an in-flight run remains undispatched and runs after the run settles; verify the same plan-engine suite.
- [x] 4.3 Confirm cancellation still settles waiting steps correctly; verify `cd backend && uv run pytest tests/test_plans.py -q`.

## 5. Revision announcements

- [x] 5.1 Add `publish_revision_updated` and call it after commit in every revision writer (session PATCH, revert, worker completion, ReAct commit, plan sync step); verify a test asserts exactly one announcement per new revision for each writer.
- [x] 5.2 Handle `revision_updated` in `useSSE` and the editor: clean documents adopt, dirty documents keep local state and show conflict resolution, own saves are ignored; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/useSSE.test.tsx src/pages/editor/__tests__/StudioEditorPage.test.tsx`.
- [x] 5.3 Confirm snapshot replay and existing event types are unchanged; verify `cd backend && uv run pytest tests/test_events.py -q`.

## 6. Single-flight persistence

- [x] 6.1 Persist only committed history entries so slider and text previews never trigger a save; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/useDocumentHistory.test.tsx`.
- [x] 6.2 Queue one trailing save while a request is in flight, using the returned revision id as the next base; verify a test with a delayed first response produces exactly one trailing request and no conflict.
- [x] 6.3 Surface a conflict only when the server revision is not this editor's own last save; verify the conflict test cases in the same suite.

## 7. Integration verification

- [x] 7.1 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and require a clean result.
- [x] 7.2 Run `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm test` and require a clean result.
- [x] 7.3 Manually verify with two editor tabs on one session and throttled network: only one save is in flight, overlapping edits produce no conflict dialog, a second tab adopts the new revision, and a second async submission is rejected with the active task named.
