# Proposal: DashScope Multi-Reference Dimension Alignment, Upstream Error Mapping & Complex Edit-Chain Hardening

## Why
1. **`DashScopeAdapter.generate()` Output Dimension Drift**: `_fit_size(width, height)` clamps sub-512 requests (such as `384x384` thumbnails or small canvas backdrops) up to `[512, 2048]`, and `qwen-image-3.0-pro` (particularly when conditioned on `reference_images`) can emit native bucket dimensions differing from the requested `(width, height)`. Unlike `relight()` and `inpaint()`, `generate()` previously returned raw downloaded bytes without aligning dimensions back to `(width, height)`.
2. **Overly Aggressive `"code" in body` Check & Missing `Throttling*` Rate-Limit Mapping**:
   - `_request()` previously treated any presence of `"code"` in a `200 OK` JSON dictionary (`"code" in body`) as `SERVICE_ERROR`, falsely failing when upstream gateways include `"code": ""` or `"code": null` on successful responses.
   - DashScope throttling responses (`Throttling`, `Throttling.RateQuota`, `Throttling.AllocationQuota`, `LimitRequests`, `TooManyRequests`) returned inside JSON bodies (in `_request`, `submit_async`, or `poll_async` `output.code`) were mapped to non-retryable `SERVICE_ERROR` or `REQUEST_FAILED` instead of `AdapterError(RATE_LIMITED, retryable=True)`, preventing router backoff and provider failover.
3. **Result Download (`_download`) Transient Failure Retryability**: `_download()` previously mapped HTTP `>= 500` and HTTP `429` responses from temporary OSS/CDN result URLs to non-retryable `AdapterError(REQUEST_FAILED)` and collapsed `httpx.TimeoutException` into `REQUEST_FAILED` instead of `TIMEOUT`.

## What Changes
1. **`DashScopeAdapter` Upstream Boundary Hardening (`backend/app/providers/dashscope_adapter.py`)**:
   - Add `_resize_to_target_sync(image_data, width, height)` (using `LANCZOS` resampling when dimensions differ while preserving exact raw bytes when dimensions already match) and apply it to `generate()` outputs across both sync and async modes, as well as `_align_size_sync` / `_composite_inpaint_sync`.
   - Centralize DashScope error-code classification in `_classify_dashscope_code()` / `_raise_for_dashscope_code()`, ignoring empty/null `code` values, mapping `Throttling*` / `*RateQuota*` / `LimitRequests` / `TooManyRequests` to `AdapterError(RATE_LIMITED, retryable=True, retry_after=...)`, mapping `InvalidApiKey` / `Unauthorized` / `AccessDenied` to `AdapterError(CREDENTIALS_MISSING)`, and applying consistent checks across `_request`, `submit_async`, and `poll_async` (both top-level `body.code` and `output.code`, plus HTTP `401/403` parity in `poll_async`).
   - Harden `_download()` to map `httpx.TimeoutException` to `TIMEOUT (retryable=True)`, HTTP `429` to `RATE_LIMITED (retryable=True, retry_after=...)`, and HTTP `>= 500` to `REQUEST_FAILED (retryable=True)`.
2. **Unit & Live Multi-Reference / Complex Edit-Chain Stress Verification**:
   - Expand `backend/tests/test_dashscope_adapter.py` to cover empty `code` tolerance, `Throttling*` mapping across sync/async paths, `_download` transient retryability, and `generate()` dimension alignment.
   - Add `backend/tests/e2e/test_live_qwen_complex_chains.py` (`@pytest.mark.live`, `REAL_PROVIDER_SMOKE=1`) verifying live `qwen-image-3.0-pro` multi-reference `GENERATE` (non-square `768x1024` + sub-512 `384x384` clamping alignment), multi-reference `INPAINT` (`640x480` masked edit + unmasked pixel preservation), and a 4-step stateful Worker edit chain (`select_region_by_prompt` -> `replace_selection` with `reference_layer_ids` -> `relight` -> `decompose_layers`).

## Impact
- Zero breaking changes to REST APIs, OpenAPI schema, or `LayerDocument` schema.
- Improves resilience under DashScope TokenPlan rate limits and guarantees exact pixel dimensions for downstream canvas/template composition.
