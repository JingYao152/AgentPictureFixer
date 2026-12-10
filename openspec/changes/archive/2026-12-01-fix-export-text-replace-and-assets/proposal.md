# Change Proposal: Fix Commercial Export Pixel Guard, Text Replacement Scaling, Asset Loader Validation, and Brand Logo Bounds

## Why
A comprehensive review of the 2026-12-01 commercial export, text replacement, and Brand Kit changes uncovered two P1 functional/resource defects, two P2 validation/layout issues, and one misplaced OpenSpec requirement:
1. **Intermediate export OOM bypass (`backend/app/api/export.py:347-385`)**: When `ai_upscale="none"` is combined with `preset_id` or `target_width`/`target_height`, only `final_w * final_h` is checked against `export_max_output_pixels`, skipping `input_pixels = render_w * render_h`. A `4000×4000` canvas at `scale=4.0` + `taobao_main` renders a 256 MP intermediate PNG before downscaling to `800×800`. Additionally, `_finalize_raster_export` (`:117`) does not normalize incoming upscaled PNG bytes to 8-bit sRGB, risking failure on 16-bit or grayscale provider output.
2. **Text replacement double-scaling (`backend/app/worker/worker.py:2152-2165`)**: Because `render_svc.py:302-338` renders raster layers at `asset_w * transform.scale_x` (not stretched to `canvas_width`), multiplying `matched_box` by both `canvas_width / src_w` and `abs(target_layer.transform.scale_x)` double-scales position and font size whenever `src_w != canvas_width`.
3. **Spoofable `Content-Type` on asset upload (`backend/app/api/assets.py:63-90`)**: `upload_asset` checks the HTTP `Content-Type` header rather than the decoded libvips loader (`meta.format_name`), allowing spoofed GIF/SVG/TIFF uploads to pass as Brand Kit logos.
4. **Vertical logo overflow in marketing templates (`backend/app/api/marketing_templates.py:473-475`)**: Template Brand Kit logo placement scales only by `canvas_width * 0.12`, omitting the dual width/height proportional guard already used in `batch_svc.py:146-148`.
5. **Misplaced requirement in `brand-kit/spec.md:33-38`**: `Commercial Export Dimension Pairing and Stretch Precision` was merged into `brand-kit/spec.md` instead of `cloud-models-sam-and-export/spec.md`.

## What Changes
- **Commercial Export Guards (`cloud-models-sam-and-export`)**: Enforce `input_pixels <= settings.export_max_output_pixels` unconditionally before `render_document`, normalize `_finalize_raster_export` images to 8-bit `srgb`, and relocate `Commercial Export Dimension Pairing and Stretch Precision` from `brand-kit` into `cloud-models-sam-and-export`.
- **Text Replacement Geometry (`cloud-models-sam-and-export`)**: Fix `_execute_replace_text_region` so it uses `layer_sx`/`layer_sy` directly when `target_layer` is present and only applies `canvas_width / src_w` when `target_layer is None`.
- **Decoded Image Loader Validation (`auth-and-storage`)**: Validate `meta.format_name in {"jpegload_buffer", "pngload_buffer", "webpload_buffer"}` in `upload_asset` so spoofed MIME headers are rejected.
- **Dual-Axis Template Logo Bounds (`marketing-templates`)**: Bound Brand Kit logo dimensions by both canvas width and height ratios in `marketing_templates.py` to match `batch_svc.py`.

## Impact
- Affected capabilities: `cloud-models-sam-and-export`, `brand-kit`, `marketing-templates`, `auth-and-storage`.
- Affected code: `backend/app/api/export.py`, `backend/app/worker/worker.py`, `backend/app/api/assets.py`, `backend/app/api/marketing_templates.py`, and corresponding unit tests.
