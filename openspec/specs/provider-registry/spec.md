# provider-registry Specification

## Purpose

Lets the studio generate images through any configured image service, retrying down a priority list instead of failing outright, while always reporting which upstream actually produced the result.

## Requirements

### Requirement: Priority-ordered image generation
The system SHALL attempt each visual task against configured providers that explicitly declare support for that task, in ascending priority order, and use the first provider that returns a valid result for the task. Task routing SHALL be independent per task: a provider may serve `generate` while another serves `remove_background`, `segment`, `decompose_layers`, `ocr`, `inpaint`, `relight`, or `upscale`.

#### Scenario: Primary provider succeeds
- **WHEN** the highest-priority provider declaring support for the requested task is configured and returns a valid result
- **THEN** the system MUST return that result without contacting lower-priority providers for the task.

#### Scenario: Primary provider fails
- **WHEN** the highest-priority provider for a task errors, times out, or returns an invalid result
- **THEN** the system MUST try the next configured provider that declares that task, in priority order.

#### Scenario: Provider does not declare the task
- **WHEN** a configured provider does not declare support for the requested task
- **THEN** the system MUST NOT send that task to it.

#### Scenario: OCR is routed independently
- **WHEN** one provider declares `generate` and another declares `ocr`
- **THEN** each task MUST route only to the provider that declares it.

#### Scenario: All providers fail
- **WHEN** every configured provider for a task fails
- **THEN** the system MUST fall back to the local mock provider for that task and report a safe reason for the fallback.

### Requirement: Provider configuration is explicit
Each configured provider SHALL supply its own endpoint, credential, model, priority, the set of visual tasks it supports, and the wire protocol used to reach it; omitting a provider from configuration SHALL leave it entirely unused, and omitting a task from a provider's declared set SHALL leave that task unserved by that provider. A provider whose protocol is not declared SHALL be treated as OpenAI-compatible.

#### Scenario: Provider not configured
- **WHEN** a provider has no configuration entry
- **THEN** no request MUST be sent to it.

#### Scenario: Provider without credentials on a non-local endpoint
- **WHEN** a provider's endpoint is not a loopback address and no credential is configured for it
- **THEN** that provider MUST be skipped rather than called.

#### Scenario: Local endpoint without credentials
- **WHEN** a provider's endpoint is a loopback address
- **THEN** it MAY be called without a credential.

#### Scenario: Task omitted from provider declaration
- **WHEN** a provider is configured without a given task in its declared task set
- **THEN** the router MUST NOT select that provider for that task.

#### Scenario: Protocol omitted
- **WHEN** a provider configuration declares no protocol
- **THEN** the system MUST use the OpenAI-compatible wire protocol for it.

### Requirement: Visual task capability discovery
The system SHALL expose the currently available visual tasks and their serving providers, including whether each task is served by a real provider or only by the mock fallback, without exposing credentials.

#### Scenario: Capability report
- **WHEN** a client requests provider capabilities
- **THEN** the response MUST list every supported task, the providers available for it in priority order, and whether the task currently resolves to mock fallback.

#### Scenario: Credential-free report
- **WHEN** the capability report is returned
- **THEN** it MUST NOT contain API keys, tokens, or full credential-bearing URLs.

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

### Requirement: Hosted task provider protocol

The system SHALL support providers configured with the `fal` wire protocol in addition to the existing `openai` and `nvidia-genai` protocols. A `fal` provider SHALL send each declared task to the model configured for that task at the provider's base URL using the platform's synchronous request shape, SHALL authenticate with the configured credential, and SHALL decode the returned payload into encoded image bytes for image-producing tasks or into normalized text boxes for `ocr`. A `fal` provider that declares a task MUST execute that task against its upstream and MUST NOT return a mock result.

#### Scenario: Per-task model routing

- **WHEN** a `fal` provider declares `remove_background` and configures a model for it
- **THEN** the provider MUST send that task to the configured model and return its decoded image bytes.

#### Scenario: OCR result decoding

- **WHEN** a `fal` provider declares `ocr` and the upstream returns recognized text with bounding boxes
- **THEN** the provider MUST return normalized text boxes carrying text, pixel coordinates, and optional confidence
- **AND** it MUST NOT require an image payload for this task.

