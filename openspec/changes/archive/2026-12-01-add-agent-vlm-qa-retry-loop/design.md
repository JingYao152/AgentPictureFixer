# Technical Design: Agent VLM QA Self-Check & Bounded Auto-Retry Loop (P1a)

## 1. Database Migration (`0013_agent_qa_retry_loop.py`)

Additive migration `backend/alembic/versions/0013_agent_qa_retry_loop.py` with `revision = "0013_agent_qa_retry_loop"` and `down_revision = "0012_user_marketing_templates"`:

- Alter `execution_plans` (`backend/app/models/plan.py`):
  - `qa_enabled: Boolean` (`NOT NULL`, `server_default=sa.true()`)
  - `qa_retry_count: Integer` (`NOT NULL`, `server_default="0"`)
  - `qa_report: JSONB` (`NULLABLE`) — stores serialized `QAReport`.
- `downgrade()` drops `qa_report`, `qa_retry_count`, and `qa_enabled` cleanly.

## 2. Configuration & Schema Contracts

- **Settings (`backend/app/core/config.py`)**:
  - `agent_qa_enabled: bool = True`
  - `agent_qa_max_retries: int = Field(default=1, ge=0, le=1)`
  - `agent_qa_mock_trigger_keyword: str = "[qa-retry]"`
  - `agent_qa_mock_fail_keyword: str = "[qa-fail]"` (evaluated only when `vision_provider_mode == "mock"`)
- **QA Schemas (`backend/app/schemas/verify.py`)**:
  - `QADefectCategory = Literal["subject_distortion", "cutout_halo", "text_anomaly", "crop_out_of_bounds"]`
  - `QADefect(category, severity: Literal["low", "medium", "high"], detail: str, layer_id: str | None = None, suggested_param_patch: dict[str, Any] = {})`
  - `QARetryProvenance(attempt: int, source_revision_id: UUID, retried_revision_id: UUID | None, tool_run_id: UUID | None, trigger_defects: list[QADefectCategory], adjusted_params: dict[str, Any], outcome: Literal["retried_passed", "retried_failed", "aborted_conflict"])`
  - `QAReport(verdict: Literal["pass", "auto_retry", "minor_fix", "needs_user_action"], defects: list[QADefect], retry_count: int, max_retries: int, provenance: list[QARetryProvenance], mode: Literal["vlm", "level1", "mock"])`
- **Plan Schema (`backend/app/schemas/plan.py`)**:
  - Update `VerifyStatus`:
    ```python
    VerifyStatus = Literal[
        "none", "pending", "passed", "retried_passed", "refined", "needs_user_action", "skipped"
    ]
    ```
  - Add fields to `PlanResponse`:
    - `qa_enabled: bool = Field(default=True, description="Whether VLM QA self-check is enabled for this plan")`
    - `qa_retry_count: int = Field(default=0, ge=0, description="Number of automatic QA retries executed")`
    - `qa_report: QAReport | None = Field(default=None, description="Structured QA evaluation and retry provenance")`
  - Regenerate OpenAPI & frontend SDK via `just gen-api` (or `backend/openapi.json` dump + `cd frontend && npm run gen:api`).

## 3. QA State Machine, Optimistic Lock & Usage Metering (`verify_svc.py`)

```text
Plan Completed (verify_round=0)
  ├─> [not AGENT_QA_ENABLED or not plan.qa_enabled] -> verify_status="skipped"
  └─> [qa_enabled=True] -> Evaluate (Level 1 + Level 2 VLM / Mock Evaluator)
        ├─> pass       -> verify_status="passed", persist qa_report
        ├─> minor_fix  -> bounded sync whitelist refine (<=2 steps) -> verify_status="refined"
        ├─> auto_retry & qa_retry_count < 1:
        │     ├─> Lock EditSession FOR UPDATE & check session.current_revision_id == plan.completed_revision_id
        │     │     └─> mismatch -> abort retry, provenance.outcome="aborted_conflict", verify_status="needs_user_action"
        │     └─> Re-run affected step ONCE with adjusted parameters:
        │           - subject_distortion -> append geometry/anatomy preservation guardrail to prompt
        │           - cutout_halo        -> edge erosion/decontamination (feather_px=1)
        │           - text_anomaly       -> clamp text bounds/font_size/contrast
        │           - crop_out_of_bounds -> center/clamp crop box inside canvas
        │         Record linked ToolRun (plan_id, session_id, user_id, provider, model, cost/usage)
        │         so usage_svc.py meters every retried vision invocation accurately.
        │         Commit retried revision, set qa_retry_count=1, re-evaluate once:
        │           ├─> pass -> verify_status="retried_passed"
        │           └─> fail -> verify_status="needs_user_action" (hard stop; never retry twice)
        └─> needs_user_action -> emit verify message + suggestions
```

- **Usage Accounting**: Initial passive verification (Level 1 + VLM check) does not create a `ToolRun` or consume user queue quota. However, when the bounded 1x automatic retry executes a vision/tool call, `verify_svc.py` MUST create and finalize an associated `ToolRun` (persisted with `tool_run_id` in `QARetryProvenance`) so `usage_svc.py` counts all retry tokens/credits and latency.
- **Deterministic Mock Mode (`VISION_PROVIDER_MODE=mock`)**:
  - `"[qa-retry]"` in `plan.user_prompt`: attempt `0` returns `verdict="auto_retry"` (`cutout_halo`); attempt `1` returns `verdict="pass"` -> `verify_status="retried_passed"`, `qa_retry_count=1`, `qa_report.mode="mock"`, with 1 linked `ToolRun`.
  - `"[qa-fail]"` in `plan.user_prompt`: attempt `0` returns `verdict="auto_retry"`, attempt `1` returns `verdict="needs_user_action"` -> stops at `qa_retry_count=1` and `verify_status="needs_user_action"`.
  - All other prompts evaluate Level 1 diagnostics deterministically with zero external network calls.
- **Exception Degradation**: VLM timeout or unhandled evaluator error falls back to Level 1 or sets `verify_status="skipped"` while keeping `ExecutionPlan.status == "completed"`.

## 4. Frontend QA Provenance UI (`PlanReviewCard.tsx`, `AgentBar.tsx`)

- Display a localized QA verdict badge (`QA Passed`, `Auto-Retried · Passed`, `QA Refined`, `Needs Review`, `QA Skipped`) mapped from `plan.verify_status` with `role="status"` / accessible text.
- Render an expandable QA Provenance disclosure (`<button aria-expanded aria-controls>`) when `plan.qa_report` contains defects or retry provenance: shows localized defect category pills, retry counter (`1/1`), adjusted parameter summary, and clickable revision reference.
- Add EN/ZH i18n keys in `frontend/src/i18n/locales/{en,zh}/` and unit tests in `PlanReviewCard.test.tsx` and `AgentBar.test.tsx`.
