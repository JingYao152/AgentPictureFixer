## ADDED Requirements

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

## MODIFIED Requirements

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

### Requirement: NVIDIA genai image protocol
The system SHALL support providers configured with the `nvidia-genai` wire protocol, sending `{prompt, width, height, seed, steps}` to `{base_url}/genai/{model}` and decoding base64 `artifacts`. For multiple candidates, the provider MUST issue one request per candidate concurrently via `asyncio.gather` over the shared HTTP/2 client while preserving order. Models containing `schnell` MUST use 4 steps; others MUST default to 50 steps.

#### Scenario: Genai request shape
- **WHEN** a `nvidia-genai` provider generates one image from a prompt with explicit width and height
- **THEN** it MUST POST to `{base_url}/genai/{model}` with `prompt`, `width`, `height`, `seed`, and `steps` only.

#### Scenario: Artifacts are decoded
- **WHEN** the upstream returns `artifacts` entries carrying base64 image payloads
- **THEN** the system MUST return the decoded image bytes in the order received.

#### Scenario: Multiple candidates
- **WHEN** more than one candidate image is requested
- **THEN** the provider MUST issue one upstream request per candidate concurrently via `asyncio.gather` over the shared HTTP client and return every decoded image in order.

#### Scenario: Step count follows the model
- **WHEN** the configured model identifier contains `schnell`
- **THEN** the request MUST use 4 steps; otherwise it MUST use 50.

#### Scenario: Unsupported task
- **WHEN** a `nvidia-genai` provider is asked to execute a task other than generation
- **THEN** the request MUST fail with a safe reason instead of sending a genai generation request.

#### Scenario: Upstream denies the request
- **WHEN** the genai endpoint responds with an authorization or not-found error, or with no usable image payload
- **THEN** the system MUST record a credential-free fallback reason and, in hybrid mode, fall back to the mock provider.
