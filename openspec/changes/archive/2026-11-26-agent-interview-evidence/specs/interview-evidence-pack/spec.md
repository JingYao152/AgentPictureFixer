## Purpose

Provides the delivery layer for presenting this repository as an interview-ready portfolio project: one verification command that proves the codebase is healthy, one end-to-end path that runs without paid model access, and documentation that binds every claimed technical point to executable code and tests.

## ADDED Requirements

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

### Requirement: Interview documentation coverage

The repository SHALL contain interview documentation covering the ten technical themes of the reference tutorial: authentication, provider abstraction and mock switching, asynchronous queue with event streaming, canvas editor and layer document, planning model and graph orchestration, unified tool registry shared by UI and agent, region selection, layer decomposition, multi-step plan validation and human confirmation, and containerized delivery.

#### Scenario: Every theme is present
- **WHEN** the documentation index is inspected
- **THEN** all ten themes MUST be listed with a dedicated section.

#### Scenario: Theme without implemented evidence
- **WHEN** a theme describes behavior that the current code does not implement
- **THEN** the documentation MUST label it as a planned extension rather than describing it as implemented.

### Requirement: Evidence-bound statements

Every technical claim in the interview documentation MUST reference the file path and symbol or test that supports it. Quantitative claims MUST come from a recorded test output, evaluation report, or execution record.

#### Scenario: Claim cites its evidence
- **WHEN** the documentation states that plan validation detects cycles
- **THEN** it MUST link to the validation implementation and to at least one test that exercises the cycle case.

#### Scenario: No unsupported metrics
- **WHEN** the documentation states a performance, cost, or accuracy number
- **THEN** the number MUST be reproducible from a committed test, report, or trace rather than estimated from memory.

### Requirement: Interview question bank

The documentation SHALL include a question-and-answer section for likely interviewer follow-ups, covering at least planning strategy trade-offs, tool-call reliability, failure recovery, concurrency and idempotency, cost control, evaluation method, and the boundary between synchronous document edits and asynchronous worker jobs. Each answer MUST describe an actual trade-off made in this repository and the alternative that was rejected.

#### Scenario: Answer references a real decision
- **WHEN** an interviewer asks why synchronous tools bypass the queue
- **THEN** the answer MUST describe the latency and consistency reason used in this project and MUST name the code path that enforces it.
