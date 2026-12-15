# Design: DashScope Boundary Hardening & Live Multi-Reference Edit-Chain Verification

## 1. Dimension Alignment Contract
- `_fit_size(width, height)` continues to send DashScope-compliant `[512, 2048]` `parameters.size` strings (`{fitted_width}*{fitted_height}`).
- On `generate()` completion, when `reference_images` are supplied or `_fit_size(width, height) != (width, height)` (clamped `< 512` or `> 2048` dimensions), each downloaded candidate image passes through `asyncio.to_thread(_resize_to_target_sync, image, width, height)`:
  - When `result.size == (width, height)`, the original `bytes` object is returned untouched (zero re-encoding overhead or quality loss).
  - When `result.size != (width, height)` (e.g., sub-512 input clamped to `512*512`, or `qwen-image-3.0-pro` selecting a native aspect-ratio bucket when `reference_images` are supplied), the image is resampled with `Image.Resampling.LANCZOS` to `(width, height)` and encoded as PNG.
  - Standard un-clamped text-only generation requests (`[512, 2048]` with no `reference_images`) skip redundant Pillow decoding and return downloaded bytes directly.

## 2. Unified DashScope Error Code & Transient Retry Mapping
- `_classify_dashscope_code(code_val: object) -> tuple[str, bool] | None`:
  - Normalizes `code = str(code_val).strip() if code_val is not None else ""`. Returns `None` when `code == ""`.
  - Lowercased match:
    - Starts with `"throttling"` or contains any of `("ratequota", "ratelimit", "limitrequests", "toomanyrequests")` -> `(RATE_LIMITED, True)`.
    - Starts with any of `("invalidapikey", "unauthorized", "accessdenied")` -> `(CREDENTIALS_MISSING, False)`.
    - Any other non-empty error code -> `(SERVICE_ERROR, False)`.
- Applied uniformly:
  - **Non-2xx JSON error bodies** (`status_code` not in expected 2xx, after `429`, `401/403`, and `>= 500` status checks): inspect `body.get("code")` and `body.get("output", {}).get("code")` if valid JSON; if classified as `RATE_LIMITED` or `CREDENTIALS_MISSING`, raise that specific `AdapterError` (preserving `retry_after_seconds(response)` on `RATE_LIMITED`), otherwise raise `AdapterError(REQUEST_FAILED)`.
  - **2xx JSON bodies** in `_request`, `submit_async`, and `poll_async`: ignore empty/null `code`; raise classified `AdapterError` on any non-empty `body.get("code")` or `output.get("code")` (checked in `poll_async` prior to generic `task_status in {"FAILED", ...}` fallback so throttled async tasks remain retryable).
- **`_download(url)`**:
  - `httpx.TimeoutException` -> `AdapterError(TIMEOUT, retryable=True)`
  - `httpx.HTTPError` -> `AdapterError(REQUEST_FAILED, retryable=True)`
  - `status_code == 429` -> `AdapterError(RATE_LIMITED, retryable=True, retry_after=retry_after_seconds(response))`
  - `status_code >= 500` -> `AdapterError(REQUEST_FAILED, retryable=True)`
  - Any other non-200 or empty body -> `AdapterError(REQUEST_FAILED, retryable=False)`

## 3. Live Multi-Reference & Worker Complex Edit-Chain Verification
- `backend/tests/e2e/test_live_qwen_complex_chains.py` (marked `@pytest.mark.live`, gated on `REAL_PROVIDER_SMOKE=1`, bounded by `LiveBudget`):
  - **Multi-reference generation**: `VisionTask.GENERATE` with `reference_images=[ref1, ref2]` at `768x1024` and sub-512 `384x384`, asserting exact output dimensions and `cloud:dashscope` provenance.
  - **Multi-reference inpainting**: `VisionTask.INPAINT` with `reference_images=[ref1]` at `640x480`, asserting exact `(640, 480)` dimensions, masked center pixel modification, and unmasked corner pixel preservation.
  - **Stateful 4-step Worker chain**: `select_region_by_prompt` (`remote-sam` `PromptUnsupportedError` -> VLM `ground_region` -> `xlpr8` SAM point mask -> `SelectionService` commit) -> `replace_selection` (resolving active selection from Redis + `reference_layer_ids` via `_load_reference_images` -> `qwen-image-3.0-pro`) -> `relight` (`render_document` composite -> `qwen-image-3.0-pro`) -> `decompose_layers` (`xlpr8` `u2net` cutout + `qwen-image-3.0-pro` background repair).
