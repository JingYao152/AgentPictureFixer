# Proposal: NVIDIA NIM FLUX.2 + Nemotron OCR & Remote Real-ESRGAN ONNX Upscaling

## Why
1. **NVIDIA NIM Upstream Deprecation (`HTTP 410 Gone`)**: `black-forest-labs/flux.1-dev`, `flux.1-schnell`, `flux.1-kontext-dev`, and `nvidia/nemoretriever-ocr-v1` reached End-of-Life on NVIDIA NIM on `2026-12-06`. They are succeeded by `black-forest-labs/flux.2-klein-4b` and `black-forest-labs/flux-3-image-klein` (which forbid `seed`/`steps` fields for `flux-3` or `seed` on `flux.2-klein-4b` with HTTP 422 `extra_forbidden`), alongside hosted CV OCR endpoints `cv/nvidia/nemotron-ocr-v1` and `cv/baidu/paddleocr`.
2. **Mac Lite Mode (`--no-extra cv`) Missing Real `ocr` and `upscale` Providers**: When local heavy CV packages are omitted on macOS workstations in favor of `SAM_REMOTE_URL` (`xlpr8:18791`), `segment` and `remove_background` run remotely and `generate`/`inpaint`/`relight`/`decompose_layers` run via cloud providers, leaving `ocr` and `upscale` without a real provider (`6/8` real tasks, blocking `decompose_layers(include_text=True)` live E2E).
3. **FAL Upstream OCR Endpoint Drift (`HTTP 404`)**: `DEFAULT_FAL_TASK_MODELS[VisionTask.OCR]` previously pointed to `fal-ai/paddleocr-vl` (now `404` on `fal.ai`), while the live regional endpoint `fal-ai/florence-2-large/ocr-with-region` returns `results.quad_boxes[{x, y, w, h, label}]`.

## What Changes
1. **Upgrade `NvidiaGenAIAdapter` (`nvidia-genai` protocol) for FLUX.2/FLUX-3 Generation + Hosted NIM CV OCR**:
   - Support `black-forest-labs/flux.2-klein-4b` and `black-forest-labs/flux-3-image-klein` generation payloads without sending forbidden `seed`/`steps` keys on `klein` models, clamp/fit or align returned image dimensions cleanly, and preserve legacy `flux.1-*` payload parity for existing contract tests.
   - Support `VisionTask.OCR` on `NvidiaGenAIAdapter` via `{base_url}/cv/{ocr_model}` (defaulting to `nvidia/nemotron-ocr-v1`, overridable via `task_models[VisionTask.OCR]`, e.g. `baidu/paddleocr`), sending `{"input": [{"type": "image_url", "url": data_uri}]}` and normalizing polygon detections through `extract_text_boxes`.
   - Update `provider_settings_svc.py` default NVIDIA model (`black-forest-labs/flux.2-klein-4b`), BYOK `nvidia` tasks (`[GENERATE, OCR]`), and NVIDIA connectivity probe endpoint (`https://integrate.api.nvidia.com/v1/models` when probing `ai.api.nvidia.com`).
2. **Extend `ocr_svc.extract_text_boxes` & Fix `FalAdapter` Default OCR Endpoint**:
   - Parse NVIDIA NIM CV `data[*].text_detections[*]` (`text_prediction.{text, confidence}` + `bounding_box.points[{x, y}, ...]`) and FAL Florence-2 `results.quad_boxes[*]` (`{x, y, w, h, label}`).
   - Update `DEFAULT_FAL_TASK_MODELS[VisionTask.OCR]` to `fal-ai/florence-2-large/ocr-with-region`.
3. **Remote Real-ESRGAN ONNX Super-Resolution on `remote-sam` (`scripts/remote_sam_service.py` + `config.py`)**:
   - Add pure-CPU (`CPUExecutionProvider`, 0 MiB GPU VRAM) tiled `realesr-general-x4v3.onnx` super-resolution to `scripts/remote_sam_service.py` under OpenAI-compatible `POST /images/upscale` (preserving RGBA alpha channels, matching target `round(width * scale) x round(height * scale)` dimensions, failing fast with HTTP 503 if `realesr-general-x4v3.onnx` is missing and HTTP 400 if the 4x intermediate pixel count exceeds `MAX_ONNX_SR_INTERMEDIATE_PIXELS`).
   - Auto-register `VisionTask.UPSCALE` on the `remote-sam` provider in `Settings.image_providers()` (`backend/app/core/config.py`).

## Impact
- Zero breaking changes to public REST/SSE/OpenAPI or `LayerDocument` contracts.
- Unlocks **8/8 real-model visual tasks at $0 marginal cost** in Mac lite mode (`--no-extra cv`), enabling full-stack `decompose_layers(include_text=True)` E2E verification without paid FAL credits.
