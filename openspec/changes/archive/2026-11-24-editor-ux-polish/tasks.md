## 1. Save feedback and leave guard

- [x] 1.1 Add a save-status pill to the TopNav that renders saving, saved, and failed from the existing persistence state, with a retry action when failed; verify with a component test and `cd frontend && pnpm typecheck`.
- [x] 1.2 Register a `beforeunload` guard only while the document is dirty or the last save failed; verify with a hook or page test that a clean document does not prompt and a dirty one does.
- [x] 1.3 Add the localized save-state and retry copy to both locale catalogues; verify `cd frontend && pnpm exec vitest run --environment jsdom src/i18n`.

## 2. Queued task visibility

- [x] 2.1 Seed the active task from the 202 response in `useSSE`, showing queued at 0% before the first progress event; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/useSSE.test.tsx src/features/ai-tools/__tests__/AiToolsPanel.test.tsx`.
- [x] 2.2 Render the localized `session.execution_in_progress` rejection with the active tool name and keep run actions disabled until it settles; verify a panel test covering the rejection payload.
- [x] 2.3 Confirm progress still appears only in the Agent Bar and the panel does not render a second bar; verify the AI tools panel test suite.

## 3. Composer retention

- [x] 3.1 Restructure the running-state Agent Bar so progress occupies a dedicated row and the prompt composer stays mounted with its draft; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/agent-bar/__tests__/AgentBar.test.tsx`.
- [x] 3.2 Add a test that a typed draft survives a task starting and finishing; verify the same suite plus `pnpm typecheck`.

## 4. Bounded WebGL rendering

- [x] 4.1 Replace per-layer WebGL pipelines with one shared pipeline that renders into each layer's own 2D canvas and caches source textures by source identity; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/canvas/__tests__/webgl-pipeline.test.ts` and typecheck.
- [x] 4.2 Cache mask composites per layer until the mask, adjustments, or inversion changes; verify with a test that an unrelated layer update does not rebuild the composite.
- [x] 4.3 Prove the context bound and many-layer rendering: a test with 20 raster layers observes at most 8 live contexts and every layer renders; verify the same canvas suite.
- [x] 4.4 Measure a slider drag on a loaded 12MP layer and confirm the source texture is uploaded once; record the result in the task notes.
  - Result: a 4000×3000 source rendered across 31 drag frames called `texImage2D` once (automated test `uploads a 12MP source texture once across a simulated slider drag`). In the real-browser acceptance run, a 20-layer document dragged the exposure slider with no "too many active WebGL contexts" or context-loss console warnings.

## 5. Asset caching

- [x] 5.1 Return `ETag` and `Cache-Control: private, max-age=31536000, immutable` from the asset binary endpoint, check ownership first, and return 304 for a matching `If-None-Match` without reading storage; verify `cd backend && uv run pytest tests/test_sessions.py -q` plus a new conditional-GET test.
- [x] 5.2 Confirm a foreign asset request is still rejected before any conditional response; verify the same test module.

## 6. Honest batch export

- [x] 6.1 Add `manifest.json` to the batch ZIP with per-item status and reason, return `X-Batch-Failed-Count`, and fail with `export.render_failed` when every item fails; verify `cd backend && uv run pytest tests/test_export.py -q` plus a new partial-failure test.
- [x] 6.2 Show a partial-failure notice from the response header in the export flow; verify `cd frontend && pnpm exec vitest run --environment jsdom src/features/export/__tests__/ExportModal.test.tsx`.
- [x] 6.3 Confirm a successful batch with no failures emits a zero count and no notice; verify the same test module.

## 7. Integration verification

- [x] 7.1 Run `cd backend && uv run ruff check --fix . && uv run ruff format . && uv run pyright && uv run pytest` and require a clean result.
- [x] 7.2 Run `cd frontend && npx @biomejs/biome check --write src && pnpm typecheck && pnpm test` and require a clean result.
- [x] 7.3 Manually verify in the running editor: save status transitions through saving and saved, a forced save failure shows retry, a submitted task shows queued before progress, the composer keeps its draft, and a 20-layer document drags a slider without dropped layers or context warnings.
