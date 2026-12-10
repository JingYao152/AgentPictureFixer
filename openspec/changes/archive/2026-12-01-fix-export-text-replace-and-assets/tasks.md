# Tasks: Fix Commercial Export, Text Replacement, Asset Loader, and Template Logo Bounds

## 1. Export Pixel Guard & sRGB Normalization
- [x] 1.1 Enforce `input_pixels <= settings.export_max_output_pixels` unconditionally before `render_document` in `backend/app/api/export.py` and normalize `_finalize_raster_export` images to 8-bit `srgb` (`colourspace("srgb").cast("uchar")`). Verify: `cd backend && uv run pytest tests/test_commercial_export.py -q`

## 2. Text Replacement Geometry Fix
- [x] 2.1 Fix `_execute_replace_text_region` in `backend/app/worker/worker.py` to avoid multiplying `matched_box` by `canvas_width / src_w` when `target_layer is not None`, and add a regression test where `src_w != canvas_width`. Verify: `cd backend && uv run pytest tests/test_replace_text_region.py -q`

## 3. Asset Upload Loader Validation & Template Logo Bounding
- [x] 3.1 Assert `meta.format_name in {"jpegload_buffer", "pngload_buffer", "webpload_buffer"}` in `backend/app/api/assets.py` and add a spoofed `Content-Type` upload test in `backend/tests/test_sessions.py`. Verify: `cd backend && uv run pytest tests/test_sessions.py -k "upload" -q`
- [x] 3.2 Update Brand Kit logo scaling in `backend/app/api/marketing_templates.py` to enforce both width and height proportional bounds (`min(max_w / logo_w, max_h / logo_h)`) and add a tall-logo unit test in `backend/tests/test_marketing_templates.py`. Verify: `cd backend && uv run pytest tests/test_marketing_templates.py -q`

## 4. Full Verification
- [x] 4.1 Run backend lint, strict typecheck, and targeted test suites. Verify: `cd backend && uv run ruff check . && uv run pyright && uv run pytest tests/test_commercial_export.py tests/test_replace_text_region.py tests/test_sessions.py tests/test_marketing_templates.py -q`
