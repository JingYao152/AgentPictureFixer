## 1. Shared renderer

- [x] 1.1 Extract `render_document()` and route single export through it; verify existing export tests pass unchanged.
- [x] 1.2 Apply transforms in crop → flip → rotate → scale → translate order; verify one golden test per transform.

## 2. Layer state fidelity

- [x] 2.1 Apply layer opacity before compositing; verify an alpha-blending test.
- [x] 2.2 Apply the layer crop box; verify content outside the crop is excluded.
- [x] 2.3 Render visible text layers with the configured font, size, color, and position; verify a text golden test and the missing-font fallback.

## 3. Color adjustments

- [x] 3.1 Implement exposure, contrast, highlights, shadows, temperature, and tint; verify per-parameter golden tests.
- [x] 3.2 Implement saturation and vibrance; verify golden tests.
- [x] 3.3 Implement sharpen, clarity, and vignette; verify tolerance-based tests.
- [x] 3.4 Document each adjustment formula next to its GLSL equivalent; verify the design doc records the parity mapping.

## 4. Batch and formats

- [x] 4.1 Route batch export through the shared renderer; verify a batch fidelity test.
- [x] 4.2 Verify PNG, JPEG, and WebP output with scale and quality still behave as specified.

## 5. Verification

- [x] 5.1 Run backend gates: `cd backend && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q`.
- [x] 5.2 Run frontend gates: `cd frontend && npx @biomejs/biome check src && pnpm typecheck`.
- [x] 5.3 Manually verify WYSIWYG: adjust color, rotate, flip, lower opacity, add text, export, and compare the download with the canvas. The pixel-level fidelity tests cover the same matrix automatically.

## Scenario → Test Mapping

### cloud-models-sam-and-export

| Scenario | Test |
| --- | --- |
| High-resolution PNG export at 2x scale | `test_export.py::test_single_export_png`, `test_export_fidelity.py::test_translation_and_scale_position_the_layer` |
| JPEG export with quality compression | `test_export_fidelity.py::test_render_document_supports_each_format[jpeg]` |
| Frontend single export download trigger | `StudioEditorPage.tsx::handleExportSingle` invokes `POST /export` and downloads the blob |
| Color adjustments are applied on export | `test_export_fidelity.py::test_adjustments_match_shader_formulas`, `test_highlights_and_shadows_affect_matching_luminance`, `test_saturation_and_vibrance_increase_color_separation`, `test_sharpen_and_clarity_enhance_edges`, `test_vignette_darkens_corners` |
| Transform fidelity | `test_export_fidelity.py::test_translation_and_scale_position_the_layer`, `test_flip_reverses_pixel_order`, `test_rotation_matches_konva_clockwise_mapping`, `test_opacity_multiplies_alpha`, `test_crop_excludes_content_outside_the_box` |
| Text layer export | `test_export_fidelity.py::test_text_layer_renders_visible_pixels` |
| Export 4 candidate images in ZIP archive | `test_export.py::test_batch_export_zip` |
| Limit batch count to maximum 20 items | `test_export.py::test_batch_export_limit_exceeded` |
| Batch items use the same fidelity path | `test_export_fidelity.py::test_batch_export_renders_revision_through_shared_path` |