#### Scenario: Per-task model override

- **WHEN** a provider configures `task_models` for one task
- **THEN** that task MUST use the override while every other task continues to use the default model.

#### Scenario: Missing credential

- **WHEN** a non-loopback `fal` provider has no configured credential
- **THEN** the router MUST skip it without sending a request.

#### Scenario: Upstream rejection

- **WHEN** the `fal` endpoint returns a non-success status, an empty result, or an unusable payload
- **THEN** the adapter MUST raise a safe, credential-free error and the router MUST continue with the next provider.

### Requirement: Real provider coverage for non-generation tasks

The system SHALL provide at least one real provider implementation for each of `remove_background`, `segment`, `decompose_layers`, `ocr`, `inpaint`, `relight`, and `upscale`, in addition to `generate`. Each such task SHALL have a documented default model and SHALL be executable through the same priority-ordered task router as generation.

#### Scenario: Task served by a real provider

- **WHEN** a real provider declares a non-generation task and is configured with valid credentials
- **THEN** the system MUST execute that task against the upstream and report the provider and model as its provenance.

#### Scenario: Capability report distinguishes real and mock

- **WHEN** a client requests provider capabilities
- **THEN** each task MUST report whether it resolves to a real provider or only to the mock fallback.

#### Scenario: Real mode without a real provider

- **WHEN** the system runs in real-only mode and no configured provider declares the requested task
- **THEN** the task MUST fail rather than return a mock result.

#### Scenario: Default model per task

- **WHEN** a provider is configured without a task-specific model
- **THEN** the system MUST use the documented default model for that task.

#### Scenario: OCR default model

- **WHEN** a `fal` provider declares `ocr` without a task-specific model override
- **THEN** the system MUST use the documented default OCR model
- **AND** the capability report MUST identify that provider as serving `ocr`.

### Requirement: Provider capabilities are visible in the editor

The editor SHALL consume the provider capability report and show, before the user starts a task, which visual tasks resolve to a real provider and which resolve only to the mock fallback. The display MUST NOT expose credentials and MUST remain available after the task starts.

#### Scenario: Mock-only tasks are disclosed before execution

- **WHEN** the editor loads and a visual task has no real provider configured
- **THEN** the interface MUST indicate that the task will use simulated output

#### Scenario: Real task is not mislabeled

- **WHEN** a task is served by a configured real provider
- **THEN** the interface MUST indicate that it is served by a real provider and MAY show the provider name

#### Scenario: Capability failure degrades safely

- **WHEN** the capability report cannot be fetched
- **THEN** the editor MUST continue to work and MUST NOT claim that mock results are real

### Requirement: Retryable provider failures use bounded backoff
Provider calls failing with retryable conditions (rate limiting, timeout, transient upstream error) SHALL retry with bounded exponential backoff and random jitter under a configured attempt limit. Upstream `Retry-After` delays MUST be capped as `min(retry_after, provider_retry_cap_seconds) + random.uniform(0, 1.0)`. When `retry_after > 15` seconds, the worker SHALL re-enqueue via ARQ `_defer_by` with a unique `_job_id` to release its slot instead of sleeping inline. Non-retryable failures MUST NOT retry the same provider.

#### Scenario: Rate limit uses backoff
- **WHEN** a provider returns HTTP 429 (including with an oversized `Retry-After` header such as `300` while `provider_retry_cap_seconds` is `30`)
- **THEN** the computed delay MUST be capped at `min(retry_after, provider_retry_cap_seconds) + random.uniform(0, 1.0)` with random jitter and MUST NOT retry immediately or sleep uncapped inline.

#### Scenario: Long Retry-After releases worker slot via ARQ defer
- **WHEN** a provider returns HTTP 429 with `Retry-After: 25` (> 15s) and no healthy fallback provider serves the request
- **THEN** the worker MUST record `defer_count` in `ToolRun.result_data["_runtime"]`, release its slot, and re-enqueue the run via ARQ `_defer_by` with a unique `_job_id` (such as `f"{tool_run_id}:defer:{defer_count}"`) instead of holding the worker coroutine asleep.

