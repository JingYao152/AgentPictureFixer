## Context

Revisions are full `LayerDocument` JSONB snapshots. Four writers currently create them: session creation (R0), user PATCH, worker completion, and synchronous plan steps. None compares the base revision; `revisions` has no `(session_id, revision_number)` uniqueness. The frontend initializes `useDocumentHistory` once from `session.document` and only invalidates the session query on completion events. Session asset serving is limited to `source_asset_id` and `candidate_asset_ids`. See `proposal.md` for motivation.

## Goals / Non-Goals

**Goals:**
- One atomic revision-commit path with base-revision validation for every writer.
- Worker and plan results become visible and loadable without refresh.
- Concurrent writers never silently overwrite each other; the loser gets a stable conflict.
- Asset access is least-privilege and closes cross-user reads.

**Non-Goals:**
- Real-time collaborative editing, CRDTs, or automatic three-way merge.
- A revision history/browse UI (separate change).
- Changing the `LayerDocument` schema or layer semantics.

## Decisions

### 1. Serialize commits with a session row lock plus base check

Every writer calls a single `commit_revision(db, session_id, base_revision_id, document, ...)` that:
1. `SELECT ... FOR UPDATE` the `EditSession`.
2. Compares `current_revision_id` with `base_revision_id`.
3. On mismatch, returns a conflict without touching the document.
4. On match, computes `revision_number = max + 1` under the lock, inserts the revision, and updates `current_revision_id` in the same transaction.

**Alternative considered:** optimistic `UPDATE ... WHERE current_revision_id = :base`. It is shorter but still needs a separate revision-number allocation and unique-conflict retry. The row lock gives one code path, guarantees number uniqueness without retry, and is held only for the insert (no external calls inside). Add the unique constraint as a backstop.

### 2. Worker/plan conflict policy: fail, keep the asset

A worker finishing against a stale base must not merge automatically. It marks the run `failed` with `job.revision_conflict` and keeps the produced asset addressable for an explicit retry. Automatically rebasing a task result onto a newer document risks compositing the wrong layers; explicit retry is safer and simpler.

### 3. Asset authorization by document reference, not a new ACL table

A helper resolves the allowed asset set: source asset, candidate assets, and every `asset_id` referenced by the current document. Session asset serving and export both use it; worker input reads additionally verify `asset.user_id`. Batch export is restricted to the same set, closing the current arbitrary-ID read. **Alternative:** a per-asset ACL table — unnecessary for a single-owner session model.

### 4. Frontend reconciliation and explicit conflict resolution

`useDocumentHistory` tracks `serverRevisionId` and `lastSavedDocument`. When the session query reports a new revision:
- If the local document equals `lastSavedDocument` (no unsaved changes), replace it and reset local history.
- If local edits are pending, flush the pending save against the old base; on conflict, refetch the room document and show an in-app choice: "载入最新版本" (discard unsaved local edits) or "覆盖远端" (explicitly resubmit the local document against the new base). No side is overwritten before the choice.
- Completion/plan events trigger session refetch, which drives the same reconciliation.

This deliberately stops at explicit resolution rather than a layer-level merge; the 500ms autosave debounce keeps the dirty window small, and correctness beats cleverness.

### 5. Assets served by session endpoint, no URL rewrite

The session asset endpoint already produces the URL the canvas uses. Extending its allowed set avoids touching every layer renderer or introducing a second URL scheme.

## Risks / Trade-offs

- [Row lock contention on hot sessions] → Lock scope is a single insert/update; no external calls; conflicts return 409 quickly.
- [Worker result lost on conflict] → Asset is retained and the run exposes the conflict; retry is explicit. A later UI can offer "应用结果到最新版本".
- [Unique constraint fails on existing duplicate data] → Migration preflight detects duplicates and aborts with a report instead of silently guessing.
- [Explicit "覆盖远端" can drop remote changes] → It is user-chosen and clearly labeled; default action is load-latest.

## Migration Plan

1. Preflight SQL reports duplicate `(session_id, revision_number)` rows; if any, renumber in a reviewed data migration before adding the constraint.
2. Alembic adds the unique constraint.
3. Deploy backend that requires `base_revision_id`; regenerate the frontend SDK and deploy the matching client together.
4. Rollback: drop the constraint and revert the client. Old clients cannot write until updated because of the new required field.

## Open Questions

无。
