# Technical Design: Brand Kit, Commercial Export Presets & Hero Text Replacement (P1c)

## 1. Database Migration (`0015_brand_kit_and_batch_logo.py`)

Additive migration `backend/alembic/versions/0015_brand_kit_and_batch_logo.py` with `revision = "0015_brand_kit_and_batch_logo"` and `down_revision = "0014_version_tree_branching"`:

1. **Create `brand_kits` table** (`backend/app/models/brand_kit.py`):
   - `id: UUID` (PK), `user_id: UUID` (FK `users.id ON DELETE CASCADE`, indexed), `name: String(120)` (`NOT NULL`), `description: String(400)` (`NOT NULL`, `server_default=""`), `logo_asset_id: UUID | None` (FK `assets.id ON DELETE SET NULL`), `palette: JSONB` (`NOT NULL`, `server_default="[]"`, 1–8 `#RRGGBB`), `primary_font: String(100)` (`NOT NULL`, `server_default="Inter"`), `style_prompt: Text` (`NOT NULL`, `server_default=""`), `reference_asset_ids: JSONB` (`NOT NULL`, `server_default="[]"`, max 4 UUIDs), `created_at`, `updated_at`.
2. **Alter `user_marketing_templates`**: add `brand_kit_id: UUID | None` (FK `brand_kits.id ON DELETE SET NULL`, nullable, indexed).
3. **Alter `batch_jobs`** (`backend/app/models/batch_job.py`):
   - Add `brand_kit_id: UUID | None` (FK `brand_kits.id ON DELETE SET NULL`, nullable, indexed).
   - Add `apply_brand_logo: Boolean` (`NOT NULL`, `server_default=sa.false()`).
4. **Error codes (`backend/app/core/errors.py`)**: `BRAND_KIT_NOT_FOUND = "brand_kit.not_found"`, `EXPORT_PRESET_NOT_FOUND = "export.preset_not_found"`, `EXPORT_PIXEL_LIMIT_EXCEEDED = "export.pixel_limit_exceeded"`, `EXPORT_UPSCALE_TIMEOUT = "export.upscale_timeout"`, `TEXT_REGION_NOT_FOUND = "text.region_not_found"`.

## 2. Brand Kit API, Ownership Validation & Runtime Resilience

- **Router (`backend/app/api/brand_kits.py`)**: `GET/POST /api/brand-kits`, `GET/PATCH/DELETE /api/brand-kits/{brand_kit_id}` registered in `backend/app/api/__init__.py` and `backend/app/main.py`.
- **Write-Time Ownership Guard**: `POST` and `PATCH` verify that `logo_asset_id` (if set) and every UUID in `reference_asset_ids` exist in `assets` and satisfy `asset.user_id == current_user.id`; otherwise return `404` (`asset.not_found`).
- **Runtime Stale-Asset Filtering**: When resolving a `BrandKit` during template apply (`marketing_templates.py`) or batch execution (`batch_svc.py`), query owned existing assets and automatically filter out any deleted/invalidated `reference_asset_ids` (and gracefully skip missing logo storage files with a warning log) rather than crashing the workflow.
- **Template & Batch Injection**:
  - `POST /api/marketing-templates/{template_id}/apply`: appends `brand_kit.style_prompt` to `resolved_prompt`, sets default text layer `font_family = brand_kit.primary_font` and `font_color = brand_kit.palette[0]`, and optionally mounts `brand_kit.logo_asset_id`.
  - `BatchJob` & `batch_svc.run_batch_job`: persists `brand_kit_id` and `apply_brand_logo`; appends `brand_kit.style_prompt` to `replace_background` steps and composites `brand_kit.logo_asset_id` (12% width, bottom-right, 4% margin) when `job.apply_brand_logo` is `True`.

## 3. Commercial Export Presets & Guarded Synchronous `ai_upscale`

- **Dedicated Router (`backend/app/api/export.py`)**:
  - Keep existing `router = APIRouter(prefix="/sessions", tags=["Export"], responses=ERROR_RESPONSES)` for `/api/sessions/{session_id}/export`.
  - Add a separate `export_presets_router = APIRouter(prefix="/export", tags=["Export"], responses=ERROR_RESPONSES)` with `@export_presets_router.get("/presets")` and register it in `backend/app/api/__init__.py` and `backend/app/main.py` under `/api` so the real route is `GET /api/export/presets`.