#### Scenario: Retry budget is bounded
- **WHEN** a provider keeps failing with retryable errors
- **THEN** the system MUST stop after the configured attempt limit and fail the task with a stable error.

#### Scenario: Non-retryable failure does not retry
- **WHEN** a provider rejects a request because of invalid credentials or an unsupported task
- **THEN** the system MUST NOT retry that provider and MUST continue to the next eligible provider or fail.

### Requirement: Provider and user concurrency are bounded
The system SHALL enforce a configurable distributed concurrency limit across worker replicas per provider key bucket (`sem:provider:{adapter.name}:{api_key_hash[:8]}`) and per user (`sem:user:{user_id}`) using a Redis Lua `ZSET` lease semaphore with automatic TTL expiration, and SHALL bound queued runs per user. A user at the queue limit MUST be rejected with a stable, localizable error rather than allowing unbounded queue growth.

#### Scenario: Per-provider concurrency cap
- **WHEN** more concurrent calls across worker replicas target one provider and API key hash than its configured limit
- **THEN** excess calls MUST wait on the shared Redis `ZSET` semaphore `sem:provider:{adapter.name}:{api_key_hash[:8]}` without exceeding the upstream limit, while distinct BYOK keys MUST use independent buckets.

#### Scenario: Crashed lease holder does not deadlock semaphore
- **WHEN** a worker crashes while holding a Redis semaphore lease
- **THEN** the lease entry in the `ZSET` MUST expire automatically via its score/TTL and subsequent Lua `acquire` calls MUST prune it without manual intervention.

#### Scenario: Per-user queue cap
- **WHEN** a user already has the maximum allowed queued runs
- **THEN** a new asynchronous request MUST be rejected with a stable quota error and MUST NOT create a run.

### Requirement: DashScope image generation protocol
The system SHALL support text-to-image and multi-reference conditional image generation through a provider configured with the `dashscope` wire protocol. A generation request MUST be sent to the provider's `multimodal-generation` endpoint with a single `user` message whose content carries ordered `image` data-URI parts for each supplied `reference_images` entry (when present) followed by one `text` prompt part, and MUST name a generation model configured for the `generate` task. Parameters SHALL carry the requested image count as `n`, a `{width}*{height}` size string clamped within the provider's `[512, 2048]` bounds, and a disabled watermark. The provider SHALL decode every image URL returned in the response's choice content into image bytes in response order, align each candidate to the caller's requested `(width, height)` when upstream output dimensions differ (preserving exact bytes when dimensions already match), ignore empty or null `code` fields on successful JSON payloads, map DashScope `Throttling*` / `*RateQuota*` / `LimitRequests` / `TooManyRequests` error codes across synchronous and asynchronous flows to retryable `RATE_LIMITED` errors, and mark temporary result-URL download timeouts, HTTP `429`, and HTTP `>= 500` responses as retryable.

#### Scenario: Text prompt produces candidates
- **WHEN** a `dashscope` provider declaring `generate` receives a prompt, width, height, and count
- **THEN** it MUST return the decoded image bytes for every candidate in the upstream response

#### Scenario: Generation request carries no image
- **WHEN** the provider builds a text-only generation request without `reference_images`
- **THEN** the message content MUST contain only the text prompt and MUST NOT include an image part

#### Scenario: Multiple candidates requested
- **WHEN** more than one candidate is requested
- **THEN** the request MUST carry the count as `n` and the provider MUST parse each returned choice, not only the first

#### Scenario: Size is clamped to the supported range
- **WHEN** the requested width or height falls outside the provider's supported edit bounds
- **THEN** the provider MUST request a size within those bounds while preserving aspect ratio

#### Scenario: Upstream rejection is safe
- **WHEN** the generation endpoint returns a rate-limit, credential, server, or malformed response
- **THEN** the provider MUST raise a credential-free, categorized error so the router can retry or continue to the next provider

#### Scenario: Output dimensions align to requested width and height
- **WHEN** a `dashscope` generation request specifies `(width, height)` that is scaled by `_fit_size` (such as `< 512`) or upstream returns native bucket dimensions differing from `(width, height)` (such as during multi-reference generation)
- **THEN** the provider MUST resize each returned candidate cleanly to `(width, height)` while leaving already-matching output bytes untouched.

