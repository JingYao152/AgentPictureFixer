# agent-verify-loop Specification

## Purpose

Provides bounded, asynchronous post-execution visual verification and single-round synchronous self-refinement after an agent plan completes, with optimistic concurrency protection and failure isolation.

## Requirements

### Requirement: Asynchronous Post-Completion Verification Trigger
When an `ExecutionPlan` linked to a conversation turn settles to `completed` with `verify_round == 0` and contains at least one visual-mutating step, the system SHALL record `completed_revision_id`, broadcast `plan_updated`, and enqueue `verify_plan_job` keyed by `verify:{plan_id}`. Passive verification MUST NOT create a `ToolRun` or consume queue quota; however, any vision model call invoked by a bounded QA retry MUST be recorded as an associated `ToolRun` for `usage_svc.py` metering.

#### Scenario: Completed visual plan enqueues verification without blocking canvas refresh
- **WHEN** a plan containing `adjust_color` or `decompose_layers` settles to `completed` with `verify_round == 0`
- **THEN** the system MUST broadcast `plan_updated` with `status: "completed"` immediately and enqueue `verify_plan_job` with job id `verify:{plan_id}` without creating a `ToolRun` for the initial passive check.

#### Scenario: QA automatic retry records an associated ToolRun for usage metering
- **WHEN** `verify_plan_job` executes a bounded 1x QA retry that invokes a vision model under `qa_enabled=true`
- **THEN** the system MUST persist an associated `ToolRun` linked to the session/plan/user and reference its `tool_run_id` in `QARetryProvenance` so `usage_svc.py` accurately tracks usage and cost.

#### Scenario: Revert-only or already-verified plan skips verification
- **WHEN** a plan contains only `revert_revision` or already has `verify_round >= 1`
- **THEN** the system MUST set `verify_status` to `skipped` and MUST NOT enqueue `verify_plan_job`.

### Requirement: Two-Level Verification Pipeline and Bounded Synchronous Refinement
`verify_plan_job` SHALL run Level 1 deterministic diagnostics and Level 2 VLM verdict (`pass`, `minor_fix`, `auto_retry`, `needs_user_action`) using concurrent before/after observations, pooled `LLMClientFactory` VLM clients with circuit-breaker protection, and a 30s total timeout budget. Synchronous refinement SHALL stay bounded to `max_verify_rounds = 1` and at most 2 whitelisted steps; outside the controlled 1x QA retry path, verification MUST NOT auto-dispatch async tools.

#### Scenario: Text overflow triggers single-round synchronous refinement
- **WHEN** Level 1 or Level 2 detects that a newly added text layer overflows the canvas boundary
- **THEN** verification MAY apply up to 2 whitelisted `SYNC_DOCUMENT` steps (`adjust_color`, `move_layer`, `scale_layer`, `update_text_layer`, `set_layer_opacity`), increment `verify_round` to `1`, set `verify_status` to `refined`, and MUST NOT trigger a second verification round.

#### Scenario: Asynchronous tool in auto-fix is rejected
- **WHEN** a VLM `minor_fix` verdict proposes an asynchronous tool (such as `inpaint` or `generate_image`) inside `auto_fix_steps` outside the bounded 1x QA retry path
- **THEN** the system MUST discard the auto-fix steps, downgrade the verdict to `needs_user_action`, and surface diagnostic suggestions to the user instead.

#### Scenario: Open LLM circuit breaker skips Level 2 verification immediately
- **WHEN** the `LLMClientFactory` circuit breaker for the verify VLM endpoint is `OPEN`
- **THEN** `verify_plan_job` MUST fast-fail Level 2 evaluation without network wait, set `plan.verify_status = "skipped"`, and keep `plan.status = "completed"`.

### Requirement: Optimistic Concurrency Guard and Failure Isolation
Before committing any `minor_fix` revision, `verify_plan_job` SHALL lock the `EditSession` and verify that `session.current_revision_id == plan.completed_revision_id`. If the user has already modified the canvas in the meantime, verification MUST abort the automatic write and emit a diagnostic suggestion message instead. If `verify_plan_job` encounters a model timeout or error, it SHALL mark `plan.verify_status = "skipped"` and MUST NOT alter the `completed` status of the `ExecutionPlan`.

#### Scenario: Concurrent user edit aborts automatic refinement
- **WHEN** the user edits the canvas after plan completion before `verify_plan_job` commits its refinement
- **THEN** `verify_plan_job` MUST NOT overwrite the user's revision and MUST emit a `verify` message describing the finding without mutating the document.

#### Scenario: Verification failure leaves completed plan intact
- **WHEN** the VLM call inside `verify_plan_job` times out or raises an error
- **THEN** `plan.verify_status` MUST become `skipped` and `plan.status` MUST remain `completed`.

