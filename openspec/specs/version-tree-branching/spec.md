# version-tree-branching Specification

## Purpose
Defines multi-branch revision trees, optimistic branch checkout/forking, branch-safe undo/redo synchronization, and accessible version tree inspection.

## Requirements

### Requirement: Collision-Free Multi-Branch Revision Commits and Forking
`revisions` SHALL add `branch_name` (default `"main"`), `is_branch_root` (default `false`), and `ix_revisions_session_branch`. Inside the `EditSession` `FOR UPDATE` lock, `commit_revision` SHALL allocate `revision_number` via `SELECT COALESCE(MAX(revision_number), -1) + 1 FROM revisions WHERE session_id = :sid`. `POST /api/sessions/{session_id}/revisions/{revision_id}/branch` SHALL fork a branch-root revision and broadcast `revision_updated`.

#### Scenario: Fork a new branch from a historical revision and commit subsequent edits
- **WHEN** an authenticated user forks `"warm-tone"` from revision `#1` while `main` is at `#4`, and then commits an edit on `"warm-tone"`
- **THEN** the fork MUST create revision `#5` (`parent_revision_id=rev_1_id`, `branch_name="warm-tone"`, `is_branch_root=true`) and the subsequent edit MUST allocate revision `#6` without triggering `uq_revisions_session_revision_number` `500` errors, preserving `#2`–`#4` on `main`.

#### Scenario: Reject blank or invalid branch names
- **WHEN** a client sends an empty or whitespace-only `branch_name` to `/revisions/{revision_id}/branch`
- **THEN** the API MUST reject the request with `422` and error code `revision.branch_invalid` or `request.validation_failed`.

### Requirement: Multi-Branch Revert Boundaries and Tree Checkout
Implicit undo (`revert_to_revision` without an explicit target) and `_effective_revision` SHALL stay within the active branch and stop at `is_branch_root=true` (`NoPriorRevisionError`). The API SHALL expose `GET /api/sessions/{session_id}/revisions/tree` and `POST /api/sessions/{session_id}/revisions/{revision_id}/checkout` to inspect and switch branches without deleting revisions. Both `get_revision_tree` and metadata path traversal inside `revert_to_revision` SHALL defer `Revision.document` (`defer(Revision.document)`) so full `LayerDocument` JSONB payloads are not transferred when building the tree or resolving the revert target; only the resolved target revision's `document` SHALL be loaded to clone into the forward revert revision.

#### Scenario: Implicit undo stops cleanly at a branch root
- **WHEN** the active revision is a branch root (`is_branch_root=true`) on `"warm-tone"` and the user triggers an implicit undo
- **THEN** `revert_to_revision` MUST traverse revision lineage using deferred metadata rows (`defer(Revision.document)`), raise `NoPriorRevisionError`, and MUST NOT silently revert onto `"main"`, loading `Revision.document` only for the single resolved target revision when a prior revision exists.

#### Scenario: Revision tree query defers LayerDocument JSONB payloads
- **WHEN** `get_revision_tree` builds the DAG for a session with multiple revisions and branches
- **THEN** the SQL query MUST defer `Revision.document` and select only lightweight metadata columns while returning the exact `RevisionTreeResponse` structure.

#### Scenario: Switch active branch via checkout and edit safely
- **WHEN** the user calls `POST /api/sessions/{session_id}/revisions/{rev_1_id}/checkout` on a session whose max revision is `#4` and then commits a new edit
- **THEN** checkout MUST switch `session.current_revision_id` to `rev_1_id` without deleting revisions `#2`–`#4`, and the subsequent edit MUST allocate revision `#5`.

### Requirement: Accessible Version Tree Panel and Branch-Safe Local Undo Stack
`VersionTreePanel` SHALL render the revision DAG with branch lanes, `aria-current="true"` on the active node, keyboard navigation (`ArrowUp`/`ArrowDown`, `Enter`/`Space`), EN/ZH i18n, checkout, and "Fork Branch". Upon `/branch` or `/checkout`, `useDocumentHistory.ts` SHALL reset its local undo/redo stack to prevent cross-branch undo.

