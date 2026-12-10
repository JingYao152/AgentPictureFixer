## MODIFIED Requirements

### Requirement: Version Tree Token Styling and Cache Consistency
`VersionTreePanel.tsx` SHALL render branch badge and highlight backgrounds using CSS `color-mix()` and semantic theme tokens (no `${var}22` hex-suffix concatenation or hardcoded hex colors), SHALL use valid Tailwind spacing utilities (`py-0.5`), SHALL invalidate `["revision-tree", sessionId]` consistently across every revision-mutating flow including candidate application (`applyCandidate`), SHALL reset undo history plus selection cache on revert, and SHALL guard branch checkout and forking against unsaved local edits and superseded in-flight `PATCH` requests.

#### Scenario: Revision writes and reverts keep version tree and undo stack synchronized
- **WHEN** a document edit, agent update, or revision revert succeeds
- **THEN** `["revision-tree", sessionId]` is invalidated, and revert also resets local undo history and invalidates `["selection", sessionId]`

#### Scenario: Applying a generated candidate refreshes the version tree
- **WHEN** a user selects and applies a candidate revision in `StudioEditorPage` via `applyCandidate`
- **THEN** the editor MUST invalidate both `["revisions", sessionId]` and `["revision-tree", sessionId]` so `VersionTreePanel` reflects the new revision immediately.

#### Scenario: Switching branches while dirty or with in-flight PATCH does not drop edits or raise false 409
- **WHEN** a user triggers branch checkout or fork while `history.isDirty` or an earlier branch's `PATCH` request is in flight
- **THEN** the editor MUST flush or prompt before switching branches and MUST ignore any 409/error response from a superseded prior-branch `PATCH` after `resetHistoryForBranchSwitch`.

### Requirement: Strict Branch Name Validation and Uniqueness
The revision service SHALL reject control characters in branch names, reject forking with the reserved `"main"` branch name, and enforce per-session branch name uniqueness under the session row lock, backed by unit tests covering all three rejection paths.

#### Scenario: Reject control characters, reserved main, or duplicate branch name
- **WHEN** a caller forks a branch with `\n`/`\r`/`\x00`, `"main"`, or an existing branch name in the same session
- **THEN** `fork_revision_branch` raises `InvalidBranchNameError`

#### Scenario: Invalid or duplicate branch names rejected and covered by unit tests
- **WHEN** a caller forks a revision with control characters, `"main"`, or an already-existing branch name in the same session
- **THEN** `revision_svc` MUST reject the request with a validation/conflict error and `backend/tests/test_revision_branching.py` MUST verify each path.
