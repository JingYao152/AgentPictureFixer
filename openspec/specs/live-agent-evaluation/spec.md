# live-agent-evaluation Specification

## Purpose
Measures how the real planning model behaves on the repository's existing editing-instruction set, so planner prompt, tool-schema, or model changes can be checked against a stored baseline instead of only against hand-written fixtures.

## Requirements

### Requirement: Live planner evaluation channel

The evaluation suite SHALL provide a live channel that runs every case whose expected behavior is a single-shot planner outcome (`plan`, `reply`, `unsupported`, or `clarify`) against the configured planning model. Cases that declare `expected.error` SHALL be evaluated as unsupported expectations even when their declared mode defaults to `plan`. The live model MUST be bound to the production tool schemas before use, so that plan cases receive real tool calls rather than prose. Clarification MUST go through a configured clarification model with the same no-retry and timeout settings as the plan model. Cases driven by `scripted_responses` ReAct sequences SHALL remain offline-only because they exercise code guardrails rather than model behavior.

#### Scenario: Live plan cases use the configured model

- **WHEN** the live channel runs with a configured planning model
- **THEN** every plan case MUST obtain its tool calls from the model's response rather than from the case fixture, and the report MUST name the model that produced them

#### Scenario: Live model is bound to tool schemas

- **WHEN** the live channel builds its plan model
- **THEN** the model MUST carry the production tool schema bindings, so plan cases can return tool calls

#### Scenario: Scripted ReAct cases are reported as skipped

- **WHEN** the live channel runs
- **THEN** cases that declare `scripted_responses` MUST NOT be executed live, MUST be reported with a `skipped` status naming their offline guardrail scope, and MUST be excluded from the pass-rate denominator

#### Scenario: No planning model configured

- **WHEN** the live channel starts and no planning model is configured or constructible
- **THEN** it MUST skip with an explicit reason and a distinct skip exit status, and MUST NOT fall back to fixture replay while reporting a live result

#### Scenario: Unavailable model response fails the case

- **WHEN** a live plan or reply case receives an `unavailable` outcome, a timeout, or an exception from the model
- **THEN** that case MUST be reported as failed and MUST NOT pass by having no tool calls

#### Scenario: Clarification fallback fails the case

- **WHEN** a live clarify case receives the deterministic fallback instead of a model reply
- **THEN** that case MUST be reported as failed

#### Scenario: Conversational assertions stay decidable

- **WHEN** a reply, unsupported, or clarification case runs live
- **THEN** the case MUST assert the routed mode, the absence of tool calls, and a non-empty reply, and MUST NOT compare exact reply wording

### Requirement: Live run reporting and regression baseline

A live run SHALL produce a report separate from the offline report. The report MUST state the pass rate over executed cases, the tool-selection accuracy, the number of parameter-constraint assertions that held out of those evaluated, the model invocation count, the latency p50 and p95 computed over individual invocations, and the model identifier. Tool-selection accuracy MUST mean the fraction of executed plan cases whose observed tool sequence matches the case's expected sequence under its declared ordering.

The report SHALL be comparable against a stored baseline of per-case pass states. A run MUST fail when a case in a `REQUIRED_CATEGORIES` category that passed in the baseline now fails. When no baseline exists, the run MUST report its results without failing. When the baseline names a different model than the current run, the run MUST fail unless baseline replacement was explicitly requested.

#### Scenario: Baseline comparison blocks a regression

- **WHEN** a live run turns a required-category case that passed in the stored baseline into a failure
- **THEN** the run MUST exit non-zero and the report MUST list the regressed cases with their expected and actual tools

#### Scenario: First run without a baseline succeeds

- **WHEN** a live run finds no stored baseline
- **THEN** it MUST report its results and exit successfully, marking the report as having no baseline

#### Scenario: Baseline for a different model is not comparable

- **WHEN** the stored baseline names a different model than the current run
- **THEN** the run MUST fail with a model-mismatch reason unless baseline replacement was explicitly requested

#### Scenario: Report exposes per-invocation latency and call count

- **WHEN** a live run completes
- **THEN** the report MUST include the model invocation count and latency percentiles computed over every individual model invocation, including the follow-up calls inside a single plan case

### Requirement: Live run cost and credential boundaries

A live run SHALL bound the number of model invocations it may make and SHALL terminate the whole run before exceeding that bound rather than truncating it. The bound MUST remain effective even though the production planning and clarification paths catch ordinary exceptions and degrade to fallback outcomes. Live model construction MUST disable SDK-level retries and set an explicit request timeout so one counted invocation corresponds to at most one upstream request. Reports MUST NOT contain provider credentials, and the shared report write path MUST reject content that matches a credential pattern. The live runner MUST install a log filter that redacts credential patterns from log records before they are emitted.

#### Scenario: Invocation budget terminates the run

- **WHEN** a live run would exceed its configured maximum number of model invocations
- **THEN** the whole run MUST stop with a budget-exceeded result naming how many invocations were attempted, instead of continuing with fallback outcomes

#### Scenario: Credential-like content is rejected

- **WHEN** a report payload about to be written contains a value matching a known credential pattern
- **THEN** the write MUST be refused with an error naming the offending field

#### Scenario: Live logs stay credential-free

- **WHEN** the live runner emits a log record whose message contains a value matching a known credential pattern
- **THEN** the emitted output MUST contain a redacted placeholder instead of the value

### Requirement: Offline evaluation remains the default and stays offline

The project verification gate SHALL continue to run only the offline, network-free evaluation. The offline path MUST NOT construct or invoke any chat model, including the clarification fallback path, and MUST clear cached planner and clarification models when switching between offline and live modes. Live evaluation MUST require explicit opt-in.

#### Scenario: Default verification stays offline

- **WHEN** a developer runs the project verification command with no live opt-in
- **THEN** only fixture replay MUST run, and no model client may be constructed or invoked

#### Scenario: Offline clarification uses the deterministic fallback

- **WHEN** an offline case expects a clarification reply and has no recorded reply fixture
- **THEN** the case MUST evaluate against the deterministic fallback without constructing a clarification model

#### Scenario: Live run is opt-in

- **WHEN** a developer requests the live evaluation explicitly
- **THEN** it MUST run against the configured model and write its results to the live report path, leaving the offline report untouched
