# Technical Design: Fix Agent QA Retry Loop Integrity

## 1. Two-Phase Transaction Idempotency & SSE Broadcast
Current flow in `backend/app/services/verify_svc.py` commits `retried_rev` and `qa_retry_count = 1` in tx1 (`:1676-1690`) while leaving `verify_round = 0` and `verify_status = "pending"`, then runs VLM re-evaluation outside the lock and persists `verify_status` + `verify_round = 1` in tx2 (`:1908-1948`).

### Fix
1. Inside tx1, when `pending_reeval` is established, atomically set `plan.verify_round = 1` and `plan.verify_status = "running"` (or an internal in-progress sentinel already compatible with `VerifyStatus` — if `VerifyStatus` only allows `"pending" | "passed" | "retried_passed" | "needs_user_action" | "skipped"`, keep `plan.verify_status = "pending"` and advance `plan.verify_round = 1` in tx1).
   - Because the job entry guard checks `plan.verify_round >= MAX_VERIFY_ROUNDS` (`:1368, :1513`), advancing `verify_round = 1` inside tx1 immediately blocks any concurrent or redelivered `verify_plan_job` from starting a second VLM evaluation or emitting a second `verify` message.
2. Immediately after `await db.commit()` in tx1 (`:1690`), call `publish_revision_updated` for `retried_rev` inside a `try/except` degradation block so the frontend learns about the committed retry revision even if tx2 or post-retry VLM subsequently fails.
3. In tx2 (`:1908-1915`), re-lock `plan` with `_lock_plan(db, plan_id)` and verify that no `verify` `AgentMessage` for `plan.id` has already been persisted (idempotency guard) before writing `plan.verify_status`, `plan.qa_report`, and the `verify` `AgentMessage`.

## 2. Post-Retry VLM Failure Handling
At `verify_svc.py:1841-1884`, when `evaluate_with_vlm` raises `TimeoutError` or any `Exception`:
- Do **not** fall back to `_fallback_verdict_from_level1` (which turns an unverified retry into `retried_passed`).
- Instead, record `outcome = "retried_failed"` (or leave provenance noting re-evaluation was skipped) and persist `plan.verify_status = "skipped"`, `plan.verify_round = 1`, while keeping `plan.status = "completed"`.
- Emit the `verify` message (or skip message emission consistently with initial VLM failure in `_mark_verify_skipped`, ensuring `plan.qa_report` still records `retry_count = 1` and the committed `retried_revision_id` for auditability).

## 3. Synchronous Retry Cost Accounting (`cost = 0.0`)
At `verify_svc.py:1661`:
- `_apply_qa_retry_to_document` performs pure in-process JSON mutations on `LayerDocument` (`SYNC_REFINE_WHITELIST` tools or text bounds/color clamp) with zero cloud vision calls.
- Change `retry_cost` to `0.0` for all synchronous in-process retries so `usage_svc.py` accurately reflects zero external spend.

## 4. Targeted Layer Propagation & `low_contrast` Repair
At `verify_svc.py:1055-1202`:
- In `_build_retry_adjustment`, copy `defect.layer_id` into `merged_params["target_layer_id"]` (or `"layer_id"`) whenever present on the triggering `QADefect`.
- In `_apply_qa_retry_to_document`:
  - When clamping text layers (`crop_out_of_bounds` / `text_anomaly`), restrict clamping to the targeted `layer_id` if provided (falling back to all text layers only when `layer_id` is absent).
  - When a `low_contrast` (or `text_anomaly` with contrast hint) defect targets a text layer, compute a contrasting `font_color` fallback (e.g., `"#FFFFFF"` on dark fills/backgrounds or `"#111111"` when current color is already light) and mutate `layer.font_color`, setting `doc_changed = True`.

## 5. Spec Reconciliation
Update `openspec/specs/agent-verify-loop/spec.md` using `## MODIFIED Requirements` on `Bounded Single-Attempt Parameter-Adjusted Automatic Retry` so it explicitly distinguishes:
- Synchronous-fixable document defects (bounded 1-attempt parameter-adjusted mutation, `cost=0.0`, lock-free re-observation + VLM re-eval).
- Non-synchronous async visual defects (`cutout_halo`, `subject_distortion`) in non-mock mode (direct downgrade to `needs_user_action` without empty revision or billing; mock mode `[qa-retry]` continues deterministic retry coverage).