#### Scenario: Empty error code on HTTP 200 succeeds while Throttling codes are retryable
- **WHEN** DashScope returns `"code": ""` or `"code": null` alongside valid output choices, or returns a `Throttling*` / `*RateQuota*` error code in `_request`, `submit_async`, or `poll_async`
- **THEN** empty/null `code` fields MUST NOT raise an error, and `Throttling*` / `*RateQuota*` error codes MUST raise `AdapterError(RATE_LIMITED, retryable=True)`.

#### Scenario: Transient result download failure is retryable
- **WHEN** downloading a DashScope output image URL encounters a timeout, HTTP `429`, or HTTP `>= 500`
- **THEN** the provider MUST raise a retryable `AdapterError` (`TIMEOUT`, `RATE_LIMITED`, or `REQUEST_FAILED` respectively).

### Requirement: Budget profile routes image work to DashScope
The budget provider profile SHALL configure the DashScope provider to serve `generate` and `inpaint`, and SHALL configure the local CV provider to serve `remove_background`, `segment`, `ocr`, `decompose_layers`, `relight`, and `upscale`. The DashScope provider MUST use the generation model for `generate` and the edit model for `inpaint`, both configurable. When generation through DashScope fails, the router SHALL continue with the next configured generation provider before any mock fallback, and the capability report SHALL show the resulting task-to-provider assignment.

#### Scenario: Budget matrix is reported
- **WHEN** the budget profile is active with a DashScope credential
- **THEN** capability discovery MUST report DashScope as a provider for `generate` and `inpaint`, and local CV as a provider for `upscale`

#### Scenario: Generation falls back to the next provider
- **WHEN** the DashScope generation request fails and another configured provider declares `generate`
- **THEN** the router MUST attempt that provider and report DashScope's failure in the attempt trace

#### Scenario: Per-task model selection
- **WHEN** the DashScope provider generates an image and inpaints an image
- **THEN** each request MUST use the model configured for that task, falling back to the provider default only when no per-task model is configured

### Requirement: Multi-Reference Image Conditioning Capability
`BaseVisionProvider` and task adapters SHALL declare whether each task supports `reference_images` (`supports_multi_reference`). `CloudAPIProvider` SHALL route requests carrying `reference_images` only to adapters declaring multi-reference support for that task, and `GET /api/providers/capabilities` SHALL expose `supports_multi_reference` per task.

#### Scenario: Capability report exposes multi-reference support
- **WHEN** a client queries `GET /api/providers/capabilities` with DashScope configured for `generate` and `inpaint`
- **THEN** the capability rows for `generate` and `inpaint` MUST report `supports_multi_reference: true`.

### Requirement: Per-User BYOK Provider Resolution
When resolving providers for a user's visual task or capability query (`GET /api/providers/capabilities`), `CloudAPIProvider` SHALL apply that user's saved BYOK profile and credentials first, falling back to global environment configuration only for fields the user has not overridden. One user's BYOK credentials MUST NEVER be used for another user's requests.

#### Scenario: User BYOK overrides global mock fallback
- **WHEN** the server has no global `FAL_API_KEY` configured, and User A saves a valid `fal` key with `profile="performance"`
- **THEN** `GET /api/providers/capabilities` and worker tasks for User A MUST resolve non-generation tasks to `fal`, while User B continues to see the global fallback.

### Requirement: Provider profiles

The system SHALL support a `PROVIDER_PROFILE` configuration with three values: `budget`, `performance`, and `custom`. The default SHALL be `custom`, which uses only explicitly configured providers and preserves the pre-profile behavior.

A `budget` profile SHALL select a preset that serves `generate` and `inpaint` through a configured DashScope image provider, and `remove_background`, `segment`, `ocr`, `decompose_layers`, `relight`, and `upscale` through a local CV provider. A `performance` profile SHALL select a preset that serves every non-generation task through the configured fal provider, with generation continuing to use the explicitly configured generation provider (for example NVIDIA).

