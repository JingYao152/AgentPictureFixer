## ADDED Requirements

### Requirement: Provider profiles

The system SHALL support a `PROVIDER_PROFILE` configuration with three values: `budget`, `performance`, and `custom`. The default SHALL be `custom`, which uses only explicitly configured providers and preserves the pre-profile behavior.

A `budget` profile SHALL select a preset that serves generation through the configured NVIDIA provider, `inpaint` and `upscale` through a DashScope image-edit provider, `remove_background`, `segment`, `ocr`, and `decompose_layers` through a local CV provider, and `relight` through local color adjustment. A `performance` profile SHALL select a preset that serves generation through the configured NVIDIA provider and every non-generation task through the configured fal provider.

Explicit provider entries SHALL continue to participate in routing by priority and MAY override a preset provider for the same task. The planner configuration SHALL remain independent of the profile.

#### Scenario: Budget profile selects the cheap provider set

- **WHEN** `PROVIDER_PROFILE=budget` and the NVIDIA, DashScope, and local CV providers are configured
- **THEN** generation MUST route to NVIDIA, `inpaint` and `upscale` MUST route to DashScope, `remove_background`, `segment`, `ocr`, and `decompose_layers` MUST route to the local CV provider, and `relight` MUST route to the local color-adjustment provider.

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
- **THEN** `inpaint` and `upscale` MUST be reported as resolving to mock in hybrid mode (or fail in real-only mode), and the service MUST still start and serve the remaining tasks.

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