### Requirement: Configurable Four-Category VLM Quality Self-Check
When `AGENT_QA_ENABLED` and `plan.qa_enabled` are true, verification SHALL inspect four defect categories (`subject_distortion`, `cutout_halo`, `text_anomaly`, `crop_out_of_bounds`), persist `QAReport` on `ExecutionPlan.qa_report`, and mirror summary fields into `AgentMessage.meta`. Disabled QA or unexpected evaluator errors SHALL set `verify_status="skipped"` without altering `ExecutionPlan.status="completed"`.

#### Scenario: Four-category QA pass persists structured report
- **WHEN** an `ExecutionPlan` with `qa_enabled=true` completes with no defects across all four categories
- **THEN** the verifier MUST persist `qa_report` (`verdict="pass"`, `defects=[]`, `retry_count=0`), set `verify_status="passed"`, and broadcast the `verify` message via SSE.

#### Scenario: Disabled QA node skips evaluation cleanly
- **WHEN** `AGENT_QA_ENABLED=false` or `plan.qa_enabled=false`
- **THEN** the system MUST set `plan.verify_status="skipped"` without calling the VLM or modifying any revision.

### Requirement: Bounded Single-Attempt Parameter-Adjusted Automatic Retry
On `verdict="auto_retry"` (`qa_enabled=true`, `qa_retry_count < 1`), the verifier SHALL check `session.current_revision_id == plan.completed_revision_id`. Sync-fixable defects (or mock `[qa-retry]`) SHALL apply a `defect.layer_id`-scoped fix, record a `cost=0.0` `ToolRun`, commit, log provenance, and re-evaluate once. Non-sync visual defects in non-mock mode SHALL downgrade to `needs_user_action` with no empty revision or charge. No second retry MAY occur.

#### Scenario: Synchronous text defect triggers targeted automatic retry with zero external cost
- **WHEN** initial QA detects `text_anomaly` or `crop_out_of_bounds` targeting a specific `defect.layer_id` with `qa_retry_count == 0` while the session revision is unchanged
- **THEN** the system MUST apply the parameter-adjusted fix only to the targeted layer (including `font_color` adjustment for `low_contrast`), commit a new revision, record an associated `ToolRun` with `cost=0.0`, increment `qa_retry_count` to `1`, re-evaluate once, and set `verify_status="retried_passed"` when re-evaluation passes.

#### Scenario: Persistent defect after 1 retry stops and escalates to user
- **WHEN** QA still detects a defect after `qa_retry_count == 1`
- **THEN** the system MUST NOT trigger a second retry, MUST set `verify_status="needs_user_action"`, and MUST attach actionable suggestions in `AgentMessage.meta`.

#### Scenario: Concurrent user edit aborts automatic retry
- **WHEN** the user commits a manual edit before the QA retry writes its revision
- **THEN** the system MUST abort the retry, record `provenance.outcome="aborted_conflict"`, and set `verify_status="needs_user_action"` without overwriting the canvas.

### Requirement: Deterministic QA Behavior Under Mock Vision Mode
Under `VISION_PROVIDER_MODE=mock`, the QA node SHALL run a deterministic zero-cost evaluator with no live VLM calls: `[qa-retry]` triggers one retry ending in `retried_passed`, `[qa-fail]` fails both attempts (`needs_user_action`), and other prompts evaluate Level 1 diagnostics deterministically.

#### Scenario: Deterministic mock retry loop in automated tests
- **WHEN** a plan executes under `VISION_PROVIDER_MODE=mock` with `[qa-retry]` in `user_prompt`
- **THEN** `verify_plan_job` MUST finish with `verify_status="retried_passed"`, `qa_retry_count=1`, a recorded retry `ToolRun`, and `qa_report.mode="mock"`.

### Requirement: Plan Schema Contract and Frontend QA Provenance UI
`backend/app/schemas/plan.py` SHALL add `"retried_passed"` to `VerifyStatus` and expose `qa_enabled`, `qa_retry_count`, and `qa_report` on `PlanResponse`, synced via `just gen-api` / `npm run gen:api`. `PlanReviewCard.tsx` and `AgentBar.tsx` SHALL render localized EN/ZH QA badges and an accessible collapsible provenance drawer with unit tests.

#### Scenario: User inspects automatic retry provenance in PlanReviewCard
- **WHEN** a plan finishes with `verify_status="retried_passed"` and non-empty `qa_report.provenance`
- **THEN** `PlanReviewCard` MUST display the localized "Auto-Retried · Passed" badge (`role="status"`) and toggling the `aria-expanded` provenance button MUST show defect tags, retry count (`1/1`), parameter diff, and revision link.

