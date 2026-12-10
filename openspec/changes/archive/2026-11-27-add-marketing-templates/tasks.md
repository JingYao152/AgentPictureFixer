# Tasks: Marketing Scene Templates (`add-marketing-templates`)

## 1. Backend Schema, Catalog, and API
- [x] 1.1 Add `ErrorCode.TEMPLATE_NOT_FOUND` in `backend/app/core/errors.py`.
- [x] 1.2 Create `backend/app/schemas/marketing_template.py` with `MarketingTemplate`, `TemplateTextLayerSpec`, `MarketingTemplateCatalogResponse`, `ApplyMarketingTemplateRequest`, `ApplyMarketingTemplateResponse`, and 8 built-in templates covering `ecommerce_hero`, `lifestyle_scene`, `model_showcase`, and `promo_poster` across `1:1`, `4:5`, and `9:16`.
- [x] 1.3 Create `backend/app/api/marketing_templates.py` implementing `GET /api/marketing-templates` (with optional `category` and `aspect_ratio` filters) and `POST /api/marketing-templates/{template_id}/apply`, and register the router in `backend/app/api/__init__.py` and `backend/app/main.py`.
- [x] 1.4 Add backend unit tests in `backend/tests/test_marketing_templates.py` covering catalog listing, filtering, text-to-image launch, source-asset launch, text overlay toggling, and 404 error handling.

## 2. OpenAPI SDK & Frontend Workspace UI
- [x] 2.1 Regenerate `backend/openapi.json` and frontend TypeScript SDK via `just gen-api`.
- [x] 2.2 Add `en-US` and `zh-CN` i18n keys for marketing templates and `template.not_found` error mapping.
- [x] 2.3 Implement `frontend/src/features/marketing-templates/MarketingTemplatesSection.tsx` and `MarketingTemplateModal.tsx` and integrate into `WorkspacePage.tsx`.
- [x] 2.4 Add frontend unit tests in `frontend/src/features/marketing-templates/__tests__/MarketingTemplatesSection.test.tsx`.

## 3. Verification
- [x] 3.1 Run `just check` and unit tests (`pytest` + `pnpm test`) to confirm zero lint, type, or test regressions.
