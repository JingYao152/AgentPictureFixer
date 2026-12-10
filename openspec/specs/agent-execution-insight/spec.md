# agent-execution-insight Specification

## Purpose
Makes every agent edit explainable after the fact: which plan ran, which steps executed, which provider attempts succeeded or failed, how long each took, and what the run cost, so a user or engineer can diagnose a bad result without reading server logs.

## Requirements

### Requirement: Plan and step execution record

The system SHALL retain a queryable execution record for every plan it creates and every step that plan dispatches. The record MUST include the plan identifier, session identifier, ordered steps, each step's tool name, terminal or in-flight status, dispatch time, completion time, and any error identifier.

#### Scenario: Multi-step plan leaves a complete record
- **WHEN** a confirmed plan dispatches three steps and the second step fails
- **THEN** the record MUST contain all three steps in plan order, with the first step marked succeeded, the second marked failed with an error identifier, and the third marked cancelled or pending as executed.

#### Scenario: Synchronous step records execution time
- **WHEN** a `SYNC_DOCUMENT` step mutates the document in process
- **THEN** the record MUST include that step's start and end time without creating an asynchronous run.

### Requirement: Provider attempt detail

Each model call made on behalf of an asynchronous step SHALL record one entry per attempt. An entry MUST carry the provider name, the model used, the attempt ordinal, the elapsed duration, the outcome (`succeeded`, `timeout`, `rate_limited`, `failed`), and whether the returned content came from a real provider or the mock fallback.

#### Scenario: Retry after a transient failure
- **WHEN** a provider attempt times out and the configured retry succeeds on the second attempt
- **THEN** the record MUST contain two attempt entries for that step, the first with a timeout outcome and the second with a succeeded outcome, and MUST identify which attempt produced the saved result.

#### Scenario: All providers fail and mock is used
- **WHEN** every configured provider fails and hybrid routing falls back to mock output
- **THEN** the attempt entries MUST preserve the real failure reasons and the run MUST be marked as mock-sourced with a fallback reason.

### Requirement: Run summary

The system SHALL expose a summary for each plan and each asynchronous run containing total wall-clock duration, number of provider attempts, number of failed attempts, number of retries, and accumulated cost. The summary MUST count failed and retried attempts in cost, not only the successful call.

#### Scenario: Cost includes retries
- **WHEN** a run makes two provider attempts that each declare a per-call cost
- **THEN** the reported cost MUST equal the sum of both attempts rather than the cost of the successful attempt alone.

#### Scenario: Empty or mock-only run
- **WHEN** a run completed entirely from mock output
- **THEN** the summary MUST report zero provider cost and MUST still report elapsed duration and attempt count.

### Requirement: Authorized read access

Execution records SHALL be readable only by the owner of the session. A request for another user's record MUST return the same not-found response used for a missing record.

#### Scenario: Cross-user access is denied
- **WHEN** an authenticated user requests the execution record of a session owned by a different user
- **THEN** the system MUST respond with not found and MUST NOT reveal whether the record exists.

### Requirement: Execution detail presentation

The editor SHALL present the current or most recent plan with its step statuses and, for asynchronous steps, the provider attempts, elapsed time, source, and failure reason. The presentation MUST NOT block canvas interaction while loading.

#### Scenario: Failed step is inspectable in the editor
- **WHEN** a plan finishes with a failed asynchronous step
- **THEN** the editor MUST show that step's failure reason and the attempts that preceded it, without requiring a page reload.

### Requirement: Credential-safe traces

Execution records MUST NOT contain API keys, authorization headers, provider credentials, or raw provider request bodies.

#### Scenario: Trace payload review
- **WHEN** an execution record is serialized for the client
- **THEN** the payload MUST exclude secret configuration values while retaining provider name, model identifier, timing, outcome, and public failure reason.

### Requirement: Per-Turn Compare and One-Click Revert Actions
For every completed AI turn that created revisions with an identifiable `beforeRevisionId` parent, `AgentBar` SHALL expose Hold to Compare, Split Compare, and Revert Before Turn actions on the turn card. Revert MUST flush pending local edits first and MUST be disabled during active AI runs, reverting, or when already on `beforeRevisionId`.

#### Scenario: Completed multi-step AI turn exposes turn-level compare and revert
- **WHEN** an AI ReAct or Plan turn completes after producing revisions `rev-4` and `rev-5` from parent `rev-3`
- **THEN** the turn card MUST display Hold to Compare, Split Compare, and Revert Before Turn actions bound to `beforeRevisionId = rev-3` and `afterRevisionId = rev-5`
- **WHEN** the user clicks Revert Before Turn while idle
- **THEN** the editor MUST flush any pending local edits and restore `rev-3` via the existing revision revert flow

#### Scenario: Revert disabled during active AI execution
- **WHEN** another AI turn is submitting or an async task is `queued` or `running`
- **THEN** the Revert Before Turn button MUST be disabled to prevent concurrent revision conflicts

### Requirement: Collapsed-Drawer Post-AI Quick Action Pill
When a mutating AI edit completes while the AgentBar conversation drawer is collapsed, `StudioBottomDock` SHALL render a dismissible floating glass pill (`PostAiResultPill`) offering Hold to Compare, Split Compare, and Revert Before Turn. The pill MUST clear on a new local edit, new AI turn, branch switch, or Dismiss click.

#### Scenario: Collapsed drawer surfaces quick compare/revert pill on completion
- **WHEN** an async AI edit finishes with a valid `(beforeRevisionId, afterRevisionId)` while the AgentBar drawer is collapsed
- **THEN** `PostAiResultPill` MUST appear in `StudioBottomDock` with Hold to Compare, Split Compare, Revert, and Dismiss actions
- **WHEN** the user clicks Dismiss or starts a subsequent edit
- **THEN** `PostAiResultPill` MUST disappear cleanly
