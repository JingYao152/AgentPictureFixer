## ADDED Requirements

### Requirement: Collision-Free Multi-Branch Revision Commits and Forking
`revisions` SHALL add `branch_name` (default `"main"`), `is_branch_root` (default `false`), and `ix_revisions_session_branch`. Inside the `EditSession` `FOR UPDATE` lock, `commit_revision` SHALL allocate `revision_number` via `SELECT COALESCE(MAX(revision_number), -1) + 1 FROM revisions WHERE session_id = :sid`. `POST /api/sessions/{session_id}/revisions/{revision_id}/branch` SHALL fork a branch-root revision and broadcast `revision_updated`.

#### Scenario: Fork a new branch from a historical revision and commit subsequent edits
- **WHEN** an authenticated user forks `"warm-tone"` from revision `#1` while `main` is at `#4`, and then commits an edit on `"warm-tone"`
- **THEN** the fork MUST create revision `#5` (`parent_revision_id=rev_1_id`, `branch_name="warm-tone"`, `is_branch_root=true`) and the subsequent edit MUST allocate revision `#6` without triggering `uq_revisions_session_revision_number` `500` errors, preserving `#2`–`#4` on `main`.

#### Scenario: Reject blank or invalid branch names
- **WHEN** a client sends an empty or whitespace-only `branch_name` to `/revisions/{revision_id}/branch`
- **THEN** the API MUST reject the request with `422` and error code `revision.branch_invalid` or `request.validation_failed`.

### Requirement: Multi-Branch Revert Boundaries and Tree Checkout
Implicit undo (`revert_to_revision` without an explicit target) and `_effective_revision` SHALL stay within the active branch and stop at `is_branch_root=true` (`NoPriorRevisionError`). The API SHALL expose `GET /api/sessions/{session_id}/revisions/tree` and `POST /api/sessions/{session_id}/revisions/{revision_id}/checkout` to inspect and switch branches without deleting revisions.

#### Scenario: Implicit undo stops cleanly at a branch root
- **WHEN** the active revision is a branch root (`is_branch_root=true`) on `"warm-tone"` and the user triggers an implicit undo
- **THEN** `revert_to_revision` MUST raise `NoPriorRevisionError` and MUST NOT silently revert onto `main`.

#### Scenario: Switch active branch via checkout and edit safely
- **WHEN** the user calls `POST /api/sessions/{session_id}/revisions/{rev_1_id}/checkout` on a session whose max revision is `#4` and then commits a new edit
- **THEN** checkout MUST switch `session.current_revision_id` to `rev_1_id` without deleting revisions `#2`–`#4`, and the subsequent edit MUST allocate revision `#5`.

### Requirement: Accessible Version Tree Panel and Branch-Safe Local Undo Stack
`VersionTreePanel` SHALL render the revision DAG with branch lanes, `aria-current="true"` on the active node, keyboard navigation (`ArrowUp`/`ArrowDown`, `Enter`/`Space`), EN/ZH i18n, checkout, and "Fork Branch". Upon `/branch` or `/checkout`, `useDocumentHistory.ts` SHALL reset its local undo/redo stack to prevent cross-branch undo.

#### Scenario: Branch checkout resets local undo stack
- **WHEN** the user performs local edits on `"main"`, checks out `"warm-tone"` via `VersionTreePanel`, and presses Undo
- **THEN** `useDocumentHistory` MUST have cleared its pre-switch local undo stack so no `"main"` mutations are replayed onto `"warm-tone"`.
