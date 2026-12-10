# Change Proposal: Fix Agent QA Retry Loop Integrity and Spec Alignment

## Why
A post-archive audit of `agent-verify-loop` identified two P0 correctness/concurrency defects and two P1 logic/billing defects in `backend/app/services/verify_svc.py`, plus a direct contradiction in `openspec/specs/agent-verify-loop/spec.md` left behind when `harden-p0-p1-review-fixes` appended an `ADDED` requirement instead of modifying the earlier `cutout_halo` retry scenario.

Specifically:
1. When post-retry VLM re-evaluation times out or raises an exception, `verify_svc.py:1853-1884` falls back to `_fallback_verdict_from_level1`, which can return `verdict="pass"` and falsely mark the plan `retried_passed` despite VLM failure.
2. Splitting retry commit (tx1) and re-evaluation persistence (tx2) leaves `verify_round=0` and `verify_status="pending"` between transactions (`verify_svc.py:1676-1690, 1908-1948`), allowing concurrent or redelivered `verify_plan_job` runs to trigger duplicate VLM calls and duplicate `verify` messages, and risking dropped `revision_updated` SSE broadcasts if tx2 fails.
3. Pure synchronous in-process `LayerDocument` mutations in `_apply_qa_retry_to_document` still bill `cost: 0.02` in non-mock mode (`verify_svc.py:1661`), inflating usage metrics without any external vision API call.
4. `_build_retry_adjustment` drops `defect.layer_id` and `_apply_qa_retry_to_document` ignores `font_color` on `low_contrast` defects (`verify_svc.py:1055-1202`), clamping all text layers globally instead of fixing the targeted layer.

## What Changes
- **VLM Failure Semantics**: Treat post-retry VLM timeout/errors as `verify_status="skipped"` (with `verify_round=1`) rather than falling back to Level 1 `pass` -> `retried_passed`.
- **Two-Phase Concurrency & SSE Durability**: Claim the verification round atomically inside tx1 (or guard with an explicit in-progress claim / `verify_round=1` transition checked in tx2) so redelivered jobs cannot duplicate retries or messages, and publish `revision_updated` immediately after tx1 commits `retried_rev`.
- **Honest Synchronous Cost Accounting**: Record `cost: 0.0` for in-process synchronous JSON mutations; charge non-zero provider costs only when a remote vision provider call occurs.
- **Targeted Layer Defect Repair**: Propagate `defect.layer_id` through `_build_retry_adjustment` into `_apply_qa_retry_to_document`, scope text coordinate clamping to the targeted layer when present, and apply a high-contrast `font_color` fallback for `low_contrast` defects.
- **Main Spec Reconciliation**: Modify `Bounded Single-Attempt Parameter-Adjusted Automatic Retry` in `openspec/specs/agent-verify-loop/spec.md` to eliminate the contradiction with `Lock-Free QA Re-Evaluation and Honest Retry Billing`.

## Impact
- Affected capability: `agent-verify-loop`.
- Affected code: `backend/app/services/verify_svc.py`, `backend/tests/test_verify_qa_loop.py`.
- Data/API contract impact: None (`ExecutionPlan`, `ToolRun`, `QAReport`, and `PlanResponse` schemas remain unchanged).
