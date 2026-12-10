# Tasks: User Marketing Templates CRUD & Batch Pipeline Integration

## 1. Backend Model, Migration, Schemas & API

- [x] 1.1 Add `UserMarketingTemplate` ORM model (`backend/app/models/marketing_template.py`), export in `models/__init__.py`, and create Alembic migration `0012_user_marketing_templates.py`.
- [x] 1.2 Extend `backend/app/schemas/marketing_template.py` with `is_custom`, `batch_steps`, `CreateMarketingTemplateRequest`, and `UpdateMarketingTemplateRequest`; add `TEMPLATE_IMMUTABLE` error code in `backend/app/core/errors.py`.
- [x] 1.3 Implement `POST`, `PATCH`, `DELETE` endpoints and custom template lookup in `GET` and `apply` inside `backend/app/api/marketing_templates.py`.
- [x] 1.4 Add backend unit tests in `backend/tests/test_marketing_templates.py` and verify `ruff`, `pyright`, and `pytest`.

## 2. OpenAPI Sync & Frontend UI

- [x] 2.1 Run `just gen-api` to regenerate `frontend/src/api/generated/`.
- [x] 2.2 Create `frontend/src/features/marketing-templates/CustomTemplateModal.tsx`, wire create/edit/delete in `MarketingTemplatesSection.tsx`, and add "Run in Batch" action in `MarketingTemplateModal.tsx`.
- [x] 2.3 Add template selector and `?templateId=` prefill to `frontend/src/pages/batch/BatchStudioPage.tsx`, plus `en.json` / `zh-CN.json` i18n keys.
- [x] 2.4 Update Vitest specs (`MarketingTemplatesSection.test.tsx`, `BatchStudioPage.test.tsx`) and verify `just check` + `just test-backend` + `just test-frontend`.

## 3. OpenSpec Validation

- [x] 3.1 Run `openspec validate extend-marketing-templates-and-batch`.
