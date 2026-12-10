## Purpose

Provides bounded, asynchronous post-execution visual verification and single-round synchronous self-refinement after an agent plan completes, with optimistic concurrency protection and failure isolation.

## ADDED Requirements

### Requirement: Asynchronous Post-Completion Verification Trigger
When an `ExecutionPlan` linked to a conversation turn settles to `completed` with `verify_round == 0` and contains at least one visual-mutating step (excluding pure revert-only plans), the system SHALL record `completed_revision_id`, broadcast `plan_updated` immediately so the canvas refreshes without delay, and enqueue an ARQ `verify_plan_job` keyed by `verify:{plan_id}`. Verification MUST NOT create a `ToolRun`, MUST NOT consume user queue quota, and MUST NOT block the plan completion response.

#### Scenario: Completed visual plan enqueues verification without blocking canvas refresh
- **WHEN** a plan containing `adjust_color` or `decompose_layers` settles to `completed` with `verify_round == 0`
- **THEN** the system MUST broadcast `plan_updated` with `status: "completed"` immediately and enqueue `verify_plan_job` with job id `verify:{plan_id}`.

#### Scenario: Revert-only or already-verified plan skips verification
- **WHEN** a plan contains only `revert_revision` or already has `verify_round >= 1`
- **THEN** the system MUST set `verify_status` to `skipped` and MUST NOT enqueue `verify_plan_job`.

### Requirement: Two-Level Verification Pipeline and Bounded Synchronous Refinement
`verify_plan_job` SHALL run a two-level check comparing `started_revision_id` and `completed_revision_id`:
1. **Level 1 (Deterministic Diagnostics)**: Detect newly introduced text boundary overflow, text luminance contrast below `2.5`, worsened highlight clipping (`> 15%`) or shadow clipping (`> 20%`), and `simulated: true` mock steps.
2. **Level 2 (VLM Visual Verdict)**: When enabled, compare before/after thumbnails and diagnostics to emit a structured `VerifyVerdict` (`pass`, `minor_fix`, or `needs_user_action`) with a concise summary, issue list, and up to 3 suggested follow-up actions.

Automatic refinement SHALL be bounded to `max_verify_rounds = 1` and SHALL execute at most 2 steps drawn strictly from the synchronous whitelist (`adjust_color`, `move_layer`, `scale_layer`, `update_text_layer`, `set_layer_opacity`). Asynchronous tools MUST NEVER be auto-dispatched by verification.

#### Scenario: Text overflow triggers single-round synchronous refinement
- **WHEN** Level 1 or Level 2 detects that a newly added text layer overflows the canvas boundary
- **THEN** verification MAY apply up to 2 whitelisted `SYNC_DOCUMENT` steps (such as `move_layer` or `update_text_layer`), increment `verify_round` to `1`, set `verify_status` to `refined`, and MUST NOT trigger a second verification round.

#### Scenario: Asynchronous tool in auto-fix is rejected
- **WHEN** a VLM verdict proposes an asynchronous tool (such as `inpaint` or `generate_image`) inside `auto_fix_steps`
- **THEN** the system MUST discard the auto-fix steps, downgrade the verdict to `needs_user_action`, and surface diagnostic suggestions to the user instead.

### Requirement: Optimistic Concurrency Guard and Failure Isolation
Before committing any `minor_fix` revision, `verify_plan_job` SHALL lock the `EditSession` and verify that `session.current_revision_id == plan.completed_revision_id`. If the user has already modified the canvas in the meantime, verification MUST abort the automatic write and emit a diagnostic suggestion message instead. If `verify_plan_job` encounters a model timeout or error, it SHALL mark `plan.verify_status = "skipped"` and MUST NOT alter the `completed` status of the `ExecutionPlan`.

#### Scenario: Concurrent user edit aborts automatic refinement
- **WHEN** the user edits the canvas after plan completion before `verify_plan_job` commits its refinement
- **THEN** `verify_plan_job` MUST NOT overwrite the user's revision and MUST emit a `verify` message describing the finding without mutating the document.

#### Scenario: Verification failure leaves completed plan intact
- **WHEN** the VLM call inside `verify_plan_job` times out or raises an error
- **THEN** `plan.verify_status` MUST become `skipped` and `plan.status` MUST remain `completed`.
