## ADDED Requirements

### Requirement: Lock-Free QA Re-Evaluation and Honest Retry Billing
The verification service SHALL release database `FOR UPDATE` row locks before remote VLM re-evaluation, re-observe the retried revision before re-evaluating, only commit/bill retries that actually mutate the document, and degrade gracefully if post-commit Redis publish fails.

#### Scenario: VLM re-evaluation runs outside row lock on fresh observation
- **WHEN** a synchronous-fixable QA defect triggers an automatic retry
- **THEN** the service commits the retry revision and releases `FOR UPDATE` locks before calling `observe_canvas`, `evaluate_level1_diagnostics`, and `evaluate_with_vlm` on the retried revision

#### Scenario: Non-synchronous async visual defects do not create empty revisions or charges
- **WHEN** VLM reports `cutout_halo` or `subject_distortion` in non-mock mode where no synchronous document mutation occurs
- **THEN** the plan downgrades directly to `needs_user_action` without committing an empty `Revision` or billing a `$0.02` `ToolRun`

#### Scenario: Post-commit Redis publish failure degrades cleanly
- **WHEN** `publish_revision_updated` raises an exception after `db.commit()`
- **THEN** the exception is logged without overwriting the committed `verify_status`
