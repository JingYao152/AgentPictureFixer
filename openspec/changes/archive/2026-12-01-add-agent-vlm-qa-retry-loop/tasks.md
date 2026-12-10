# Implementation Tasks: Agent VLM QA Self-Check & Bounded Auto-Retry Loop (P1a)

## Phase 1: Database, Config & Schema Contracts

- [x] **1.1 Update `ExecutionPlan` model and author Alembic migration `0013_agent_qa_retry_loop.py`**
  - Add `qa_enabled`, `qa_retry_count`, and `qa_report` to `backend/app/models/plan.py`.
  - Create `backend/alembic/versions/0013_agent_qa_retry_loop.py` (`down_revision = "0012_user_marketing_templates"`) with clean `downgrade()`.
  - Verify: `cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head`

- [x] **1.2 Add QA settings and update `schemas/verify.py` & `schemas/plan.py`**
  - Add `agent_qa_enabled`, `agent_qa_max_retries`, `agent_qa_mock_trigger_keyword`, and `agent_qa_mock_fail_keyword` to `backend/app/core/config.py`.
  - Add `QADefectCategory`, `QADefect`, `QARetryProvenance` (including `tool_run_id`), and `QAReport` to `backend/app/schemas/verify.py`.
  - Update `backend/app/schemas/plan.py`: add `"retried_passed"` to `VerifyStatus` and add `qa_enabled`, `qa_retry_count`, `qa_report` to `PlanResponse`.
  - Verify: `cd backend && uv run ruff check app/core/ app/models/plan.py app/schemas/ && uv run mypy app/schemas/plan.py app/schemas/verify.py`

## Phase 2: Verification Service & Usage Accounting

- [x] **2.1 Upgrade `verify_svc.py` with 4-defect QA, bounded 1x retry, and `ToolRun` metering**
  - Implement 4-defect inspection (`subject_distortion`, `cutout_halo`, `text_anomaly`, `crop_out_of_bounds`), optimistic lock check (`session.current_revision_id == plan.completed_revision_id`), and single-attempt parameter-adjusted retry (`qa_retry_count <= 1`).
  - Record an associated `ToolRun` for every vision model call executed during a QA retry so `usage_svc.py` accurately aggregates retry usage and cost.
  - Implement deterministic `VISION_PROVIDER_MODE=mock` triggers (`[qa-retry]` -> `retried_passed`, `[qa-fail]` -> `needs_user_action`) and exception degradation to `verify_status="skipped"` without modifying `ExecutionPlan.status="completed"`.
  - Verify: `cd backend && VISION_PROVIDER_MODE=mock uv run pytest tests/test_verify_qa_loop.py tests/test_usage.py -v`

- [x] **2.2 Sync OpenAPI specification and frontend TypeScript SDK**
  - Regenerate `backend/openapi.json` and `frontend/src/api/generated/` via `just gen-api` (or `npm run gen:api`).
  - Verify: `just gen-api && cd frontend && npm run typecheck`

## Phase 3: Frontend QA Provenance UI, i18n, a11y & Tests

- [x] **3.1 Update `PlanReviewCard.tsx` and `AgentBar.tsx` with QA badge, provenance drawer, i18n & a11y**
  - Render localized QA verdict badges (`passed`, `retried_passed`, `refined`, `needs_user_action`, `skipped`) and an accessible collapsible QA Provenance drawer (`aria-expanded`, `aria-controls`, `role="status"`).
  - Add complete EN and ZH i18n keys for all QA statuses, defect categories, and provenance labels.
  - Add component unit tests in `PlanReviewCard.test.tsx` and `AgentBar.test.tsx` covering `passed`, `retried_passed`, `needs_user_action`, `skipped`, keyboard toggle, and ARIA attributes.
  - Verify: `cd frontend && npm run lint && npm run typecheck && npm run test -- src/features/agent-bar/`
