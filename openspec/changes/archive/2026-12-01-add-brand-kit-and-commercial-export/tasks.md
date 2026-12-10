# Implementation Tasks: Brand Kit, Commercial Export Presets & Hero Text Replacement (P1c)

## Phase 1: Database Migration, Brand Kit CRUD & Pipeline Binding

- [x] **1.1 Add `BrandKit` model, update `BatchJob`/`UserMarketingTemplate`, and author `0015_brand_kit_and_batch_logo.py`**
  - Create `backend/app/models/brand_kit.py` (`user_id` FK `users.id ON DELETE CASCADE`), export in `backend/app/models/__init__.py`.
  - Add `brand_kit_id` (`ON DELETE SET NULL`) to `user_marketing_templates` and both `brand_kit_id` (`ON DELETE SET NULL`) and `apply_brand_logo: Boolean (NOT NULL, server_default=false)` to `batch_jobs` (`backend/app/models/batch_job.py`).
  - Create `backend/alembic/versions/0015_brand_kit_and_batch_logo.py` (`down_revision = "0014_version_tree_branching"`) with clean `downgrade()`.
  - Add error codes and export upscale limit/timeout settings in `backend/app/core/errors.py` and `backend/app/core/config.py`.
  - Verify: `cd backend && uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head`

- [x] **1.2 Implement `/api/brand-kits` CRUD with asset ownership checks and runtime stale-asset filtering**
  - Create `backend/app/schemas/brand_kit.py` and `backend/app/api/brand_kits.py`, register in `backend/app/api/__init__.py` and `backend/app/main.py`.
  - Validate `logo_asset_id` and `reference_asset_ids` ownership on `POST`/`PATCH`; filter deleted/stale `reference_asset_ids` automatically at runtime in `marketing_templates.py` and `batch_svc.py`.
  - Wire `brand_kit_id` and `apply_brand_logo` into `backend/app/schemas/marketing_template.py`, `backend/app/schemas/batch.py`, `marketing_templates.py`, and `batch_svc.py`.
  - Verify: `cd backend && VISION_PROVIDER_MODE=mock uv run pytest tests/test_brand_kits.py tests/test_batch_jobs.py -v`

## Phase 2: Export Presets Router, Upscale Guards & Tool #29 `replace_text_region`

- [x] **2.1 Implement `export_presets_router` (`GET /api/export/presets`) and guarded `ai_upscale` export**
  - Create `backend/app/schemas/export.py` with commercial presets (`amazon_main`, `taobao_main`, `xiaohongshu_3_4`, `xiaohongshu_1_1`, `shopify_hero`).
  - Add standalone `export_presets_router = APIRouter(prefix="/export", ...)` in `backend/app/api/export.py` and register it in `backend/app/api/__init__.py` and `backend/app/main.py` so `GET /api/export/presets` resolves without colliding with `/sessions`.
  - Add timeout (`asyncio.wait_for`) and input/output pixel-limit guards around synchronous `ai_upscale` (`2x`/`4x`) in `POST /api/sessions/{session_id}/export`.
  - Verify: `cd backend && VISION_PROVIDER_MODE=mock uv run pytest tests/test_export_presets_and_text_replace.py -k export -v`

- [x] **2.2 Register tool #29 `replace_text_region` using existing `ocr_svc` helpers and update registry count test**
  - Register `replace_text_region` in `backend/app/tools/defs.py` and update `backend/tests/test_tool_registry.py` tool count assertion from `28` to `29`.
  - Implement `_execute_replace_text_region` in `backend/app/worker/worker.py` via `provider.run_task(VisionTask.OCR, ...)` + `ocr_svc.extract_text_boxes` / `normalize_text_boxes` / `sample_text_colors` / `text_mask_png` -> `VisionTask.INPAINT` -> editable text `LayerNode`, with unambiguous Mock mode hit/miss (`text.region_not_found`) semantics.
  - Regenerate OpenAPI & TypeScript SDK (`just gen-api` / `npm run gen:api`).
  - Verify: `cd backend && VISION_PROVIDER_MODE=mock uv run pytest tests/test_tool_registry.py tests/test_export_presets_and_text_replace.py -v && just gen-api`

## Phase 3: P0-Aligned Frontend UI, Native `<dialog>`, i18n, a11y & Tests

- [x] **3.1 Upgrade `ExportModal.tsx` and P0 `useEditorDocumentActions.ts` (`handleExportSingle`)**
  - Update `handleExportSingle` in `frontend/src/pages/editor/hooks/useEditorDocumentActions.ts` to accept `ExportSingleOptions` (preset, dimensions, fit mode, background color, `aiUpscale`).
  - Upgrade `frontend/src/features/export/ExportModal.tsx` with platform preset selector, format tabs, `ScrubberSlider` quality, `Off`/`2×`/`4×` AI upscale toggle, EN/ZH i18n, a11y, and unit tests.
  - Verify: `cd frontend && npm run test -- src/features/export/ src/pages/editor/hooks/__tests__/useEditorDocumentActions.test.ts`

- [x] **3.2 Build native `<dialog>` `BrandKitManagerModal.tsx` & wire Template/Batch selectors**
  - Create `frontend/src/features/brand-kit/BrandKitManagerModal.tsx` using native HTML `<dialog>` (`showModal()` / `close()`) with `Escape` key dismissal, focus management, EN/ZH i18n, and ARIA labels.
  - Integrate Brand Kit selector into `CustomTemplateModal.tsx` and Brand Kit + `apply_brand_logo` toggle into `BatchPipelineConfigSection.tsx`.
  - Add unit tests for `BrandKitManagerModal`, `CustomTemplateModal`, and `BatchPipelineConfigSection`.
  - Verify: `cd frontend && npm run lint && npm run typecheck && npm run test -- src/features/brand-kit/ src/features/marketing-templates/ src/features/batch/`
