# provider-registry Delta

## ADDED Requirements

### Requirement: Hosted task provider protocol

The system SHALL support providers configured with the `fal` wire protocol in addition to the existing `openai` and `nvidia-genai` protocols. A `fal` provider SHALL send each declared task to the model configured for that task at the provider's base URL using the platform's synchronous request shape, SHALL authenticate with the configured credential, and SHALL decode the returned image reference or binary payload into encoded image bytes. A `fal` provider that declares a task MUST execute that task against its upstream and MUST NOT return a mock result.

#### Scenario: Per-task model routing

- **WHEN** a `fal` provider declares `remove_background` and configures a model for it
- **THEN** the provider MUST send that task to the configured model and return its decoded image bytes.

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

The system SHALL provide at least one real provider implementation for each of `remove_background`, `segment`, `decompose_layers`, `inpaint`, `relight`, and `upscale`, in addition to `generate`. Each such task SHALL have a documented default model and SHALL be executable through the same priority-ordered task router as generation.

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