Explicit provider entries SHALL continue to participate in routing by priority and MAY override a preset provider for the same task. The planner configuration SHALL remain independent of the profile.

#### Scenario: Budget profile selects the cheap provider set

- **WHEN** `PROVIDER_PROFILE=budget` and the DashScope and local CV providers are configured
- **THEN** generation and `inpaint` MUST route to DashScope, with any explicitly configured generation provider attempted after DashScope fails, and `remove_background`, `segment`, `ocr`, `decompose_layers`, `relight`, and `upscale` MUST route to the local CV provider.

#### Scenario: Performance profile selects fal

- **WHEN** `PROVIDER_PROFILE=performance` and the NVIDIA and fal providers are configured
- **THEN** generation MUST route to NVIDIA and every non-generation task MUST route to fal.

#### Scenario: Custom profile preserves explicit configuration

- **WHEN** `PROVIDER_PROFILE` is unset or `custom`
- **THEN** the system MUST route only to providers explicitly configured by the deployment, preserving the pre-profile behavior.

#### Scenario: Explicit provider overrides a preset

- **WHEN** an explicitly configured provider declares a task also declared by the active profile's preset and has a higher priority
- **THEN** the router MUST attempt the explicit provider first.

#### Scenario: Missing budget credential

- **WHEN** `PROVIDER_PROFILE=budget` and the DashScope credential is absent
- **THEN** `generate` MUST continue with the next configured generation provider or the mock fallback, `inpaint` MUST be reported as resolving to mock in hybrid mode (or fail in real-only mode), and the service MUST still start and serve the remaining tasks.

#### Scenario: Missing local CV dependency

- **WHEN** `PROVIDER_PROFILE=budget` and the local CV runtime is not installed
- **THEN** the local CV tasks MUST be reported as resolving to mock in hybrid mode (or fail in real-only mode), and the service MUST still start.

### Requirement: Profile is visible in capability discovery

The capability report SHALL include the active profile and SHALL continue to report, for every supported task, the serving providers in priority order and whether the task resolves to the mock fallback. The report MUST NOT expose credentials.

#### Scenario: Capability report includes profile

- **WHEN** a client requests provider capabilities
- **THEN** the response MUST include the active profile name and the per-task provider list and mock-resolution flag.

#### Scenario: Profile switch does not change contracts

- **WHEN** the deployment changes `PROVIDER_PROFILE` and restarts
- **THEN** tool names, tool parameter schemas, API routes, SSE event names, and `LayerDocument` structure MUST remain unchanged; only provider routing and provenance MAY change.

### Requirement: Shared HTTP/2 Connection Pool and Non-Blocking Adapter Execution
All HTTP provider adapters SHALL reuse a worker-scoped shared `httpx.AsyncClient(http2=importlib.util.find_spec("h2") is not None, limits=Limits(max_connections=200, max_keepalive_connections=50))` initialized in `worker.startup` and closed via `aclose()` in `worker.shutdown`, passing BYOK auth headers per request. `DashScopeAdapter` MUST offload Pillow and `_data_uri` via `asyncio.to_thread`, use `self.timeout_for(task)`, propagate `Retry-After` on 429, and fetch multi-image URLs concurrently.

#### Scenario: Shared HTTP/2 client is reused across adapters and closed on shutdown
- **WHEN** the worker starts up, executes multiple provider requests across different adapters and BYOK users, and then shuts down
- **THEN** all adapters MUST reuse the single shared `httpx.AsyncClient` (enabling HTTP/2 when `h2` is installed and falling back cleanly to HTTP/1.1 otherwise) without leaking file descriptors, each request MUST carry its own BYOK authorization header, and `worker.shutdown` MUST call `aclose()` on the shared client.

#### Scenario: DashScope image compositing and encoding do not block the event loop
- **WHEN** `DashScopeAdapter.inpaint` or `_edit` encodes input images or composites the edited result with a blurred mask
- **THEN** `_data_uri` encoding and all Pillow operations MUST execute inside `asyncio.to_thread` rather than synchronously on the asyncio event loop.

