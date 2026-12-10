## Why

The editor hides states users need to trust it: there is no indication whether edits are saved, a queued task looks idle until a worker picks it up, the prompt composer disappears while a task runs, and high layer counts exhaust browser WebGL contexts and re-upload full-resolution textures on every slider tick. The result is silent lost work, duplicate submissions, and rendering jank exactly when the canvas is busiest.

## What Changes

- **Visible save state**: the editor shows saving, saved, and failed states; a failed save can be retried in place, and leaving with unsaved changes requires confirmation.
- **Queued tasks are visible immediately**: the 202 submission response seeds a queued status instead of waiting for the first worker progress event; progress replaces it when the worker starts. A rejection because another task holds the session is explained inline rather than as a generic failure.
- **The composer survives a running task**: the Agent Bar keeps the prompt input and its draft while progress is shown in a separate status row.
- **Bounded WebGL resources**: the editor caps live WebGL2 contexts independently of layer count, uploads a layer's source texture only when the source changes, and reuses the composited mask result instead of rebuilding it on every adjustment tick.
- **Cacheable assets**: asset responses carry immutable cache headers, because asset ids are content-addressed and binaries never change after upload.
- **Honest batch export**: batch export reports items it could not render; it no longer returns a ZIP that silently omits failures.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `canvas-and-webgl`: adds persistence feedback and leave protection, and bounds WebGL context and texture work so the canvas remains responsive with many raster layers.
- `ai-tool-entries`: queued submission feedback and localized session-busy rejection.
- `studio-layout`: the running-state Agent Bar keeps the prompt composer and draft alongside progress.
- `auth-and-storage`: asset binary responses carry immutable caching headers.
- `cloud-models-sam-and-export`: batch export surfaces skipped items and never returns a silent partial archive.

## Impact

- Frontend: `useDocumentHistory` and `StudioEditorPage` (save state, retry, leave guard), `AgentBar` (composer retention), `AiToolsPanel` (queued state and busy rejection), `RasterLayerNode`/`WebGLColorPipeline`/`layerCompositing` (context cap, texture reuse, mask cache), `ExportModal` (batch failure reporting).
- Backend: `app/api/assets.py` (response caching headers), `app/api/export.py` (batch manifest of skipped items).
- API: no breaking change. Asset responses gain cache headers; the batch ZIP gains a manifest entry listing items that could not be rendered.
- Dependencies: consumes the `session.execution_in_progress` code and `run_queued` event introduced by `concurrency-hardening`. Without that change the queued state can still be seeded from the 202 response, while the busy rejection falls back to the server `detail` text.
- Not included: asynchronous export jobs, thumbnail asset variants, and revision-list pagination. Each is a separate performance change once measured demand exists.
