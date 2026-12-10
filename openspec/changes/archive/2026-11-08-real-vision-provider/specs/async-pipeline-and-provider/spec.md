# async-pipeline-and-provider Delta

## MODIFIED Requirements

### Requirement: BaseVisionProvider Contract & MockVisionProvider Pipeline
The system SHALL define an abstract asynchronous `BaseVisionProvider` interface specifying visual AI operations (`generate_image`, `remove_background`, `segment`, `decompose_layers`, `inpaint`, `relight`, `upscale`). Each provider SHALL declare the set of operations it can serve. A provider that declares an operation MUST execute it against a real upstream service; a provider MUST NOT silently delegate a declared operation to the mock implementation. The system SHALL retain a `MockVisionProvider` using `pyvips` that synthesizes resolution-accurate images, transparent alpha cutouts, grid coordinate markings, timestamps, and valid BlurHash strings in memory without invoking external paid APIs, and the mock SHALL be used only when explicitly selected for development or when every real provider for the requested operation fails.

#### Scenario: Mock text-to-image synthesis
- **WHEN** `generate_image` is called with prompt text, aspect ratio, and count in mock mode
- **THEN** `MockVisionProvider` MUST generate the requested number of high-quality image binaries with gradient fills and watermark text, along with matching image metadata and valid BlurHash strings.

#### Scenario: Mock background removal with alpha cutout
- **WHEN** `remove_background` is called with an image asset in mock mode
- **THEN** `MockVisionProvider` MUST return an RGBA PNG with an elliptical center alpha cutout preserving foreground subject pixels and clearing background pixels to transparent zero.

#### Scenario: Declared operation executes against a real upstream
- **WHEN** a provider declares `remove_background` and is selected for that task
- **THEN** it MUST call its upstream service and MUST NOT return a mock-synthesized result.

#### Scenario: Mock is an explicit fallback
- **WHEN** every real provider for a task fails or no real provider is configured
- **THEN** the system MUST use the mock provider and report a safe fallback reason.

## ADDED Requirements

### Requirement: Task-level execution guarantees
For every asynchronous visual task, the worker SHALL record which provider produced the result, map upstream progress into the existing 0–100% progress channel, apply a configured timeout and bounded retry policy, and surface a stable error code when the task fails. A task failure MUST NOT be reported as success.

#### Scenario: Provider provenance is recorded
- **WHEN** an asynchronous visual task completes
- **THEN** the tool run MUST record the provider and model that produced the result without exposing credentials.

#### Scenario: Upstream timeout
- **WHEN** a provider call exceeds the configured timeout
- **THEN** the task MUST fail with a timeout error code and the plan MUST follow its existing failure path.

#### Scenario: No silent mock success
- **WHEN** a real provider is configured for a task but the call fails and mock fallback is disabled
- **THEN** the task MUST fail rather than return a mock result.

#### Scenario: Progress reflects upstream stages
- **WHEN** a provider reports intermediate stages for a task
- **THEN** the worker MUST publish monotonically non-decreasing progress values between 0 and 100.
