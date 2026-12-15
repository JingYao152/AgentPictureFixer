# provider-registry Delta Specification

## MODIFIED Requirements

### Requirement: NVIDIA genai image protocol
The system SHALL support providers configured with the `nvidia-genai` wire protocol for both image generation (`{base_url}/genai/{model}`) and hosted CV OCR (`{base_url}/cv/{ocr_model}`). For legacy `flux.1-*` models, generation requests SHALL send `{prompt, width, height, seed, steps}` (`4` steps for `schnell`, `50` otherwise). For `flux.2-*` and `flux-3-*` (`klein`) models, generation requests SHALL send `{prompt, width, height}` without `seed` or `steps` fields forbidden by upstream validation, and SHALL align decoded `artifacts` to the requested `(width, height)`. When `ocr` is declared on a `nvidia-genai` provider, it SHALL send `{"input": [{"type": "image_url", "url": data_uri}]}` to `{base_url}/cv/{ocr_model}` (defaulting to `nvidia/nemotron-ocr-v1` when `task_models["ocr"]` is unset) and normalize polygon detections into pixel-space text boxes.

#### Scenario: Genai request shape
- **WHEN** a `nvidia-genai` provider generates one image from a legacy `flux.1-*` model with explicit width and height
- **THEN** it MUST POST to `{base_url}/genai/{model}` with `prompt`, `width`, `height`, `seed`, and `steps` only.

#### Scenario: Artifacts are decoded
- **WHEN** the upstream returns `artifacts` entries carrying base64 image payloads
- **THEN** the system MUST return the decoded image bytes in the order received.

#### Scenario: Multiple candidates
- **WHEN** more than one candidate image is requested
- **THEN** the provider MUST issue one upstream request per candidate concurrently via `asyncio.gather` over the shared HTTP client and return every decoded image in order.

#### Scenario: Step count follows the model
- **WHEN** the configured legacy `flux.1-*` model identifier contains `schnell`
- **THEN** the request MUST use 4 steps; otherwise it MUST use 50.

#### Scenario: Unsupported task
- **WHEN** a `nvidia-genai` provider is asked to execute a task other than generation or OCR
- **THEN** the request MUST fail with a safe reason instead of sending a genai generation request.

#### Scenario: Upstream denies the request
- **WHEN** the genai endpoint responds with an authorization or not-found error, or with no usable image payload
- **THEN** the system MUST record a credential-free fallback reason and, in hybrid mode, fall back to the mock provider.

#### Scenario: FLUX.2 / FLUX-3 klein generation omits forbidden fields
- **WHEN** a `nvidia-genai` provider configured with `black-forest-labs/flux.2-klein-4b` or `black-forest-labs/flux-3-image-klein` generates an image
- **THEN** it MUST POST `{prompt, width, height}` to `{base_url}/genai/{model}` without `seed` and decode the `SUCCESS` base64 artifact.

#### Scenario: Hosted NIM CV OCR normalizes polygon text detections
- **WHEN** a `nvidia-genai` provider declaring `ocr` executes OCR against `{base_url}/cv/{ocr_model}`
- **THEN** it MUST parse `data[*].text_detections[*]` (`text_prediction` and normalized `bounding_box.points`) into source-pixel text boxes with confidence filtering.

## ADDED Requirements

### Requirement: Remote ONNX super-resolution via `remote-sam`
When `SAM_REMOTE_URL` is configured, the auto-registered `remote-sam` provider (`priority=15`) SHALL declare `upscale` in addition to `segment` and `remove_background`, calling `POST {SAM_REMOTE_URL}/images/upscale` backed by pure-CPU tiled Real-ESRGAN ONNX super-resolution while preserving RGBA transparency and exact requested target dimensions.

#### Scenario: Mac lite mode serves real upscale via remote ONNX service
- **WHEN** `SAM_REMOTE_URL` is configured and optional local CV packages (`--extra cv`) are absent
- **THEN** `GET /api/providers/capabilities` MUST report `remote-sam` for `upscale` (`resolves_to_mock: false`) and `VisionTask.UPSCALE` MUST return super-resolved PNG bytes at `round(width * scale) x round(height * scale)`.
