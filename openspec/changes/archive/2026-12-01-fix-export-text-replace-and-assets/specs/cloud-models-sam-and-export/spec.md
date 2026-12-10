## ADDED Requirements

### Requirement: Commercial Export Dimension Pairing and Stretch Precision
Single export requests SHALL require `target_width` and `target_height` to be specified together, and stretch mode SHALL pad/embed before cropping to guarantee exact target dimensions.

#### Scenario: Partial target dimensions rejected
- **WHEN** `SingleExportRequest` provides `target_width` without `target_height` (or vice versa)
- **THEN** schema validation fails with a validation error.

### Requirement: Pre-Render Pixel Limit Enforcement and sRGB Export Normalization
Single and preset exports SHALL enforce `export_max_output_pixels` on both the pre-resize rendered pixel budget (`render_w * render_h`) and the final target pixel budget (`final_w * final_h`), and `_finalize_raster_export` SHALL normalize decoded raster buffers to 8-bit `srgb` before compositing or flattening.

#### Scenario: Large intermediate render before downscale is rejected
- **WHEN** a client exports a `4000×4000` canvas with `scale=4.0`, `ai_upscale="none"`, and `preset_id="taobao_main"` (`800×800`) whose intermediate `render_w * render_h` exceeds `export_max_output_pixels`
- **THEN** the endpoint MUST reject the request with HTTP `422` (`export.pixel_limit_exceeded`) before calling `render_document`.

#### Scenario: Non-sRGB or 16-bit upscaled output normalizes cleanly
- **WHEN** an external upscaler returns a 16-bit or grayscale PNG buffer to `_finalize_raster_export` with `fit_mode="contain"` or `format="jpeg"`
- **THEN** `_finalize_raster_export` MUST normalize the buffer to 8-bit `srgb` and produce valid output bytes without raising a libvips band/depth error.

### Requirement: Single-Scale OCR Coordinate Mapping in Text Replacement
When `replace_text_region` targets an existing raster layer (`target_layer is not None`), the worker SHALL map OCR bounding box coordinates and derived font size using the layer's `transform.scale_x`/`scale_y` directly without multiplying by `canvas_width / src_w` or `canvas_height / src_h`; canvas-ratio scaling SHALL apply only when `target_layer is None`.

#### Scenario: Replacing text on a raster layer smaller than the canvas preserves position and font size
- **WHEN** `replace_text_region` executes on a `600×400` raster layer placed at `(100, 50)` with `scale_x=1.0, scale_y=1.0` inside a `1200×800` canvas and OCR matches a box at `(40, 20, 120, 40)`
- **THEN** the created text layer MUST be positioned at `(140, 70)` with font size derived from height `40` (not doubled to `(180, 90)` and `80`).
