# Change Proposal: Agent VLM QA Self-Check & Bounded Auto-Retry Loop (`add-agent-vlm-qa-retry-loop`)

## Why

Post-execution verification in `verify_svc.py` currently only executes synchronous whitelist refinements (`SYNC_REFINE_WHITELIST`) and downgrades generative visual defects (`subject_distortion`, `cutout_halo`, `text_anomaly`, `crop_out_of_bounds`) directly to `needs_user_action`. Users must manually re-prompt and re-run failed edits, while automated test suites under `VISION_PROVIDER_MODE=mock` lack deterministic QA retry coverage. Furthermore, the baseline `agent-verify-loop` spec forbids creating `ToolRun` records or auto-dispatching asynchronous vision steps during verification, which must be revised cleanly so bounded retries remain cost-accountable in `usage_svc.py`.

## What Changes

1. **Database & Schema Contract (`0013_agent_qa_retry_loop.py`, `backend/app/schemas/plan.py`)**
   - Add additive Alembic migration `0013_agent_qa_retry_loop.py` (`down_revision = "0012_user_marketing_templates"`) adding `qa_enabled`, `qa_retry_count`, and `qa_report` (JSONB) to `execution_plans`.
   - Extend `backend/app/schemas/plan.py`: add `"retried_passed"` to `VerifyStatus` and expose `qa_enabled`, `qa_retry_count`, and `qa_report` on `PlanResponse`, then regenerate `backend/openapi.json` and the frontend TypeScript SDK (`just gen-api` / `npm run gen:api`).
2. **4-Category VLM QA & Bounded 1x Auto-Retry (`verify_svc.py`, `schemas/verify.py`)**
   - Upgrade `verify_svc.py` with configurable QA (`AGENT_QA_ENABLED`, `AGENT_QA_MAX_RETRIES=1`) detecting `subject_distortion`, `cutout_halo`, `text_anomaly`, and `crop_out_of_bounds`.
   - Revise `agent-verify-loop` rules to allow at most **1** parameter-adjusted automatic retry when `qa_enabled=true` and optimistic revision locking holds (`session.current_revision_id == plan.completed_revision_id`). Every vision model invocation executed by that retry MUST be recorded as an associated `ToolRun` so `usage_svc.py` accurately tracks usage and cost without billing blind spots.
   - Provide deterministic zero-cost QA simulation under `VISION_PROVIDER_MODE=mock` via `[qa-retry]` and `[qa-fail]` prompt triggers, and degrade exceptions/timeouts cleanly to `verify_status="skipped"` without altering `ExecutionPlan.status="completed"`.
3. **Frontend QA Status & Provenance UI (`PlanReviewCard.tsx`, `AgentBar.tsx`)**
   - Render localized EN/ZH QA verdict badges (`passed`, `retried_passed`, `refined`, `needs_user_action`, `skipped`) and an accessible collapsible QA Provenance drawer (defect tags, retry counter, parameter diff, revision link) with full component unit tests.

## Capabilities

### Modified Capabilities
- `agent-verify-loop`: Explicitly revise the baseline trigger and refinement requirements to allow a bounded 1x QA retry with mandatory `ToolRun` usage metering, add 4-category defect detection, deterministic `VISION_PROVIDER_MODE=mock` triggers, `PlanResponse`/`VerifyStatus` contract updates, and frontend QA provenance UI.

## Impact

- **Database**: Additive migration `0013_agent_qa_retry_loop.py` (`down_revision = "0012_user_marketing_templates"`) modifying only `execution_plans` with server defaults and clean downgrade.
- **Backend**: `backend/app/core/config.py`, `backend/app/models/plan.py`, `backend/app/schemas/verify.py`, `backend/app/schemas/plan.py`, `backend/app/services/verify_svc.py`, and `backend/tests/test_verify_qa_loop.py`.
- **Frontend & SDK**: Regenerated `frontend/src/api/generated/`, updated `PlanReviewCard.tsx`, `AgentBar.tsx`, EN/ZH i18n dictionaries, and unit tests.
- **Compatibility**: Backward-compatible defaults (`qa_enabled=true`, `qa_retry_count=0`, `qa_report=null`); P0 editor hooks remain untouched.
