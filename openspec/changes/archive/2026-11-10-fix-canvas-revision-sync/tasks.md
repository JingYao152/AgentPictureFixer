## 1. Revision commit core

- [x] 1.1 Add a single `commit_revision` service that locks the session row, compares `base_revision_id` with `current_revision_id`, allocates the next revision number under the lock, inserts the revision, and advances the session in one transaction; verify with unit tests covering matching base, stale base, and no mutation on conflict.
- [x] 1.2 Route `PATCH /api/sessions/{session_id}` document updates through `commit_revision`, require `base_revision_id` for document payloads, and leave title-only updates untouched; verify API tests for matching base (200 + new revision), stale base (409), and title-only (200).
- [x] 1.3 Record the base revision when a worker or synchronous plan step starts, and route its completion through `commit_revision`; verify a stale worker run fails with `job.revision_conflict`, leaves the session document unchanged, and keeps its asset.
- [x] 1.4 Add `session.revision_conflict` and `job.revision_conflict` to the error catalogue and frontend messages, update the session schemas, run `pnpm gen:api`, and verify the generated SDK compiles.
- [x] 1.5 Add an Alembic preflight that detects duplicate `(session_id, revision_number)` rows and a migration creating the unique constraint; verify `alembic upgrade head` on a clean database and verify a fixture with duplicates aborts with a clear report.

## 2. Asset authorization

- [x] 2.1 Add an allowed-asset resolver (source + candidates + asset IDs referenced by the current document) and use it in the session asset endpoint; verify a worker-created asset returns 200 and an unrelated asset returns 404.
- [x] 2.2 Apply the resolver and owner check to single export, batch export, and worker input reads; verify cross-user asset access is denied and batch export rejects arbitrary asset IDs.
- [x] 2.3 Add regression tests for the asset endpoint, export paths, and worker reads.

## 3. Frontend reconciliation

- [x] 3.1 Track `serverRevisionId` and `lastSavedDocument` in `useDocumentHistory`; verify with a unit test that a new server revision with no local edits replaces the document and resets history.
- [x] 3.2 Implement the unsaved-edit conflict path: flush the pending save, and on 409 show an in-app choice to load the latest version or explicitly overwrite the remote with the local document; verify neither side changes before the choice.
- [x] 3.3 Trigger reconciliation from `step_completed`, `plan_updated`, and SSE reconnect by refetching the session; verify a worker-created layer appears without reload and its asset URL returns 200.
- [x] 3.4 Add component/integration tests for clean adoption, dirty conflict, and undo history reset after adoption.

## 4. End-to-end verification

- [x] 4.1 Add a concurrency integration test where two document updates derive from the same revision and exactly one succeeds while the other receives 409.
- [x] 4.2 Add an integration test where a user PATCH and a worker completion race; verify the late writer does not overwrite the winner and no duplicate revision number exists.
- [x] 4.3 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck`; verify all pass.
