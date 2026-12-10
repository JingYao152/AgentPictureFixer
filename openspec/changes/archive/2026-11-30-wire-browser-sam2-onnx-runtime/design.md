# Design: Wire Browser SAM-2 ONNX Runtime & Status Feedback

## 1. Lazy `onnxruntime-web` Loader (`samOnnxPreview.ts`)

- Keep `getBrowserOnnxRuntime()` synchronous for `globalThis.ort` checks.
- Add `loadBrowserOnnxRuntime(): Promise<OnnxRuntimeLike | null>`:
  1. If `getBrowserOnnxRuntime()` returns a runtime, return it immediately.
  2. Otherwise cache a single dynamic `import("onnxruntime-web")` promise so multiple activations do not duplicate module loads.
  3. Normalize the imported module (`Tensor`, `InferenceSession`) to `OnnxRuntimeLike` (casting `Tensor` constructor signature cleanly for strict TypeScript) and return `null` on import failure.
- In `SamOnnxDecoderClient.create(payload, options)`:
  1. Resolve runtime via `options?.runtime ?? (await loadBrowserOnnxRuntime())`.
  2. Try `InferenceSession.create(payload.decoder_model_url, { executionProviders: ["webgpu"] })`; if that throws (for example WebGPU unsupported or adapter unavailable), retry with `{ executionProviders: ["wasm"] }`.
  3. Record `executionProvider: "webgpu" | "wasm"` on the client instance.

## 2. Hook & Toolbar Status Feedback

- Extend `useSamHoverPreview` to call `loadBrowserOnnxRuntime()` asynchronously inside `initialize()` instead of bailing synchronously on `getBrowserOnnxRuntime() === null`.
- Expose `executionProvider: "webgpu" | "wasm" | null` from `useSamHoverPreview`.
- Pass `samPreviewStatus={samHoverPreview.status}` and `samExecutionProvider={samHoverPreview.executionProvider}` from `StudioEditorPage` to `SelectionToolbar`.
- Render a compact pill inside `SelectionToolbar` (`data-testid="sam-preview-status"`) showing:
  - `loading`: "SAM Loading…" / "SAM 预览加载中…"
  - `ready`: "SAM Ready (WebGPU)" / "SAM 实时预览 (WASM)"
  - `fallback`: "SAM Click Mode" / "SAM 服务端点选"
- Keep the existing `simulated` badge intact and avoid altering toolbar layout heights.

## 3. Local Model Setup Guidance

- Document in `docs/deployment.md` how to place or point `SAM_DECODER_ONNX_PATH` (or `~/.u2net/vit_b-decoder-quant.onnx` / `models/sam2.1-hiera-tiny-decoder.onnx`) to enable browser-side hover preview.
