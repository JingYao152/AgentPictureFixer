## ADDED Requirements

### Requirement: Strict Branch Name Validation and Uniqueness
Revision branching SHALL reject control characters in branch names, forbid forking a branch named `"main"`, and reject duplicate branch names within the same session under the session lock.

#### Scenario: Reject control characters, reserved main, or duplicate branch name
- **WHEN** a caller forks a branch with `\n`/`\r`/`\x00`, `"main"`, or an existing branch name in the same session
- **THEN** `fork_revision_branch` raises `InvalidBranchNameError`

### Requirement: Version Tree Token Styling and Cache Consistency
The version tree UI SHALL use `color-mix` and semantic theme tokens, synchronize `["revision-tree", sessionId]` cache invalidation across all revision write paths, and reset undo history plus selection cache on revert.

#### Scenario: Revision writes and reverts keep version tree and undo stack synchronized
- **WHEN** a document edit, agent update, or revision revert succeeds
- **THEN** `["revision-tree", sessionId]` is invalidated, and revert also resets local undo history and invalidates `["selection", sessionId]`
