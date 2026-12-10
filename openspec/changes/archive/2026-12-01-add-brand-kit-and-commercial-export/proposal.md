# Change Proposal: Brand Kit, Commercial Export Presets & Hero Text Replacement (`add-brand-kit-and-commercial-export`)

## Why

Teams producing e-commerce visuals across custom marketing templates and batch jobs currently lack a persistent `BrandKit` layer (logo, palette, primary font, style prompt, reference assets), leading to inconsistent branding. Meanwhile, `POST /api/sessions/{session_id}/export` and `ExportModal` only expose raw format/scale/quality controls without platform-specific commercial presets or guarded AI 2x/4x super-resolution, and `ToolRegistry` (currently 28 tools) has no dedicated atomic hero text-region replacement tool (`replace_text_region`).

## What Changes

1. **Persistent Brand Kit & Template/Batch Consistency (`brand-kit`, `marketing-templates`, `batch-processing-pipeline`)**
   - Add Alembic migration `0015_brand_kit_and_batch_logo.py` (`down_revision = "0014_version_tree_branching"`) creating user-scoped `brand_kits`, adding `brand_kit_id` (`ON DELETE SET NULL`) to `user_marketing_templates`, and adding both `brand_kit_id` (`ON DELETE SET NULL`) and `apply_brand_logo: Boolean (NOT NULL, server_default=false)` to `batch_jobs`.
   - Expose owner-scoped `/api/brand-kits` CRUD endpoints validating asset ownership (`logo_asset_id`, `reference_asset_ids`) on `POST`/`PATCH`, while automatically filtering stale/deleted `reference_asset_ids` at runtime.
   - Bind optional `brand_kit_id` to custom marketing templates and `BatchJob` (plus `apply_brand_logo`), and build an accessible native `<dialog>` `BrandKitManagerModal.tsx` with `Escape` dismissal.
2. **Commercial Export Presets & Guarded AI Super-Resolution (`cloud-models-sam-and-export`)**
   - Add a dedicated `export_presets_router = APIRouter(prefix="/export", ...)` in `backend/app/api/export.py` registered in `backend/app/api/__init__.py` and `backend/app/main.py` so `GET /api/export/presets` mounts cleanly without conflicting with `/sessions`.
   - Extend `POST /api/sessions/{session_id}/export` with platform presets (`amazon_main`, `taobao_main`, `xiaohongshu_3_4`, `xiaohongshu_1_1`, `shopify_hero`) and optional `ai_upscale` (`none` | `2x` | `4x`) protected by explicit timeout and input/output pixel-limit guards to prevent pyvips OOM.
   - Upgrade `ExportModal.tsx` and P0 `useEditorDocumentActions.ts`'s `handleExportSingle` signature to pass preset and upscale parameters cleanly.
3. **Tool #29 `replace_text_region` (`cloud-models-sam-and-export`)**
   - Register tool #29 `replace_text_region` (`ASYNC_WORKER`, category `"text"`) using `provider.run_task(VisionTask.OCR, ...)` and existing `ocr_svc.extract_text_boxes` / `normalize_text_boxes` / `sample_text_colors` / `text_mask_png`, with unambiguous Mock mode hit/miss behavior (`text.region_not_found` on miss) and `backend/tests/test_tool_registry.py` updated from `28 -> 29`.

## Capabilities

### New Capabilities
- `brand-kit`: Owner-scoped Brand Kit CRUD API, runtime stale-asset filtering, and native `<dialog>` `BrandKitManagerModal`.

### Modified Capabilities
- `marketing-templates`: Optional `brand_kit_id` binding and brand style/font/palette/logo injection on template apply.
- `batch-processing-pipeline`: Optional `brand_kit_id` and `apply_brand_logo` persistence and execution in `BatchJob` / `batch_svc.py`.
- `cloud-models-sam-and-export`: Dedicated `GET /api/export/presets`, guarded `ai_upscale` export, P0 `handleExportSingle` / `ExportModal` upgrade, and tool #29 `replace_text_region`.

## Impact

- **Database**: Additive migration `0015_brand_kit_and_batch_logo.py` (`down_revision = "0014_version_tree_branching"`).
- **Backend**: `brand_kit.py`, `brand_kits.py`, `export.py` (`export_presets_router`), `batch_job.py`, `batch_svc.py`, `marketing_templates.py`, `tools/defs.py`, `worker/worker.py`, `core/config.py`, `core/errors.py`.
- **Frontend & SDK**: Regenerated SDK, `BrandKitManagerModal.tsx`, `ExportModal.tsx`, P0 `useEditorDocumentActions.ts`, `CustomTemplateModal.tsx`, `BatchPipelineConfigSection.tsx`, EN/ZH i18n, a11y, and unit tests.
