# Proposal: Wire Browser SAM-2 ONNX Runtime & Status Feedback (`wire-browser-sam2-onnx-runtime`)

## Why

The initial browser SAM-2 hover preview (`add-browser-sam2-onnx-preview`) only looked for an externally injected `globalThis.ort` global and fell back silently without installing `onnxruntime-web` or surfacing whether real-time hover preview is loading, active (WebGPU/WASM), or fallen back to server-side point clicks. Adding lazy `onnxruntime-web` loading, explicit WebGPU-to-WASM fallback, status feedback in `SelectionToolbar`, and local model setup documentation completes the browser-side SAM-2 workflow.

## What Changes

- Add `onnxruntime-web` as a frontend dependency and lazily dynamically import it inside `frontend/src/features/canvas/samOnnxPreview.ts` only when the selection/brush tool activates (keeping initial bundle size unchanged), while preserving `globalThis.ort` override support for tests.
- Add explicit `webgpu` → `wasm` `InferenceSession.create` fallback inside `SamOnnxDecoderClient.create` and surface `executionProvider` (`"webgpu" | "wasm" | null`) alongside `SamPreviewStatus` (`"idle" | "loading" | "ready" | "fallback"`).
- Surface a compact, non-intrusive SAM hover preview status indicator in `SelectionToolbar.tsx` (`loading` / `ready` with provider badge / `fallback`) with full `en-US` and `zh-CN` i18n copy.
- Add Vitest unit tests covering lazy runtime loading, WebGPU→WASM fallback, and `SelectionToolbar` status badge rendering.
- Document local SAM encoder/decoder `.onnx` setup (`SAM_DECODER_ONNX_PATH` / `~/.u2net/` / `models/`) in `docs/deployment.md`.

## Capabilities

### New Capabilities

<!-- None: extends existing `browser-sam2-onnx-preview` capability. -->

### Modified Capabilities

- `browser-sam2-onnx-preview`: Require lazy `onnxruntime-web` loading with WebGPU→WASM fallback and visible SAM hover preview status feedback in the selection toolbar.

## Impact

- **Frontend**: `frontend/package.json`, `frontend/pnpm-lock.yaml`, `samOnnxPreview.ts`, `useSamHoverPreview.ts`, `SelectionToolbar.tsx`, `StudioEditorPage.tsx`, `en.json`, `zh-CN.json`, and Vitest specs.
- **Docs**: `docs/deployment.md` (local SAM-2 ONNX model path guidance).
- **Backend / LayerDocument**: Unchanged.
