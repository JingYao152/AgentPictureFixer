# Technical Design: Fix Export, Text Replace, Asset Upload, and Template Logo Bounds

## 1. Unconditional Pre-Render Pixel Guard & 8-bit sRGB Normalization (`backend/app/api/export.py`)
- Before calling `render_document` (`:347-385`), compute `input_pixels = render_w * render_h` and reject with HTTP `400` (`export.pixel_limit_exceeded` / existing error contract) whenever `input_pixels > settings.export_max_output_pixels`, regardless of whether `preset_id`, `target_width`/`target_height`, or `ai_upscale` is set.
- Keep the existing `final_w * final_h` guard for upscaled/resized targets.
- At `_finalize_raster_export` (`:117`), normalize `img = pyvips.Image.new_from_buffer(png_bytes, "")` via:
  - Ensure 8-bit unsigned sRGB (`img = img.colourspace("srgb").cast("uchar")`) before `contain` compositing (`:178`) or 3-band `flatten` (`:188`), handling 1-band grayscale, 2-band gray+alpha, and 16-bit PNGs safely.

## 2. Single-Scale Coordinate Mapping in `_execute_replace_text_region` (`backend/app/worker/worker.py:2152-2165`)
- `render_svc.py:302-338` positions raster layers at `(transform.x, transform.y)` with rendered pixel size `(asset_w * scale_x, asset_h * scale_y)`.
- Therefore, when `target_layer is not None`, OCR box coordinates `(x, y, width, height)` in source asset pixel space map directly to canvas space via:
  - `canvas_x = layer_tx + float(matched_box["x"]) * layer_sx`
  - `canvas_y = layer_ty + float(matched_box["y"]) * layer_sy`
  - `canvas_h = float(matched_box["height"]) * layer_sy`
- Only when `target_layer is None` (composite canvas fallback) should `scale_x = ctx.doc.canvas_width / max(1, src_w)` and `scale_y = ctx.doc.canvas_height / max(1, src_h)` be applied.

## 3. Decoded Libvips Loader Enforcement (`backend/app/api/assets.py:63-90`)
- After `meta = inspect_image_bytes(data)`, assert `meta.format_name in {"jpegload_buffer", "pngload_buffer", "webpload_buffer"}`.
- On mismatch (e.g., GIF/SVG/TIFF uploaded with spoofed `Content-Type: image/png`), raise `AppError(ErrorCode.ASSET_UNSUPPORTED_FORMAT, ...)` with HTTP 400/415 matching the existing upload validation error code.

## 4. Dual Width/Height Proportional Logo Scaling (`backend/app/api/marketing_templates.py:473-475`)
- Compute `max_w = canvas_width * 0.12` and `max_h = canvas_height * 0.12` (matching `batch_svc.py:146-148`), and set uniform `logo_scale = min(max_w / max(1, logo_w), max_h / max(1, logo_h))` so tall vertical logos never overflow vertically.

## 5. Spec Ownership Cleanup
- Move `Commercial Export Dimension Pairing and Stretch Precision` via `## REMOVED Requirements` in `brand-kit` and `## ADDED Requirements` in `cloud-models-sam-and-export`.
