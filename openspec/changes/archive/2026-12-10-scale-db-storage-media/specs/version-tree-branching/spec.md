## MODIFIED Requirements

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

### Requirement: Strict Branch Name Validation and Uniqueness
The revision service SHALL reject control characters in branch names, reject forking with the reserved `"main"` branch name, and enforce per-session branch name uniqueness under the session row lock using a lightweight `SELECT 1 FROM revisions WHERE session_id = :sid AND branch_name = :name LIMIT 1` existence query backed by `ix_revisions_session_branch`, without loading full revision history or JSONB documents.

#### Scenario: Reject control characters, reserved main, or duplicate branch name
- **WHEN** a caller forks a branch with `\n`/`\r`/`\x00`, `"main"`, or an existing branch name in the same session
- **THEN** `fork_revision_branch` MUST check duplicates via a lightweight `SELECT 1 ... LIMIT 1` query against `(session_id, branch_name)` without loading `Revision.document` and MUST raise `InvalidBranchNameError`.

#### Scenario: Invalid or duplicate branch names rejected and covered by unit tests
- **WHEN** a caller forks a revision with control characters, `"main"`, or an already-existing branch name in the same session
- **THEN** `revision_svc` MUST reject each path with a validation or conflict error without mutating session revisions.

## ADDED Requirements

### Requirement: Lightweight Recent Revision Summaries and Future Delta Storage Contract
`revision_svc` SHALL expose `list_recent_revision_summaries(db, session_id, limit=5)` returning the most recent `limit` revisions ordered by `revision_number DESC` with `defer(Revision.document)` so downstream consumers (such as Agent context assembly and compact history panels) avoid loading `LayerDocument` JSONB blobs. The revision design SHALL remain forward-compatible with Keyframe + RFC 6902 JSON Patch delta storage for future storage compression waves.

#### Scenario: Fetch recent revision summaries without loading document JSONB
- **WHEN** `list_recent_revision_summaries(db, session_id, limit=5)` is called on a session containing 20 revisions
- **THEN** it MUST return at most 5 `Revision` records ordered by `revision_number DESC` with `Revision.document` deferred from the SQL projection.
