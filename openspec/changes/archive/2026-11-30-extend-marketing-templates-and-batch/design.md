# Design: User Marketing Templates CRUD & Batch Pipeline Integration

## 1. Database & Model (`user_marketing_templates`)

- Migration `0012_user_marketing_templates.py` (revises `0011_batch_jobs`):
  - `id: UUID PK`
  - `user_id: UUID FK(users.id, ondelete="CASCADE")`, indexed
  - `name: String(120)`
  - `description: String(400)`
  - `category: String(40)` (`ecommerce_hero | lifestyle_scene | model_showcase | promo_poster`)
  - `aspect_ratio: String(16)` (`1:1 | 4:5 | 9:16`)
  - `prompt_template: Text`
  - `default_subject: String(200)`
  - `batch_steps: JSONB` (validated `list[BatchStepSpec]`, 1..5 steps)
  - `default_text_layers: JSONB` (validated `list[TemplateTextLayerSpec]`)
  - `accent_gradient: String(200)`
  - `created_at`, `updated_at: DateTime(timezone=True)`

## 2. API & Validation Contracts

- `MarketingTemplate` gains:
  - `is_custom: bool = False`
  - `batch_steps: list[BatchStepSpec] = Field(default_factory=list)`
- Built-in templates define sensible default `batch_steps` (for example `remove_background` + `replace_background` + `resize_aspect` matching the template's `aspect_ratio`).
- `POST /api/marketing-templates` (`201`):
  - Accepts `name`, `description`, `category`, `aspect_ratio`, `prompt_template`, `default_subject`, optional `batch_steps` (auto-derived from `aspect_ratio` + `prompt_template` if omitted), optional `default_text_layers`, and optional `accent_gradient`.
- `PATCH /api/marketing-templates/{template_id}` (`200`) and `DELETE /api/marketing-templates/{template_id}` (`204`):
  - Built-in template IDs return `403` (`template.immutable`) or non-UUID/missing IDs return `404` (`template.not_found`).
  - Non-owner user UUIDs return `404` (`template.not_found`) to avoid leaking existence.
- `GET /api/marketing-templates`:
  - Returns user's custom templates (ordered by `updated_at DESC`) followed by built-in templates, filtered by optional `category` and `aspect_ratio`.
- `POST /api/marketing-templates/{template_id}/apply`:
  - Resolves built-in template first, then queries `UserMarketingTemplate` owned by `current_user.id`.

## 3. Frontend & Batch Studio Integration

- `CustomTemplateModal.tsx`: Modal for creating/editing a custom marketing template (name, category, aspect ratio, prompt template, default subject, optional headline text overlay, and batch backdrop prompt).
- `MarketingTemplatesSection.tsx`: Adds "New Template" button; custom cards show Edit/Delete icon buttons (`e.stopPropagation()`).
- `MarketingTemplateModal.tsx`: Adds secondary "Run in Batch" link/button navigating to `/batch?templateId=${template.id}`.
- `BatchStudioPage.tsx`: Fetches `listMarketingTemplatesApiMarketingTemplatesGet`, renders a template quick-apply selector (`data-testid="batch-template-select"`), and auto-applies `?templateId=` on mount to populate `jobTitle` and `steps`.
