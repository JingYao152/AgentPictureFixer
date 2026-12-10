# Change Proposal: Fix Branch Switch Flush Race, In-Flight Epoch Isolation, and Canonical Asset MIME

## Why
Code review of `4d5ac80..eb9cf73` identified two medium-severity frontend branch-switching race conditions and two low-severity hardening/test gaps:
1. **Stale `expected_revision_id` after dirty flush (`VersionTreePanel.tsx`, `StudioEditorPage.tsx`)**: Flushing dirty edits via `history.flushNow()` commits a new server revision, but `checkoutMutation` still reads the pre-flush `currentRevisionId` prop from the render closure, causing an immediate HTTP `409 session.revision_conflict`.
2. **In-flight `PATCH` isolation & double-click re-entrancy (`useDocumentHistory.ts`, `VersionTreePanel.tsx`)**: If a prior-branch `PATCH` is still in flight across `resetHistoryForBranchSwitch`, `inFlightRef.current` stays `true` and absorbs new-branch edits into `pendingDocumentRef.current` without flushing them when the superseded request exits; meanwhile `isMutating` does not cover `await onBeforeBranchSwitch()`.
3. **Canonical storage MIME & extension (`backend/app/api/assets.py`)**: Uploading valid JPEG bytes with `Content-Type: image/png` passes loader validation but persists under `.png` and `mime_type="image/png"`.
4. **Missing targeted unit tests**: `useDocumentHistory.test.tsx` and `VersionTreePanel.test.tsx` lack explicit regression tests for `branchEpochRef` 409 suppression, cross-branch in-flight isolation, and post-flush `expected_revision_id` handoff.

## What Changes
- **Version Tree Flush Handoff & Epoch Isolation (`version-tree-branching`)**: Return the newly persisted `revisionId` from `flushNow()` and `onBeforeBranchSwitch`, pass it as `expected_revision_id` to checkout, guard `VersionTreePanel` against concurrent clicks during flush, and reset `inFlightRef`/`inFlightPromiseRef`/`isPersisting` cleanly inside `resetHistoryForBranchSwitch`.
- **Canonical Asset Metadata (`auth-and-storage`)**: Derive stored `mime_type` and file extension directly from `meta.format_name` in `upload_asset`.
- **Regression Tests**: Add unit tests in `useDocumentHistory.test.tsx`, `VersionTreePanel.test.tsx`, and `test_sessions.py`.

## Impact
- Affected capabilities: `version-tree-branching`, `auth-and-storage`.
- Affected code: `frontend/src/features/canvas/useDocumentHistory.ts`, `frontend/src/features/inspector/VersionTreePanel.tsx`, `frontend/src/features/inspector/Inspector.tsx`, `frontend/src/pages/editor/StudioEditorPage.tsx`, `backend/app/api/assets.py`, and corresponding tests.
