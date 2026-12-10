## ADDED Requirements

### Requirement: Commercial Export Presets Router and Guarded AI Super-Resolution
`backend/app/api/export.py` SHALL expose `GET /api/export/presets` via a dedicated `export_presets_router = APIRouter(prefix="/export", ...)` registered in `api/__init__.py` and `main.py`. `POST /api/sessions/{session_id}/export` SHALL support platform presets and `ai_upscale` (`none` | `2x` | `4x`) guarded by pixel limits (`422`) and timeout (`504`). `ExportModal.tsx` and P0 `useEditorDocumentActions.ts` (`handleExportSingle`) SHALL wire these options with EN/ZH i18n and a11y.

#### Scenario: Fetch presets from dedicated router and export Amazon Main
- **WHEN** a client calls `GET /api/export/presets` and posts `{"preset_id": "amazon_main"}` to `POST /api/sessions/{session_id}/export`
- **THEN** `GET /api/export/presets` MUST return `200` with all 5 built-in presets (`amazon_main`, `taobao_main`, `xiaohongshu_3_4`, `xiaohongshu_1_1`, `shopify_hero`), and the export MUST return `200` `image/jpeg` at `2000×2000` flattened onto `#FFFFFF`.

#### Scenario: Synchronous AI upscale enforces pixel limits and timeout
- **WHEN** a client requests `ai_upscale="4x"` on an image exceeding `export_max_upscale_input_pixels` or `export_max_output_pixels`, or when `VisionTask.UPSCALE` exceeds `export_ai_upscale_timeout_seconds`
- **THEN** the API MUST reject oversized requests with `422` (`export.pixel_limit_exceeded`) before invoking pyvips/provider upscale and MUST return `504` (`export.upscale_timeout`) on timeout.

### Requirement: Tool #29 E-Commerce Hero Text Region Replacement
The system SHALL register tool #29 `replace_text_region` (`ASYNC_WORKER`, `category="text"`) and update `backend/tests/test_tool_registry.py` from `28` to `29`. The worker SHALL localize via `bbox`, `mask_asset_id`, or `provider.run_task(VisionTask.OCR, ...)` + `ocr_svc.extract_text_boxes` / `normalize_text_boxes`, sample colors via `sample_text_colors`, build masks via `text_mask_png`, inpaint, and insert an editable text layer; unmatched `target_text` MUST fail with `text.region_not_found`.

#### Scenario: Replace promotional headline on an e-commerce hero image
- **WHEN** a user or Agent invokes `replace_text_region` with `bbox=[120, 80, 420, 96]` (or a `target_text` matching an OCR box returned by `VisionTask.OCR`) and `replacement_text="50% OFF TODAY"` under `VISION_PROVIDER_MODE=mock`
- **THEN** the worker MUST erase the masked region via `VisionTask.INPAINT`, insert an editable `LayerNode(kind="text")` with `"50% OFF TODAY"`, and commit a new `Revision`.

#### Scenario: Unmatched target text returns text.region_not_found in live and mock modes
- **WHEN** `replace_text_region` is invoked with `target_text="NONEXISTENT"` and no `bbox` or `mask_asset_id` under `VISION_PROVIDER_MODE=mock`
- **THEN** OCR box matching MUST find no hit (with no fallback synthetic box) and the tool run MUST fail with `text.region_not_found` without committing a revision.