#### Scenario: Branch checkout resets local undo stack
- **WHEN** the user performs local edits on `"main"`, checks out `"warm-tone"` via `VersionTreePanel`, and presses Undo
- **THEN** `useDocumentHistory` MUST have cleared its pre-switch local undo stack so no `"main"` mutations are replayed onto `"warm-tone"`.

### Requirement: Strict Branch Name Validation and Uniqueness
The revision service SHALL reject control characters in branch names, reject forking with the reserved `"main"` branch name, and enforce per-session branch name uniqueness under the session row lock using a lightweight `SELECT 1 FROM revisions WHERE session_id = :sid AND branch_name = :name LIMIT 1` existence query backed by `ix_revisions_session_branch`, without loading full revision history or JSONB documents.

#### Scenario: Reject control characters, reserved main, or duplicate branch name
- **WHEN** a caller forks a branch with `\n`/`\r`/`\x00`, `"main"`, or an existing branch name in the same session
- **THEN** `fork_revision_branch` MUST check duplicates via a lightweight `SELECT 1 ... LIMIT 1` query against `(session_id, branch_name)` without loading `Revision.document` and MUST raise `InvalidBranchNameError`.

#### Scenario: Invalid or duplicate branch names rejected and covered by unit tests
- **WHEN** a caller forks a revision with control characters, `"main"`, or an already-existing branch name in the same session
- **THEN** `revision_svc` MUST reject each path with a validation or conflict error without mutating session revisions.

### Requirement: Version Tree Token Styling and Cache Consistency
`VersionTreePanel.tsx` SHALL render branch badge and highlight backgrounds using CSS `color-mix()` and semantic theme tokens (no `${var}22` hex-suffix concatenation or hardcoded hex colors), SHALL use valid Tailwind spacing utilities (`py-0.5`), SHALL invalidate `["revision-tree", sessionId]` consistently across every revision-mutating flow including candidate application (`applyCandidate`), SHALL reset undo history plus selection cache on revert, SHALL guard branch checkout and forking against unsaved local edits and concurrent clicks while flushing, SHALL pass the post-flush `expected_revision_id` into checkout, and SHALL isolate superseded in-flight `PATCH` requests from new-branch edits via `branchEpochRef`.

#### Scenario: Revision writes and reverts keep version tree and undo stack synchronized
- **WHEN** a document edit, agent update, or revision revert succeeds
- **THEN** `["revision-tree", sessionId]` is invalidated, and revert also resets local undo history and invalidates `["selection", sessionId]`

#### Scenario: Applying a generated candidate refreshes the version tree
- **WHEN** a user selects and applies a candidate revision in `StudioEditorPage` via `applyCandidate`
- **THEN** the editor MUST invalidate both `["revisions", sessionId]` and `["revision-tree", sessionId]` so `VersionTreePanel` reflects the new revision immediately.

#### Scenario: Switching branches while dirty or with in-flight PATCH does not drop edits or raise false 409
- **WHEN** a user triggers branch checkout or fork while `history.isDirty` or an earlier branch's `PATCH` request is in flight
- **THEN** the editor MUST flush or prompt before switching branches, MUST send the post-flush `expected_revision_id` on checkout, MUST ignore any 409/error response from a superseded prior-branch `PATCH` after `resetHistoryForBranchSwitch`, and MUST still persist new edits made immediately on the switched branch.

### Requirement: Lightweight Recent Revision Summaries and Future Delta Storage Contract
`revision_svc` SHALL expose `list_recent_revision_summaries(db, session_id, limit=5)` returning the most recent `limit` revisions ordered by `revision_number DESC` with `defer(Revision.document)` so downstream consumers (such as Agent context assembly and compact history panels) avoid loading `LayerDocument` JSONB blobs. The revision design SHALL remain forward-compatible with Keyframe + RFC 6902 JSON Patch delta storage for future storage compression waves.

#### Scenario: Fetch recent revision summaries without loading document JSONB
- **WHEN** `list_recent_revision_summaries(db, session_id, limit=5)` is called on a session containing 20 revisions
- **THEN** it MUST return at most 5 `Revision` records ordered by `revision_number DESC` with `Revision.document` deferred from the SQL projection.
