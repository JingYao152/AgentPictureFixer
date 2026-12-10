# Proposal: User Marketing Templates CRUD & Batch Pipeline Integration (`extend-marketing-templates-and-batch`)

## Why

The initial marketing templates feature (`add-marketing-templates`) shipped a read-only built-in catalog that could only instantiate one editing session at a time, while `BatchStudioPage` (`/batch`) forced users to manually assemble pipeline steps from scratch. Allowing users to create, edit, and delete their own reusable marketing templates and apply any built-in or custom template directly as a batch processing pipeline closes the loop between brand presets and multi-image production.

## What Changes

- **Persistent User Marketing Templates**:
  - Add `user_marketing_templates` table (Alembic migration `0012_user_marketing_templates.py`) and `UserMarketingTemplate` SQLAlchemy model.
  - Extend `MarketingTemplate` schema with `is_custom` and `batch_steps: list[BatchStepSpec]` (built-in templates also expose curated default batch steps).
  - Add authenticated CRUD endpoints under `/api/marketing-templates`: `POST /api/marketing-templates`, `PATCH /api/marketing-templates/{template_id}`, and `DELETE /api/marketing-templates/{template_id}` (owner-scoped; built-in templates remain immutable).
  - Extend `GET /api/marketing-templates` and `POST /api/marketing-templates/{template_id}/apply` to include and instantiate user-authored custom templates alongside built-in templates.
- **Batch Studio & Template Integration**:
  - Add a template preset selector in `BatchStudioPage.tsx` (and `?templateId=` query-param prefill) so users can apply any built-in or custom marketing template's `batch_steps` and title to a batch job with one click.
  - Add a "Run in Batch" action in `MarketingTemplateModal.tsx` and custom template create/edit/delete controls in `MarketingTemplatesSection.tsx` (`CustomTemplateModal.tsx`).
- **Contract Sync & Tests**:
  - Run `just gen-api` to regenerate the frontend OpenAPI TypeScript SDK.
  - Add backend tests (`test_marketing_templates.py`) and frontend Vitest tests (`MarketingTemplatesSection.test.tsx`, `BatchStudioPage.test.tsx`).

## Capabilities

### New Capabilities

<!-- None: extends existing `marketing-templates` and `batch-processing-pipeline` capabilities. -->

### Modified Capabilities

- `marketing-templates`: Add user-authored custom template CRUD (`POST`/`PATCH`/`DELETE`), include custom templates and `batch_steps` in catalog & apply flows, and provide Workspace create/edit/delete UI.
- `batch-processing-pipeline`: Allow selecting or pre-filling a marketing template in `/batch` to populate the batch job title and ordered pipeline steps.

## Impact

- **Backend**: `app/models/marketing_template.py`, `alembic/versions/0012_user_marketing_templates.py`, `app/schemas/marketing_template.py`, `app/api/marketing_templates.py`, `app/core/errors.py`, and unit tests.
- **Frontend**: `frontend/src/api/generated/`, `MarketingTemplatesSection.tsx`, `MarketingTemplateModal.tsx`, `CustomTemplateModal.tsx`, `BatchStudioPage.tsx`, `en.json` / `zh-CN.json`, and Vitest specs.
