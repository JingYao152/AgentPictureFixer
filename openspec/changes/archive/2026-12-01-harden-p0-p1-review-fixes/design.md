# Design: Harden P0/P1 Code Review Fixes

## Architecture & Key Decisions

### 1. CORS Environment Decoding & Origin Validation
- `pydantic_settings` attempts `json.loads()` on `list[str]` fields before running field validators, crashing on comma-separated `CORS_ALLOW_ORIGINS="https://a.example.com,https://b.example.com"`.
- Typing `cors_allow_origins: Annotated[list[str], NoDecode]` bypasses automatic JSON pre-decoding while preserving both JSON array and comma-separated parsing in `_parse_cors_allow_origins`.
- Each parsed origin is validated to reject wildcard `"*"`, missing scheme/netloc, or non-`http`/`https` schemes, preventing misconfigured credentialed CORS.

### 2. Release Readiness CLI Robustness
- `_parse_alembic_revisions` skips log-prefixed lines (e.g., `INFO [alembic.runtime.migration]`) and matches `r"[0-9A-Za-z_]+"` revision tokens (filtering out lines that do not start with a revision identifier or matching standard Alembic `current`/`heads` output format).
- All HTTP probe callers catch `(URLError, TimeoutError, http.client.HTTPException, OSError)` so `--json` mode always emits valid JSON with a structured `FAIL` entry.
- S3/R2 HEAD probes accept only `{200, 301, 302, 403}` as reachable; `404` indicates a missing bucket or wrong path and returns `FAIL`.
- Secret redaction includes both raw `urlsplit(redis_url).password` and `urllib.parse.unquote(password)` to prevent URL-encoded password leaks.

### 3. Two-Phase Short Transactions & Honest Billing in `verify_svc.py`
- Previously, the `auto_retry` branch held `FOR UPDATE` row locks on `ExecutionPlan` and `EditSession` across a 60-second `evaluate_with_vlm` re-evaluation call, re-evaluated the stale `after_obs`, and committed no-op revisions with `$0.02` `ToolRun` charges for async defects (`cutout_halo`, `subject_distortion`).
- Refactor:
  1. `_apply_qa_retry_to_document` returns `(updated_doc, changed: bool)`. Only synchronous-fixable mutations (whitelisted sync tools or actual `text_anomaly`/`crop_out_of_bounds` coordinate/font changes) set `changed=True`. Under `qa_mode == "mock"`, deterministic `[qa-retry]` / `[qa-fail]` fixtures still exercise the retry path without billing (`cost=0.0`). For non-mock async defects where `changed=False`, downgrade immediately to `needs_user_action` without creating an empty `Revision` or `ToolRun`.
  2. When a retry revision is committed, persist the `Revision` + `ToolRun` + `plan.qa_retry_count` and **commit the transaction** to release `FOR UPDATE` locks.
  3. Outside any row lock, run `observe_canvas` on `retried_rev` and `evaluate_level1_diagnostics` to compute fresh `retried_obs` and `retried_level1_issues`, then invoke `evaluate_with_vlm` with `after_obs=retried_obs` and `level1_issues=retried_level1_issues`.
  4. Re-acquire a short transaction to persist final `verify_status`, `verify_round`, `qa_report`, and `AgentMessage`, then commit.
  5. Wrap `publish_revision_updated` after `db.commit()` in `try/except` with warning logging so transient Redis failures never trigger `_mark_verify_skipped` on an already-committed verification.

### 4. Backend Service & Schema Hardening
- `revision_svc.py`: Reject ASCII control characters (`ord(ch) < 32` or `ord(ch) == 127`) in `normalize_branch_name`. In `fork_revision_branch`, reject `"main"` (case-insensitive or exact `"main"`) and check existing branch names for the session inside the `FOR UPDATE` session lock, raising `InvalidBranchNameError` on collision.
- `batch_svc.py`: Convert both `base` and `logo` to 8-bit sRGB (`colourspace("srgb").cast("uchar")`) before alpha handling and compositing. Constrain logo scaling by both `max_w = max(16, round(base.width * 0.12))` and `max_h = max(16, round(base.height * 0.12))` using `min(max_w / max(1, logo.width), max_h / max(1, logo.height))`. Pre-validate `brand_logo_bytes` via `inspect_image_bytes` before the item loop; on decode error log a warning and set `brand_logo_bytes = None`.
- `export.py`: Add a model validator on `SingleExportRequest` requiring `target_width` and `target_height` to be provided together or both omitted. In `_finalize_raster_export` `stretch` branch, if resized dimensions are smaller than target due to floating-point rounding, `embed` with `Extend.COPY` before cropping to exact `(target_width, target_height)`.
- `worker.py` / `brand_kit.py` / `defs.py`:
  - `_mask_bounding_box`: When `mask.hasalpha()`, check if alpha band is uniformly 255 (`alpha.min() == 255`); if so, fall back to RGB luminance (`colourspace("b-w")` or first RGB band).
  - `_execute_replace_text_region`: Transform `matched_box` through `target_layer.transform` (`x`, `y`, `scale_x`, `scale_y`) when positioning the new text layer and sizing its font.
  - Add non-whitespace validators to `ReplaceTextRegionParams.replacement_text`, `CreateBrandKitRequest`/`UpdateBrandKitRequest` `name` and `primary_font`.

### 5. Frontend Styling, Caching, Lifecycle, Canvas & A11y Fixes
- `VersionTreePanel.tsx`: Use `color-mix(in srgb, ${laneColor} 14%, transparent)` for subtle pill/icon backgrounds, replace `#a855f7`/`#ec4899` with `var(--color-accent-indigo)` and `var(--color-accent-red)`, and change `py-0.2` to `py-0.5`.
- Cache & History Sync: Invalidate `["revision-tree", sessionId]` alongside `["revisions", sessionId]` in `StudioEditorPage.tsx`, `useEditorAgentSession.ts`, and `useSplitCompare.ts`. In `useSplitCompare.ts`, accept `onRevertSuccess` (or `resetHistoryForBranchSwitch`) to reset local undo history and invalidate `["selection", sessionId]` on revert, and drop unused `doc` option.
- `PlanReviewCard.tsx` & `StudioBottomDock.tsx`: Pass `onSelectRevision={onCompareRevision}` to standalone `PlanReviewCard`; render a non-interactive `<span>` when `onSelectRevision` is undefined; replace `bg-emerald-500/20 text-emerald-400` with `bg-[var(--color-success-surface)] text-[var(--color-success-text)]`.
- `useEditorAgentSession.ts`: Abort any prior `turnAbortRef.current` before starting a new turn, and add a cleanup `useEffect` keyed on `[sessionId]` to abort in-flight turns on unmount or session switch.
- `check-bundle-budget.mjs`, `vite.config.ts`, `e2e/stack.ts`: Replace `[\s\S]*?` with `[^;{}]*?` in `staticOrtImportRe`, BFS-traverse static ES imports from initial JS chunks to catch transitive ONNX leaks, assert `cssHrefs.length > 0`, enable `preview.strictPort: true`, and add `AbortSignal.timeout(3000)`, `E2E_REDIS_HOST`, and `socket.destroy()` in `e2e/stack.ts`.
- `BrushMaskLayer.tsx`, `BrandKitManagerModal.tsx`, `ExportModal.tsx`, `CustomTemplateModal.tsx`, `Inspector.tsx`: Apply targeted lifecycle, closure, modal-state, token, and ARIA tablist fixes.
