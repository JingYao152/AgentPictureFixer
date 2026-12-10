# Change Proposal: Harden P0/P1 Code Review Fixes

## Why
A full codebase review identified 9 critical defects across backend configuration, release readiness tooling, QA verification locking/billing, version tree styling/caching, agent turn cancellation, and bundle budget enforcement, along with high-value robustness and accessibility improvements in branching, batch logo compositing, commercial export, text replacement, brush mask interaction, and modals. Resolving all findings in a single cohesive hardening pass eliminates production crash vectors, database row-lock stalls, spurious billing, stale UI state, and accessibility regressions.

## What Changes
- **Deployment & Release Readiness (`deployment`, `ci-pipeline`)**:
  - Annotate `Settings.cors_allow_origins` with `pydantic_settings.NoDecode` so comma-separated environment variables parse cleanly, and reject wildcard `*` or malformed origins.
  - Fix Alembic revision parsing regex in `scripts/release-readiness-check.py` to match real migration IDs (e.g. `0015_brand_kit_and_batch_logo`), catch network/HTTP timeout exceptions for crash-free `--json` output, treat S3/R2 `404` as `FAIL`, and redact unquoted Redis passwords.
  - Tighten `check-bundle-budget.mjs` static ONNX import regex, recursively trace static ES imports across initial JS chunks, assert non-empty CSS stylesheets, set `preview.strictPort: true` in `vite.config.ts`, and harden `e2e/stack.ts` with `AbortSignal.timeout`, `E2E_REDIS_HOST`, and immediate socket teardown.
- **Agent QA Verification Loop (`agent-verify-loop`)**:
  - Split QA retry and post-retry VLM re-evaluation into short transactions so `FOR UPDATE` locks are never held across 60s VLM calls.
  - Re-run `observe_canvas` and `evaluate_level1_diagnostics` on the retried revision before re-evaluation.
  - Only commit a retry revision and bill a `ToolRun` when `_apply_qa_retry_to_document` produces an actual document mutation; downgrade non-synchronous visual defects (`cutout_halo`, `subject_distortion`) directly to `needs_user_action` without empty revisions or phantom `$0.02` charges.
  - Wrap post-commit `publish_revision_updated` in `try/except` degradation logging.
- **Version Tree & Revision Branching (`version-tree-branching`)**:
  - Reject control characters in `normalize_branch_name`, forbid forking as `"main"`, and block duplicate branch names per session inside the session lock.
  - Replace invalid CSS variable hex-suffix concatenation (`${laneColor}22`), hardcoded hex colors, and invalid `py-0.2` classes in `VersionTreePanel.tsx` with `color-mix`, semantic tokens, and `py-0.5`.
  - Synchronize `["revision-tree", sessionId]` cache invalidation across `StudioEditorPage.tsx`, `useEditorAgentSession.ts`, and `useSplitCompare.ts`, reset undo history and invalidate `["selection", sessionId]` on revert, and remove unused `doc` option from `useSplitCompare.ts`.
- **Brand Kit, Batch & Export (`brand-kit`)**:
  - Normalize base and logo images to 8-bit sRGB in `_composite_brand_logo_bytes`, apply dual width/height proportional scaling, and pre-validate logo decoding before the batch item loop.
  - Require paired `target_width`/`target_height` on `SingleExportRequest` and pad/embed in `_finalize_raster_export` stretch mode to prevent 1px rounding shortfalls.
  - Reject whitespace-only `replacement_text`, `BrandKit.name`, and `BrandKit.primary_font`; apply `target_layer.transform` in `_execute_replace_text_region` and fall back to RGB luminance in `_mask_bounding_box` when RGBA alpha is opaque (255).
  - Harden `BrandKitManagerModal.tsx`, `ExportModal.tsx`, and `CustomTemplateModal.tsx` (modal close/escape deduplication, reset on reopen, delete re-entrancy guard, upload disable state, custom font preservation, dialog ARIA, backdrop token).
- **Canvas, Agent Session & Inspector (`canvas-and-webgl`)**:
  - Pass `onSelectRevision={onCompareRevision}` to standalone `PlanReviewCard`, degrade to non-interactive `<span>` when omitted, and replace hardcoded emerald classes with semantic success tokens.
  - Abort previous in-flight `AbortController` before creating a new one in `useEditorAgentSession.ts` and abort on unmount or `sessionId` change.
  - Gate `BrushMaskLayer.tsx` marching-ants `Konva.Animation` on `enabled && strokes.length > 0`, fix stale closure on point-click fallback, scale the `< 4` tap threshold by `stage.scaleX()`, and clear uncommitted drafts when disabling brush mode.
  - Add `role="tablist"`, `role="tab"`, `aria-selected`, and `title` attributes to `Inspector.tsx` tabs.

## Impact
- Affected capabilities: `deployment`, `agent-verify-loop`, `version-tree-branching`, `brand-kit`, `canvas-and-webgl`, `ci-pipeline`.
- Affected code: Backend config/services/schemas/worker, readiness CLI script, Frontend editor/canvas/inspector/modals/hooks, Vite config, bundle guard, E2E stack helper, and corresponding unit tests.
