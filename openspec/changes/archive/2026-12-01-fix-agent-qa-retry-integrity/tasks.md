# Tasks: Fix Agent QA Retry Loop Integrity

## 1. Post-Retry VLM Failure & Two-Phase Concurrency Guard
- [x] 1.1 Update `backend/app/services/verify_svc.py` so post-retry `evaluate_with_vlm` exceptions/timeouts set `verify_status="skipped"` and `verify_round=1` instead of falling back to Level 1 `pass` -> `retried_passed`. Verify: `cd backend && uv run pytest tests/test_verify_qa_loop.py -k "reeval_timeout or reeval_error" -q`
- [x] 1.2 Advance `plan.verify_round = 1` inside tx1 before releasing `FOR UPDATE` locks, publish `revision_updated` immediately after tx1 commits `retried_rev` (inside `try/except`), and add a tx2 idempotency guard checking for an existing `verify` `AgentMessage`. Verify: `cd backend && uv run pytest tests/test_verify_qa_loop.py -k "concurrent or redelivered or publish" -q`

## 2. Honest Synchronous Cost & Targeted Layer Repair
- [x] 2.1 Change in-process synchronous QA retry `ToolRun` trace cost in `backend/app/services/verify_svc.py` from `0.02` to `0.0` (only charge external provider calls). Verify: `cd backend && uv run pytest tests/test_verify_qa_loop.py -k "cost or billing" -q`
- [x] 2.2 Propagate `defect.layer_id` in `_build_retry_adjustment`, scope text clamping in `_apply_qa_retry_to_document` to the targeted layer when specified, and implement `low_contrast` `font_color` fallback mutation. Verify: `cd backend && uv run pytest tests/test_verify_qa_loop.py -k "layer_id or low_contrast" -q`

## 3. Regression Tests & Backend Quality Gates
- [x] 3.1 Add unit tests in `backend/tests/test_verify_qa_loop.py` covering post-retry VLM timeout/error -> `skipped`, concurrent/redelivered `verify_plan_job` no-op, tx1 immediate `publish_revision_updated`, `cost == 0.0` for sync retries, `defect.layer_id` scoping, and `low_contrast` color fix. Verify: `cd backend && uv run pytest tests/test_verify_qa_loop.py -q`
- [x] 3.2 Run full backend static and unit verification. Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest -q`
