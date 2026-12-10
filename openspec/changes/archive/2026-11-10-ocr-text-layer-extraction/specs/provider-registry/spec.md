# provider-registry Delta

## MODIFIED Requirements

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
