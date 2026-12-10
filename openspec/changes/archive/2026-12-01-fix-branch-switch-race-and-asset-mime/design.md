# Technical Design: Branch Switch Flush Handoff, Epoch Isolation & Canonical Asset MIME

## 1. Flush Result Handoff (`useDocumentHistory.ts`, `StudioEditorPage.tsx`, `VersionTreePanel.tsx`)
- Change `flushNow()` in `useDocumentHistory.ts` to return `Promise<{ flushed: boolean; revisionId: string | null }>`, returning `lastSavedRevisionIdRef.current` once persistence settles.
- Define `BranchSwitchGuardResult = { proceed: boolean; expectedRevisionId?: string | null }` (exported from `VersionTreePanel.tsx`).
- In `StudioEditorPage.tsx`, `handleBeforeBranchSwitch` returns `{ proceed: true, expectedRevisionId: session.current_revision_id ?? null }` when clean; when `history.isDirty || history.isPersisting`, it awaits `history.flushNow()` and returns `{ proceed: true, expectedRevisionId: result.revisionId }` on success or `{ proceed: window.confirm(...), expectedRevisionId: result.revisionId }` on failure.
- In `VersionTreePanel.tsx`, `checkoutMutation` accepts `{ revisionId: string; expectedRevisionId?: string | null }` and sends `expectedRevisionId ?? currentRevisionId` as `expected_revision_id`.
- Track `isSwitching` state in `VersionTreePanel.tsx` around `await onBeforeBranchSwitch()` and fold it into `isMutating` so rapid double-clicks cannot overlap.

## 2. Clean Epoch Isolation in `useDocumentHistory.ts`
- Inside `resetHistoryForBranchSwitch`:
  - Increment `branchEpochRef.current += 1`.
  - Immediately clear `inFlightRef.current = false`, `inFlightPromiseRef.current = null`, and `setIsPersisting(false)` so the new branch can persist edits immediately without waiting on a superseded prior-branch `PATCH`.
- Inside `persistCommittedDocument` cleanup:
  - Only clear `inFlightRef.current`, `inFlightPromiseRef.current`, `setIsPersisting(false)`, and `pendingServerRevisionRef.current` when `branchEpochRef.current === startEpoch`, ensuring a late-settling prior-branch request never interferes with the new branch's state.

## 3. Canonical Asset MIME & Extension (`backend/app/api/assets.py`)
- Replace `ALLOWED_IMAGE_LOADERS` set with a canonical mapping:
  - `"jpegload_buffer": ("image/jpeg", "jpg")`
  - `"pngload_buffer": ("image/png", "png")`
  - `"webpload_buffer": ("image/webp", "webp")`
- Persist `storage_key`, `save_file_bytes(..., canonical_mime)`, and `Asset.mime_type` using the decoded canonical MIME type and extension.
