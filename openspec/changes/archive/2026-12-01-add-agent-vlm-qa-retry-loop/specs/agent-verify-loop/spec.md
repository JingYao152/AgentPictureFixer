## MODIFIED Requirements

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
`verify_plan_job` SHALL run Level 1 deterministic diagnostics and Level 2 VLM verdict (`pass`, `minor_fix`, `auto_retry`, `needs_user_action`). Synchronous refinement SHALL remain bounded to `max_verify_rounds = 1` and at most 2 whitelisted steps. Outside the controlled 1x QA retry path (`qa_enabled=true`, optimistic lock satisfied, and metered via an associated `ToolRun`), verification MUST NOT auto-dispatch asynchronous tools.

#### Scenario: Text overflow triggers single-round synchronous refinement
- **WHEN** Level 1 or Level 2 detects that a newly added text layer overflows the canvas boundary
- **THEN** verification MAY apply up to 2 whitelisted `SYNC_DOCUMENT` steps (`adjust_color`, `move_layer`, `scale_layer`, `update_text_layer`, `set_layer_opacity`), increment `verify_round` to `1`, set `verify_status` to `refined`, and MUST NOT trigger a second verification round.

#### Scenario: Asynchronous tool in auto-fix is rejected
- **WHEN** a VLM `minor_fix` verdict proposes an asynchronous tool (such as `inpaint` or `generate_image`) inside `auto_fix_steps` outside the bounded 1x QA retry path
- **THEN** the system MUST discard the auto-fix steps, downgrade the verdict to `needs_user_action`, and surface diagnostic suggestions to the user instead.

## ADDED Requirements

### Requirement: Configurable Four-Category VLM Quality Self-Check
When `AGENT_QA_ENABLED` and `plan.qa_enabled` are true, verification SHALL inspect four defect categories (`subject_distortion`, `cutout_halo`, `text_anomaly`, `crop_out_of_bounds`), persist `QAReport` on `ExecutionPlan.qa_report`, and mirror summary fields into `AgentMessage.meta`. Disabled QA or unexpected evaluator errors SHALL set `verify_status="skipped"` without altering `ExecutionPlan.status="completed"`.

#### Scenario: Four-category QA pass persists structured report
- **WHEN** an `ExecutionPlan` with `qa_enabled=true` completes with no defects across all four categories
- **THEN** the verifier MUST persist `qa_report` (`verdict="pass"`, `defects=[]`, `retry_count=0`), set `verify_status="passed"`, and broadcast the `verify` message via SSE.

#### Scenario: Disabled QA node skips evaluation cleanly
- **WHEN** `AGENT_QA_ENABLED=false` or `plan.qa_enabled=false`
- **THEN** the system MUST set `plan.verify_status="skipped"` without calling the VLM or modifying any revision.

### Requirement: Bounded Single-Attempt Parameter-Adjusted Automatic Retry
When QA returns `verdict="auto_retry"` with `qa_enabled=true` and `qa_retry_count < 1`, the system SHALL verify `session.current_revision_id == plan.completed_revision_id`, re-run the affected step once with adjusted parameters, record an associated `ToolRun`, commit the retried revision, record `QARetryProvenance`, and re-evaluate once. A second retry MUST NEVER occur.

#### Scenario: Cutout halo triggers one automatic parameter-adjusted retry and passes
- **WHEN** initial QA detects `cutout_halo` with `qa_retry_count == 0` while the session revision is unchanged
- **THEN** the system MUST re-run the cutout step once with adjusted edge-feathering/decontamination parameters, record an associated `ToolRun`, commit a new revision, increment `qa_retry_count` to `1`, re-evaluate once, and set `verify_status="retried_passed"`.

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