#### Scenario: DashScope honors per-task timeout and Retry-After
- **WHEN** `DashScopeAdapter` executes a task with a configured per-task timeout or receives HTTP 429 with a `Retry-After` header
- **THEN** the HTTP request MUST use `self.timeout_for(task)` and the raised `AdapterError(RATE_LIMITED, retryable=True)` MUST preserve the parsed `retry_after` value.

#### Scenario: Multi-image downloads execute concurrently
- **WHEN** `DashScopeAdapter` or `OpenAICompatibleAdapter` receives multiple image URLs in a response
- **THEN** the adapter MUST fetch all URLs concurrently via `asyncio.gather` while preserving response order.

### Requirement: Distributed Sliding-Window Provider Circuit Breaker
`CloudAPIProvider` SHALL maintain a Redis sliding-window circuit breaker keyed by `cb:{adapter.name}:{api_key_hash[:8]}`. When 60-second failure rate exceeds 50% with at least 10 samples, the circuit MUST enter `OPEN` for 30 seconds, causing `CloudAPIProvider` to skip the provider immediately and fail over to the next priority provider. After 30 seconds, a single `HALF_OPEN` probe MUST either close the circuit on success or re-open it for 30 seconds on failure.

#### Scenario: Failing provider trips circuit breaker and triggers immediate failover
- **WHEN** a provider accumulates at least 10 calls within 60 seconds with a failure rate exceeding 50%
- **THEN** its circuit MUST enter `OPEN` for 30 seconds, and subsequent requests MUST skip that provider immediately and route to the next priority provider.

#### Scenario: Circuit breaker recovers via HALF_OPEN probe
- **WHEN** the 30-second `OPEN` window expires and a single probe request succeeds
- **THEN** the circuit MUST transition back to `CLOSED` and resume normal routing to that provider.

#### Scenario: Failed HALF_OPEN probe re-opens circuit
- **WHEN** the 30-second `OPEN` window expires and the `HALF_OPEN` probe request fails
- **THEN** the circuit MUST return to `OPEN` for another 30 seconds without allowing a stampede of concurrent probes.

### Requirement: Asynchronous Upstream Task Submission Decoupling
`FalAdapter` and `DashScopeAdapter` SHALL support asynchronous upstream submission (`queue.fal.run` for Fal and `X-DashScope-Async: enable` for DashScope) so long-running jobs submit a task ID, persist polling metadata in `ToolRun.result_data["_runtime"]`, and release the worker slot. In this phase, submitted tasks SHALL resume via bounded ARQ `_defer_by` polling with unique `_job_id`s; webhook callbacks are deferred as a future extension.

#### Scenario: Fal submits to async queue and resumes via deferred polling
- **WHEN** `FalAdapter` runs in async queue mode for a generative task
- **THEN** it MUST submit the payload to `queue.fal.run`, persist `request_id` and status/response URLs in `ToolRun.result_data["_runtime"]`, release the worker slot, and poll via ARQ `_defer_by` with a unique `_job_id` until completion.

#### Scenario: DashScope submits with async header and polls to completion
- **WHEN** `DashScopeAdapter` runs in async mode
- **THEN** it MUST send `X-DashScope-Async: enable`, record the returned `task_id` in `ToolRun.result_data["_runtime"]`, release the worker slot via ARQ `_defer_by` with a unique `_job_id`, and download output images once the upstream task reports `SUCCEEDED`.

### Requirement: Remote ONNX super-resolution via `remote-sam`
When `SAM_REMOTE_URL` is configured, the auto-registered `remote-sam` provider (`priority=15`) SHALL declare `upscale` in addition to `segment` and `remove_background`, calling `POST {SAM_REMOTE_URL}/images/upscale` backed by pure-CPU tiled Real-ESRGAN ONNX super-resolution while preserving RGBA transparency and exact requested target dimensions.

#### Scenario: Mac lite mode serves real upscale via remote ONNX service
- **WHEN** `SAM_REMOTE_URL` is configured and optional local CV packages (`--extra cv`) are absent
- **THEN** `GET /api/providers/capabilities` MUST report `remote-sam` for `upscale` (`resolves_to_mock: false`) and `VisionTask.UPSCALE` MUST return super-resolved PNG bytes at `round(width * scale) x round(height * scale)`.
