# provider-registry Delta

## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: NVIDIA genai image protocol
The system SHALL support providers configured with the `nvidia-genai` wire protocol. Such a provider MUST send image generation requests to `{base_url}/genai/{model}` with a JSON body containing only the prompt, width, height, a seed, and a step count; the body MUST NOT carry a model name, image count, size string, or response format. Generated images MUST be decoded from the response's `artifacts` entries and their base64 payloads. When several candidates are requested, the provider MUST issue one request per candidate. Requests for models whose identifier contains `schnell` MUST use 4 steps; all other models MUST default to 50 steps.

#### Scenario: Genai request shape
- **WHEN** a `nvidia-genai` provider generates one image from a prompt with explicit width and height
- **THEN** it MUST POST to `{base_url}/genai/{model}` with `prompt`, `width`, `height`, `seed`, and `steps` only.

#### Scenario: Artifacts are decoded
- **WHEN** the upstream returns `artifacts` entries carrying base64 image payloads
- **THEN** the system MUST return the decoded image bytes in the order received.

#### Scenario: Multiple candidates
- **WHEN** more than one candidate image is requested
- **THEN** the provider MUST issue one upstream request per candidate and return every decoded image.

#### Scenario: Step count follows the model
- **WHEN** the configured model identifier contains `schnell`
- **THEN** the request MUST use 4 steps; otherwise it MUST use 50.

#### Scenario: Unsupported task
- **WHEN** a `nvidia-genai` provider is asked to execute a task other than generation
- **THEN** the request MUST fail with a safe reason instead of sending a genai generation request.

#### Scenario: Upstream denies the request
- **WHEN** the genai endpoint responds with an authorization or not-found error, or with no usable image payload
- **THEN** the system MUST record a credential-free fallback reason and, in hybrid mode, fall back to the mock provider.
