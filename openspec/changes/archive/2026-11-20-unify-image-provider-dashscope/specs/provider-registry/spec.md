## ADDED Requirements

### Requirement: DashScope image generation protocol
The system SHALL support text-to-image generation through a provider configured with the `dashscope` wire protocol. A generation request MUST be sent to the provider's `multimodal-generation` endpoint with a single `user` message whose content carries exactly one `text` part and no image part, and MUST name a generation model configured for the `generate` task. Parameters SHALL carry the requested image count as `n`, a `{width}*{height}` size string within the provider's supported bounds, and a disabled watermark. The provider SHALL decode every image URL returned in the response's choice content into image bytes and MUST return them in response order.

#### Scenario: Text prompt produces candidates
- **WHEN** a `dashscope` provider declaring `generate` receives a prompt, width, height, and count
- **THEN** it MUST return the decoded image bytes for every candidate in the upstream response

#### Scenario: Generation request carries no image
- **WHEN** the provider builds a generation request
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
