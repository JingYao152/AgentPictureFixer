## ADDED Requirements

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

## MODIFIED Requirements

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
