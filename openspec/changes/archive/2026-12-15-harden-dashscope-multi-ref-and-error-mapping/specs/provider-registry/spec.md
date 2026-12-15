# provider-registry Delta Specification

## MODIFIED Requirements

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