- **Built-In Presets (`backend/app/schemas/export.py`)**:
  - `amazon_main` (`2000×2000`, `jpeg`, q=92, `contain`, `#FFFFFF`), `taobao_main` (`800×800`, `jpeg`, q=90, `cover`, `#FFFFFF`), `xiaohongshu_3_4` (`1242×1660`, `webp`, q=90, `cover`, `null`), `xiaohongshu_1_1` (`1080×1080`, `webp`, q=90, `cover`, `null`), `shopify_hero` (`2048×2048`, `png`, q=95, `contain`, `null`).
- **Synchronous `ai_upscale` (`2x`/`4x`) Timeout & OOM Guards**:
  - Configurable limits in `backend/app/core/config.py`: `export_ai_upscale_timeout_seconds: float = 30.0`, `export_max_upscale_input_pixels: int = 16_777_216` (4096×4096), `export_max_output_pixels: int = 67_108_864` (8192×8192).
  - Before invoking `VisionTask.UPSCALE` or pyvips resize, check `input_w * input_h <= export_max_upscale_input_pixels` and projected `output_w * output_h <= export_max_output_pixels`; reject violations with `422` (`export.pixel_limit_exceeded`).
  - Wrap `provider.run_task(VisionTask.UPSCALE, ...)` in `asyncio.wait_for(..., timeout=settings.export_ai_upscale_timeout_seconds)`; on `TimeoutError`, return `504` (`export.upscale_timeout`).

## 4. Tool #29 `replace_text_region` Pipeline & Unambiguous Mock Semantics

- **Registry (`backend/app/tools/defs.py`)**: Register tool #29 `replace_text_region` (`category="text"`, `execution_mode="ASYNC_WORKER"`). `ReplaceTextRegionParams` accepts `layer_id`, `target_text`, `replacement_text` (1–500 chars), `mask_asset_id`, `bbox`, `font_family`, `font_color`, `font_size`, `preserve_style=True`, requiring at least one of `target_text`, `mask_asset_id`, or `bbox`. Update `backend/tests/test_tool_registry.py` assertion from `28` to `29`.
- **Worker Implementation (`backend/app/worker/worker.py`)**:
  1. **Localization**: Use explicit `bbox` or `mask_asset_id` if provided. Otherwise run `provider.run_task(VisionTask.OCR, ...)` and parse boxes via existing `ocr_svc.extract_text_boxes` + `ocr_svc.normalize_text_boxes`, then find the first box whose text matches `target_text` (case-insensitive substring). If no box matches, fail with `ErrorCode.TEXT_REGION_NOT_FOUND` (`"text.region_not_found"`) without committing a revision.
  2. **Mock Mode Semantics (`VISION_PROVIDER_MODE=mock`)**: `MockVisionProvider` returns deterministic OCR boxes (e.g., `"SALE"`, `"50% OFF"`, `"PROMO"`) for `VisionTask.OCR`. When `target_text` matches a mock box (or `bbox`/`mask_asset_id` is supplied), execution proceeds cleanly; when `target_text` does NOT match (e.g., `target_text="NONEXISTENT"`), there is **no** fallback synthetic box—it deterministically fails with `text.region_not_found`.
  3. **Style Sampling & Masking**: When `preserve_style=True`, sample foreground/background colors via `ocr_svc.sample_text_colors` and estimate font size from box height. Build the dilated binary mask via `ocr_svc.text_mask_png` (or normalized `mask_asset_id`).
  4. **Inpaint + Editable Text Layer**: Run `provider.run_task(VisionTask.INPAINT, ...)` to erase original pixels, insert an editable `LayerNode(kind="text", role="text", text_content=replacement_text, ...)` at the localized box, and commit one atomic `Revision`.

## 5. P0-Aligned Frontend (`ExportModal.tsx`, `useEditorDocumentActions.ts`, `BrandKitManagerModal.tsx`)

- **P0 `useEditorDocumentActions.ts` & `ExportModal.tsx`**:
  - Upgrade `handleExportSingle` signature from `(format, scale, quality)` to `(options: ExportSingleOptions)` carrying `format`, `scale`, `quality`, `presetId?`, `targetWidth?`, `targetHeight?`, `fitMode?`, `backgroundColor?`, and `aiUpscale?`.
  - Update `ExportModal.tsx` to render platform presets from `GET /api/export/presets`, format buttons (`png`/`jpeg`/`webp`/`psd`), `ScrubberSlider` quality control, and `Off`/`2×`/`4×` AI super-resolution selector.
- **`BrandKitManagerModal.tsx`**:
  - Use native HTML `<dialog>` (`showModal()` / `close()`) with native `Escape` dismissal, focus restoration, and accessible form labels; integrate Brand Kit selectors into `CustomTemplateModal.tsx` and `BatchPipelineConfigSection.tsx`.
- Provide complete EN/ZH i18n keys, ARIA labels, and Vitest unit tests for all updated/new components and hooks.
