## MODIFIED Requirements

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
