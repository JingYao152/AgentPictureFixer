# agent-behavior-evaluation Specification

## Purpose
Turns agent quality into a repeatable offline measurement: a versioned set of Chinese editing instructions, explicit expected behavior, recorded model responses, and a report that shows whether a planner change improved or regressed tool selection, parameters, confirmation policy, or failure handling.

## Requirements

### Requirement: Versioned behavior evaluation set

The repository SHALL contain a versioned set of editing instructions with expected behavior. The set MUST cover at least: a single unambiguous action, a composite multi-step action, an instruction whose target layer is ambiguous, an unsupported instruction, an instruction requiring human confirmation, and an asynchronous step that fails then retries.

#### Scenario: Coverage categories are present
- **WHEN** the evaluation set is loaded
- **THEN** every required category MUST map to at least one instruction case and the loader MUST reject a set missing a category.

### Requirement: Explicit behavioral assertions

Each case SHALL declare the expected tool names, allowed ordering constraints, required parameter constraints, expected confirmation behavior, and expected terminal plan status. A case MUST NOT pass by asserting only that a response was returned.

#### Scenario: Wrong tool selection fails
- **WHEN** a case expects `remove_background` followed by `adjust_color` and the planner instead selects `decompose_layers`
- **THEN** the case MUST fail and the report MUST name the actual and expected tool sequences.

#### Scenario: Correct tool with invalid parameter fails
- **WHEN** the expected tool is selected but a required parameter violates its declared constraint, such as an opacity outside its allowed range
- **THEN** the case MUST fail even though the tool name matched.

#### Scenario: Multi-step confirmation is asserted
- **WHEN** a composite instruction produces two or more steps
- **THEN** the case MUST verify that the plan requires confirmation before dispatch.

### Requirement: Deterministic offline execution

The evaluation SHALL run without network access and without real model credentials. Model responses MUST come from recorded fixtures that are keyed by case identifier, and a missing fixture MUST fail the case rather than silently call a live provider.

#### Scenario: No credentials configured
- **WHEN** the evaluation runs with empty provider credentials and no network
- **THEN** every case MUST still execute against its fixture and produce a result.

#### Scenario: Missing fixture is an error
- **WHEN** a case has no recorded model response
- **THEN** the case MUST be marked failed with a missing-fixture reason and MUST NOT attempt a live call.

### Requirement: Machine and human readable report

A completed evaluation SHALL write a JSON report and a Markdown report. Both MUST include the evaluation set version, the pass and fail counts, and per-case detail naming the expected and actual behavior for failures.

#### Scenario: Regression is visible in the report
- **WHEN** a planner change causes two cases to fail
- **THEN** the Markdown report MUST list both failing cases with their expected and actual tool sequences, and the JSON report MUST expose the same detail for tooling.

### Requirement: Verification gate integration

The project quality gate SHALL run the evaluation and SHALL fail when any evaluation case fails.

#### Scenario: Evaluation failure blocks verification
- **WHEN** a developer runs the project verification command and one evaluation case fails
- **THEN** the command MUST exit non-zero and MUST print the failing case identifiers.
