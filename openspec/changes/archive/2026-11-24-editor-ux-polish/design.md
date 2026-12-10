## Context

See `proposal.md` for motivation. Current constraints:

- `useDocumentHistory` already tracks persistence and exposes `isPersisting`, but the editor never renders it; a failed save only invalidates the session query (`app` frontend: `useDocumentHistory.ts`, `StudioEditorPage.tsx`).
- The Agent Bar replaces the whole composer with a progress panel while a task runs (`AgentBar.tsx`).
- Every raster layer constructs its own `WebGLColorPipeline`, and each render uploads the full source image (`RasterLayerNode.tsx`, `WebGLColorPipeline.ts`).
- Asset binaries are read from storage on every request and returned without cache validators (`backend/app/api/assets.py`).
- Batch export logs a failed item and continues, so the ZIP can silently omit requested items (`backend/app/api/export.py`).

## Goals / Non-Goals

**Goals:**

- Users can tell when the document is saved, retry a failed save, and are warned before discarding dirt.
- A submitted task is visible as queued immediately, and a busy-session rejection names the active task.
- The composer and its draft stay available while a task runs.
- Rendering many raster layers stays within a fixed number of WebGL contexts and avoids redundant texture uploads.
- Repeat asset reads are served from the browser cache after one validated request.
- Batch export never hides a failed item.

**Non-Goals:**

- Asynchronous export jobs or a job history.
- Thumbnail asset variants or responsive image sets.
- Revision-list pagination.
- Server-side persistence of drafts.

## Decisions

### 1. Save state lives in the TopNav island

The editor displays a small status pill next to the session title: saving, saved, or failed. The failed state exposes a retry action. The pill reads from the persistence state already owned by `useDocumentHistory`; no new store is needed.

- Alternative: a fourth floating island. Rejected: the existing four-island layout is a fixed design constraint, and save state belongs with document identity.
- `beforeunload` is registered only while the document is dirty or a save has failed. The browser's standard prompt is used; no custom copy.
- The status text comes from the shared locale catalogues.

### 2. The 202 response seeds the active run

`useSSE` gains a `seedActiveTask(event)` function. After a submission returns 202, the panel seeds the same task shape the SSE hook consumes, with `status: "queued"` and `progress: 0`; the first progress event replaces it. This reuses the existing single active-task slot rather than adding a task list, because the session admission gate guarantees one active run.

- Alternative: wait for the worker's first progress event. Rejected because queue latency is exactly when users retry.
- Busy-session rejection needs no special component: the shared `resolveErrorMessage` resolves `session.execution_in_progress`, and the panel renders the message with the active tool name from `params`.

### 3. Progress becomes a row, not a mode

The Agent Bar keeps one form subtree. The running status is rendered in a dedicated row above the composer, and the composer stays mounted with its draft. Submitting a conversational turn remains possible while a tool runs; any plan it creates waits on the session slot under the admission rules rather than failing.

- Alternative: collapse progress into the composer's placeholder. Rejected: the progress bar and percentage are already a specified visual and need their own row.
- Small viewports keep the existing responsive behavior; the status row is the first element to shrink.

### 4. One shared WebGL pipeline, per-layer output canvases

A module-level pipeline owns a single WebGL2 context and one reusable shader output canvas. Rendering a layer executes the shader and copies the result into that layer's own 2D canvas, which Konva consumes as its image. Source textures are cached by source identity in a `WeakMap`; uploading happens only when the source image changes. Mask composites are cached per layer and invalidated by a change to the mask canvas, the adjustments, or the inversion flag.

- Why not keep one context per layer with LRU eviction: Konva nodes need stable canvases; an evicted layer would lose its adjusted pixels and visibly revert.
- Why not OffscreenCanvas workers: still one WebGL context per canvas and adds transfer overhead; the copy into a per-layer 2D canvas is cheaper and keeps the main-thread contract simple.
- The number of live contexts becomes 1 (within the 8-context bound), independent of layer count. If WebGL2 is unavailable, layers render from the raw source as today.
- Context loss is handled by recreating the shared pipeline and re-rendering the affected layer on its next change.

### 5. Asset ETag is the asset id

Assets are created once with a generated id and never rewritten, so the id is a valid strong entity tag. The response adds `ETag: "<asset_id>"` and `Cache-Control: private, max-age=31536000, immutable`. Authorization and ownership are checked before the conditional response; a matching `If-None-Match` returns 304 without reading storage.

- Alternative: store a content hash. Rejected: it adds a column and a migration for a value that is already unique and immutable.
- This relies on the existing guarantee that an asset's binary is never overwritten; that invariant is restated in the spec.

### 6. Batch export writes a manifest and reports the failure count

The endpoint writes `manifest.json` at the ZIP root with one entry per requested item: packaged items and failed items with a stable reason. The response carries `X-Batch-Failed-Count`. If every item fails, the request returns the existing `export.render_failed` error and no archive. The frontend reads the header and shows a partial-failure notice; it does not parse the ZIP.

- Alternative: return JSON instead of a ZIP on partial success. Rejected: it breaks the download contract.
- Alternative: a header carrying the full failure list. Rejected: header size and encoding complexity; the count is enough for the notice, and the manifest carries detail.

## Risks / Trade-offs

- **The shared pipeline adds one `drawImage` copy per rendered layer change.** → Only adjustment or source changes trigger it, not viewport movement; measure with a 20-layer document before landing.
- **WebGL contexts can still be lost by the browser.** → Recreate the shared context and mark layers dirty; layers fall back to raw pixels until re-render.
- **`beforeunload` is unreliable on mobile and some in-app browsers.** → Treat it as best effort; the failed-save retry remains the primary protection.
- **Immutable caching depends on assets never being overwritten.** → Keep asset writes append-only; any future replace operation must create a new asset id.
- **Intermediary proxies can strip custom headers.** → Same-origin deployment already serves the API through the bundled reverse proxy; verify the header survives there.
- **The composer remains active during a task, so users can submit plans that wait.** → The queued plan and active task are both visible; the admission design makes waiting a normal state rather than an error.

## Migration Plan

1. No database migration.
2. Deploy backend and frontend together for the cache headers and batch manifest. Older clients ignore both; the ZIP gains one file that existing consumers can ignore.
3. Rolling back is safe: cached assets remain valid because ids never change, and the manifest is additive.

## Open Questions

None that change the specs or task order.
