# Proposal: Remote Pure-CPU Inpaint & Relight Zero-Cost Fallback on `remote-sam`

## Why
1. **Post-TokenPlan Continuity (2026-12-21 Expiry Risk)**: In Mac lite mode (`--no-extra cv`), `inpaint` and `relight` currently depend exclusively on cloud DashScope (`priority=5`) or FAL (`priority=10`), and composite `decompose_layers` (`remove_background` + `inpaint`) also relies on DashScope for its background-inpaint step. When DashScope TokenPlan expires on `2026-12-21` (or when `DASHSCOPE_API_KEY` is absent, rate-limited, or unavailable), `inpaint`, `relight`, and composite `decompose_layers` would degrade to the local mock provider, dropping Mac lite mode from `8/8` real tasks to `5/8`.
2. **Zero-VRAM Remote Compute Utilization**: The dedicated `xlpr8:18791` microservice (`scripts/remote_sam_service.py`) already runs pure-CPU ONNX/OpenCV/Pillow inference (`0 MiB` GPU VRAM) for `segment`, `remove_background`, and `upscale`. Extending it with pure-CPU `POST /images/edits` (inpaint) and `POST /images/relight` provides an always-available, `$0` marginal cost real fallback while strictly preserving `0 MiB` GPU VRAM on `xlpr8`.

## What Changes
1. **Extend `scripts/remote_sam_service.py` (deployed to `xlpr8:~/.sam-inference-svc/server.py`)**:
   - Add `POST /images/edits` (aligned with `OpenAICompatibleAdapter.inpaint`): decodes `image` and `mask` (handling both white-RGB alpha masks and grayscale/opaque masks), validates pixel limits, dilates the mask with an elliptical kernel, runs pure-CPU OpenCV Telea inpainting (`cv2.INPAINT_TELEA`, downscaling oversized masks/images safely and blending back with a Gaussian-feathered seam), preserves RGBA alpha if present, and returns `{"image": <base64 PNG>}`.
   - Add `POST /images/relight` (aligned with `OpenAICompatibleAdapter.relight`): parses lighting direction, color temperature, and exposure/contrast keywords (English and Chinese) from `prompt`, applies a smooth pure-CPU directional key-light / rim-light / spotlight gradient, color-temperature balance, and soft S-curve tone mapping in `float32`, preserves exact `(width, height)` and alpha channel, and returns `{"image": <base64 PNG>}`.
   - Expose additive `"inpaint_available": true` and `"relight_available": true` fields on `GET /health`.
2. **Auto-Register `INPAINT` and `RELIGHT` Fallback on `remote-sam` (`backend/app/core/config.py`)**:
   - In `Settings.image_providers()`, extend the auto-registered `remote-sam` provider (`priority=15`, `protocol="openai"`) task list to `[SEGMENT, REMOVE_BACKGROUND, UPSCALE, INPAINT, RELIGHT]`.
   - Preserve priority precedence: DashScope (`priority=5`) and FAL (`priority=10`) remain primary whenever configured and healthy; `remote-sam` (`priority=15`) serves as the automatic zero-cost real fallback for `inpaint`, `relight`, and composite `decompose_layers` (`remote-sam` cutout + `remote-sam` inpaint).
3. **Offline & Live Verification**:
   - Update unit tests in `test_provider_profiles.py`, `test_config.py`, `test_provider_capabilities.py`, `test_cloud_provider.py`, and add `test_remote_sam_service.py` covering `/images/edits`, `/images/relight`, mask formats, validation errors, `8/8` `resolves_to_mock=false` without `DASHSCOPE_API_KEY` or `--extra cv`, and composite `decompose_layers` failover.

## Impact
- Zero breaking changes to public REST/SSE/OpenAPI schemas, `OpenAICompatibleAdapter` wire contracts, or `LayerDocument` formats.
- Guarantees **8/8 real visual tasks (`resolves_to_mock: false`) at $0 marginal cost** in Mac lite mode even after DashScope TokenPlan expiration, with `0 MiB` GPU VRAM usage on `xlpr8`.
