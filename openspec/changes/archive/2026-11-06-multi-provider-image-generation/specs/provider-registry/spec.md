## Purpose

Lets the studio generate images through any configured OpenAI-compatible image service, retrying down a priority list instead of failing outright, while always reporting which upstream actually produced the result.

## ADDED Requirements

### Requirement: Priority-ordered image generation
The system SHALL attempt image generation against configured providers in ascending priority order and use the first provider that returns at least one image.

#### Scenario: Primary provider succeeds
- **WHEN** the highest-priority provider is configured and returns one or more images
- **THEN** the system MUST return those images without contacting lower-priority providers.

#### Scenario: Primary provider fails
- **WHEN** the highest-priority provider errors, times out, or returns no images
- **THEN** the system MUST try the next configured provider in priority order.

#### Scenario: All providers fail
- **WHEN** every configured provider fails
- **THEN** the system MUST fall back to the local mock provider and report a safe reason for the fallback.

### Requirement: Provider configuration is explicit
Each configured provider SHALL supply its own endpoint, credential, model, and priority; omitting a provider from configuration SHALL leave it entirely unused.

#### Scenario: Provider not configured
- **WHEN** a provider has no configuration entry
- **THEN** no request MUST be sent to it.

#### Scenario: Provider without credentials on a non-local endpoint
- **WHEN** a provider's endpoint is not a loopback address and no credential is configured for it
- **THEN** that provider MUST be skipped rather than called.

#### Scenario: Local endpoint without credentials
- **WHEN** a provider's endpoint is a loopback address
- **THEN** it MAY be called without a credential.
