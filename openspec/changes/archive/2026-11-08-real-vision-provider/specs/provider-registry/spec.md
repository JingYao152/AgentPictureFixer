# provider-registry Delta

## MODIFIED Requirements

### Requirement: Priority-ordered image generation
The system SHALL attempt each visual task against configured providers that explicitly declare support for that task, in ascending priority order, and use the first provider that returns a valid result for the task. Task routing SHALL be independent per task: a provider may serve `generate` while another serves `remove_background`, `segment`, `decompose_layers`, `inpaint`, `relight`, or `upscale`.

#### Scenario: Primary provider succeeds
- **WHEN** the highest-priority provider declaring support for the requested task is configured and returns a valid result
- **THEN** the system MUST return that result without contacting lower-priority providers for the task.

#### Scenario: Primary provider fails
- **WHEN** the highest-priority provider for a task errors, times out, or returns an invalid result
- **THEN** the system MUST try the next configured provider that declares that task, in priority order.

#### Scenario: Provider does not declare the task
- **WHEN** a configured provider does not declare support for the requested task
- **THEN** the system MUST NOT send that task to it.

#### Scenario: All providers fail
- **WHEN** every configured provider for a task fails
- **THEN** the system MUST fall back to the local mock provider for that task and report a safe reason for the fallback.

### Requirement: Provider configuration is explicit
Each configured provider SHALL supply its own endpoint, credential, model, priority, and the set of visual tasks it supports; omitting a provider from configuration SHALL leave it entirely unused, and omitting a task from a provider's declared set SHALL leave that task unserved by that provider.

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

## ADDED Requirements

### Requirement: Visual task capability discovery
The system SHALL expose the currently available visual tasks and their serving providers, including whether each task is served by a real provider or only by the mock fallback, without exposing credentials.

#### Scenario: Capability report
- **WHEN** a client requests provider capabilities
- **THEN** the response MUST list every supported task, the providers available for it in priority order, and whether the task currently resolves to mock fallback.

#### Scenario: Credential-free report
- **WHEN** the capability report is returned
- **THEN** it MUST NOT contain API keys, tokens, or full credential-bearing URLs.
