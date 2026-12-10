# Tasks: Wire Browser SAM-2 ONNX Runtime & Status Feedback

## 1. Runtime & Client

- [x] 1.1 Install `onnxruntime-web` in `frontend/package.json` and add lazy `loadBrowserOnnxRuntime()` + `webgpu` → `wasm` fallback in `frontend/src/features/canvas/samOnnxPreview.ts`.
- [x] 1.2 Update `frontend/src/features/canvas/useSamHoverPreview.ts` to use `loadBrowserOnnxRuntime()` and expose `executionProvider`.

## 2. UI Status Feedback & Localization

- [x] 2.1 Add `samPreviewStatus` and `samExecutionProvider` props and compact status pill to `frontend/src/features/canvas/SelectionToolbar.tsx` and wire them in `frontend/src/pages/editor/StudioEditorPage.tsx`.
- [x] 2.2 Add `selection.samLoading`, `selection.samReady`, and `selection.samFallback` keys to `frontend/src/i18n/locales/en.json` and `frontend/src/i18n/locales/zh-CN.json`.

## 3. Tests & Documentation

- [x] 3.1 Extend `frontend/src/features/canvas/__tests__/samOnnxPreview.test.ts` and `frontend/src/features/canvas/__tests__/SelectionToolbar.test.tsx` to cover WebGPU→WASM fallback, lazy loader fallback, and status pill rendering.
- [x] 3.2 Document local SAM ONNX decoder configuration in `docs/deployment.md`.
- [x] 3.3 Run `openspec validate wire-browser-sam2-onnx-runtime`, `just check-frontend`, and `just test-frontend`.
