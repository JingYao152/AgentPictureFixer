## MODIFIED Requirements

### Requirement: Bounded Single-Attempt Parameter-Adjusted Automatic Retry
When QA returns `verdict="auto_retry"` with `qa_enabled=true` and `qa_retry_count < 1`, the system SHALL verify `session.current_revision_id == plan.completed_revision_id`. For synchronous-fixable document defects (or deterministic `VISION_PROVIDER_MODE=mock` `[qa-retry]` runs), the system SHALL apply the parameter-adjusted repair scoped to `defect.layer_id` when specified (including high-contrast `font_color` fallback for `low_contrast` text defects), record an associated `ToolRun` with `cost=0.0` for in-process synchronous mutations, commit the retried revision, record `QARetryProvenance`, and re-evaluate once. For non-synchronous async visual defects (`cutout_halo`, `subject_distortion`) in non-mock mode where no synchronous document mutation occurs, the system SHALL downgrade directly to `needs_user_action` without committing an empty revision or recording a billed `ToolRun`. A second retry MUST NEVER occur.

#### Scenario: Synchronous text defect triggers targeted automatic retry with zero external cost
- **WHEN** initial QA detects `text_anomaly` or `crop_out_of_bounds` targeting a specific `defect.layer_id` with `qa_retry_count == 0` while the session revision is unchanged
- **THEN** the system MUST apply the parameter-adjusted fix only to the targeted layer (including `font_color` adjustment for `low_contrast`), commit a new revision, record an associated `ToolRun` with `cost=0.0`, increment `qa_retry_count` to `1`, re-evaluate once, and set `verify_status="retried_passed"` when re-evaluation passes.

#### Scenario: Persistent defect after 1 retry stops and escalates to user
- **WHEN** QA still detects a defect after `qa_retry_count == 1`
- **THEN** the system MUST NOT trigger a second retry, MUST set `verify_status="needs_user_action"`, and MUST attach actionable suggestions in `AgentMessage.meta`.

#### Scenario: Concurrent user edit aborts automatic retry
- **WHEN** the user commits a manual edit before the QA retry writes its revision
- **THEN** the system MUST abort the retry, record `provenance.outcome="aborted_conflict"`, and set `verify_status="needs_user_action"` without overwriting the canvas.

### Requirement: Lock-Free QA Re-Evaluation and Honest Retry Billing
The verification service SHALL release database `FOR UPDATE` row locks before remote VLM re-evaluation, claim the verification round atomically in the first transaction so concurrent or redelivered `verify_plan_job` runs cannot duplicate VLM calls or `verify` messages, publish `revision_updated` immediately after committing the retry revision, mark `verify_status="skipped"` if post-retry VLM re-evaluation times out or raises an error, only commit retries that actually mutate the document with `cost=0.0` for in-process mutations, and degrade gracefully if post-commit Redis publish fails.

#### Scenario: Post-retry VLM timeout or error marks plan skipped instead of retried_passed
- **WHEN** a retry revision is committed and the subsequent `evaluate_with_vlm` call raises a timeout or runtime error while Level 1 diagnostics report no issues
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
