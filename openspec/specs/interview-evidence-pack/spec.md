# interview-evidence-pack Specification

## Purpose
Provides the delivery layer for presenting this repository as an interview-ready portfolio project: one verification command that proves the codebase is healthy, one end-to-end path that runs without paid model access, and documentation that binds every claimed technical point to executable code and tests.

## Requirements

### Requirement: Single verification command

The project SHALL provide one command that runs backend lint, backend strict type checking, backend tests, frontend lint, frontend type checking, and frontend tests in a defined order. The command MUST stop and exit non-zero when any stage fails.

#### Scenario: Backend stage fails
- **WHEN** the verification command runs and a backend test fails
- **THEN** the command MUST report the failing stage and exit non-zero without presenting the run as successful.

#### Scenario: All stages pass
- **WHEN** every stage passes
- **THEN** the command MUST exit zero and print a per-stage summary of what ran.

### Requirement: Model-free end-to-end smoke path

The repository SHALL provide a smoke path that exercises registration or login, session creation, mock image generation, plan creation, and export without a real model provider, without network access to a model vendor, and without paid credentials. The smoke path MUST use the existing mock provider routing rather than a test-only bypass of production code.

#### Scenario: Smoke path succeeds offline
- **WHEN** a developer runs the smoke command with no provider credentials configured
- **THEN** it MUST complete against the mock provider and MUST report the created session and exported artifact.

#### Scenario: Smoke path surfaces a broken contract
- **WHEN** a backend response shape required by the smoke path changes incompatibly
- **THEN** the smoke command MUST fail with the mismatched step named.
