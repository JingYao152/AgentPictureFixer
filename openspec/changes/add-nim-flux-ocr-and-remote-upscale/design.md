# Design: NVIDIA NIM FLUX.2 + Nemotron OCR & Remote Real-ESRGAN ONNX Upscaling

## 1. `NvidiaGenAIAdapter` Evolution (`backend/app/providers/adapters.py`)
- **Generation (`VisionTask.GENERATE`)**:
  - Live `ai.api.nvidia.com/v1/genai/{model}` endpoints distinguish legacy `flux.1-*` models (which require/accept `{prompt, width, height, seed, steps}`) from `flux.2-*` / `flux-3-*` (`black-forest-labs/flux.2-klein-4b`, `black-forest-labs/flux-3-image-klein`), which reject `seed` (and `steps` on `flux-3-image-klein`) with HTTP 422 `extra_forbidden` and clamp `width`/`height` to multiples of 16 within `[512, 1568]`.
  - When `"klein"` or `"flux.2"` or `"flux-3"` appears in the resolved `GENERATE` model identifier:
    - Forward the caller's `{"prompt": prompt, "width": width, "height": height}` directly without sending forbidden `seed` or `steps` fields. Supported 16px multiples in `[512, 1568]` succeed natively, while unsupported dimensions (e.g., `<512` such as `256x256`) return HTTP 422 from upstream and map cleanly to non-retryable `AdapterError(SERVICE_ERROR)`. Decoded `artifacts` are aligned via `_fit_size_if_decodable` in case upstream rounds aspect dimensions.
    - Legacy `flux.1-*` models retain `{prompt, width, height, seed, steps}` (`4` for `schnell`, `50` otherwise) so all existing contract tests stay 100% intact.
- **Hosted CV OCR (`VisionTask.OCR`)**:
  - Default NIM OCR model: `DEFAULT_NVIDIA_OCR_MODEL = "nvidia/nemotron-ocr-v1"` (overridable via `task_models[VisionTask.OCR]`, e.g., `"baidu/paddleocr"`).
  - `_path_for(VisionTask.OCR)` resolves to `f"/cv/{ocr_model}"` (or `task_paths[VisionTask.OCR]` if explicitly overridden).
  - `NvidiaGenAIAdapter.ocr(image_data)` encodes `image_data` as a data URI, POSTs `{"input": [{"type": "image_url", "url": data_uri}]}` via `self._request(VisionTask.OCR, payload)`, parses JSON, and delegates normalization to `extract_text_boxes(payload, width, height)`.

## 2. Unified OCR Payload Normalization (`backend/app/services/ocr_svc.py` & `FalAdapter`)
- **NVIDIA NIM CV OCR (`nemotron-ocr-v1` & `paddleocr`)**:
  - Response shape: `{"data": [{"index": 0, "text_detections": [{"text_prediction": {"text": "...", "confidence": 0.98}, "bounding_box": {"points": [{"x": 0.13, "y": 0.34}, ...]}}]}]}`.
  - Extend `_collect_entries` to unwrap `data[*].text_detections[*]`, `_entry_text` / `_entry_confidence` to inspect nested `text_prediction`, and `_box_from_value` / `_entry_box` to support `bounding_box.points` where each point is a `{"x": float, "y": float}` dict.
- **FAL Florence-2 Regional OCR (`fal-ai/florence-2-large/ocr-with-region`)**:
  - Update `DEFAULT_FAL_TASK_MODELS[VisionTask.OCR]` from deprecated `fal-ai/paddleocr-vl` (HTTP 404) to `fal-ai/florence-2-large/ocr-with-region`.
  - Response shape: `{"results": {"quad_boxes": [{"x": ..., "y": ..., "w": ..., "h": ..., "label": "..."}]}}`.
  - Extend `_collect_entries` with `"quad_boxes"` and `"text_detections"`, and `_box_from_mapping` to accept `w`/`h` alongside `width`/`height`.

## 3. Remote Real-ESRGAN ONNX Super-Resolution (`scripts/remote_sam_service.py` & `backend/app/core/config.py`)
- **Pure-CPU Tiled Inference (`0 MiB GPU VRAM`)**:
  - Load `REALESRGAN_ONNX_PATH` (default `SVC_ROOT / "models" / "realesr-general-x4v3.onnx"`) lazily under `_upscale_lock` with `providers=["CPUExecutionProvider"]` and `intra_op_num_threads=INTRA_THREADS`.
  - Tile input RGB in `uint8` (`tile_size=256`, `tile_pad=16` reflection/edge padding, right/bottom aligned to 4px multiples) and convert only one bounded tile at a time (`float32` in `[0.0, 1.0]`, NCHW `[1, 3, H, W]`, ~1 MiB input / ~16 MiB output per tile) so no full-image `float32` tensor is ever allocated and arbitrary odd image dimensions work across 4x ONNX architectures.
  - Native network scale is `4x` (`MAX_ONNX_SR_INTERMEDIATE_PIXELS = 16 * 1024 * 1024` bounds the `uint8` 4x output buffer to ~48 MiB plus ~3 MiB `uint8` padded source and ~17 MiB per-tile `float32` scratch; inputs exceeding that cap fail fast with HTTP 400, and missing ONNX weights for `scale > 1.0` fail fast with HTTP 503 rather than silently degrading). Resize the `4x` super-resolved output (plus upscaled alpha channel via `Image.Resampling.LANCZOS` if the input image carries transparency) to exact target `(max(1, round(orig_w * scale)), max(1, round(orig_h * scale)))`, clamped by `MAX_UPSCALE_OUTPUT_PIXELS = 16 * 1024 * 1024` (`<= 64 MiB` RGBA output per concurrent request).
  - Expose `POST /images/upscale` accepting `{"image": "<base64_or_data_uri>", "scale": 2.0, "model": "..."}` and returning `{"image": "<base64_png>"}` matching `OpenAICompatibleAdapter.upscale`.
- **Auto-Registration**:
  - `Settings.image_providers()` adds `VisionTask.UPSCALE` to the auto-registered `remote-sam` `ProviderConfig` (`priority=15`, below `local-cv` `priority=10` when `--extra cv` is installed, active automatically in Mac `--no-extra cv` lite mode).