### Requirement: Lock-Free QA Re-Evaluation and Honest Retry Billing
The verifier SHALL release `FOR UPDATE` locks before concurrent `asyncio.gather` observations and remote VLM re-evaluation, atomically advance `verify_round=1` in tx1, publish `revision_updated` after tx1 commits, set `verify_status="skipped"` on post-retry VLM errors, circuit-open fast-fails, or 30s budget timeouts, record `cost=0.0` for sync retries, and degrade cleanly on Redis publish failure.

#### Scenario: Post-retry VLM timeout or error marks plan skipped instead of retried_passed
- **WHEN** a retry revision is committed and the subsequent `evaluate_with_vlm` call raises a timeout, circuit-open error, runtime error, or exceeds the 30-second verification budget while Level 1 diagnostics report no issues
- **THEN** the service MUST set `plan.verify_status="skipped"` and `plan.verify_round=1` (NEVER `retried_passed`), MUST keep `plan.status="completed"`, and MUST still have published `revision_updated` for the committed retry revision.

#### Scenario: Concurrent or redelivered verify job during VLM re-evaluation is a no-op
- **WHEN** a second `verify_plan_job` starts after tx1 commits `retried_rev` while tx1's worker is awaiting remote VLM re-evaluation
- **THEN** the second job MUST exit cleanly as already verified/claimed without invoking VLM again or inserting a duplicate `verify` message.

#### Scenario: VLM re-evaluation runs outside row lock on fresh observation
- **WHEN** a synchronous-fixable QA defect triggers an automatic retry
- **THEN** the service commits the retry revision, advances `verify_round=1`, releases `FOR UPDATE` locks, publishes `revision_updated`, and calls `observe_canvas`, `evaluate_level1_diagnostics`, and `evaluate_with_vlm` on the retried revision.

#### Scenario: Non-synchronous async visual defects do not create empty revisions or charges
- **WHEN** VLM reports `cutout_halo` or `subject_distortion` in non-mock mode where no synchronous document mutation occurs
- **THEN** the plan downgrades directly to `needs_user_action` without committing an empty `Revision` or billing a `ToolRun`.

#### Scenario: Post-commit Redis publish failure degrades cleanly
- **WHEN** `publish_revision_updated` raises an exception after `db.commit()`
- **THEN** the exception is logged without overwriting the committed `verify_status`.

### Requirement: Concurrent Before-After Observation and Bounded Verification Budget
`verify_svc` SHALL run `before_obs` and `after_obs` concurrently via `asyncio.gather` using isolated short-lived DB sessions whenever `started_rev_id != completed_rev_id`, and reuse `before_obs` when both revision IDs match. Total verification execution SHALL be bounded by `asyncio.wait_for(..., timeout=30.0)`, setting `plan.verify_status = "skipped"` on timeout without altering `plan.status = "completed"`.

#### Scenario: Distinct before and after revisions are observed concurrently
- **WHEN** `verify_plan` runs on a completed plan where `started_rev_id != completed_rev_id`
- **THEN** `before_obs` and `after_obs` MUST be dispatched concurrently via `asyncio.gather` using isolated DB sessions, cutting observation wall-clock time without raising SQLAlchemy session concurrency errors.

#### Scenario: Verification exceeding 30-second total budget degrades cleanly to skipped
- **WHEN** combined canvas observation and VLM evaluation in `verify_plan` exceeds 30.0 seconds
- **THEN** `asyncio.wait_for` MUST cancel the stalled work, mark `plan.verify_status = "skipped"`, and preserve `plan.status = "completed"`.

### Requirement: Cached Model Structured-Output Capability
`verify_svc` SHALL construct its VLM client via `LLMClientFactory` and cache per-`(model_name, normalized_base_url)` `structured_output` support flags in-process. On a non-timeout structured-output failure, `verify_svc` SHALL cache `False` so subsequent verifications invoke plain JSON mode directly without a redundant failed RTT.

#### Scenario: Unsupported structured output is cached after first fallback
- **WHEN** a configured VLM endpoint raises a non-timeout error on `with_structured_output(VerifyVerdict)` and succeeds via plain JSON fallback
- **THEN** subsequent `evaluate_with_vlm` calls against the same `(model_name, base_url)` MUST skip `with_structured_output` and invoke plain JSON mode directly in a single RTT.

#### Scenario: Transient timeout does not permanently disable structured output
- **WHEN** `with_structured_output(VerifyVerdict)` raises `TimeoutError` or `APITimeoutError`
- **THEN** `verify_svc` MUST propagate the timeout for circuit-breaker accounting and MUST NOT cache structured output as unsupported.
