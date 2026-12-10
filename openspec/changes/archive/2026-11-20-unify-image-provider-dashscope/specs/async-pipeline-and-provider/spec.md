## MODIFIED Requirements

### Requirement: Upscale Preserves Appearance and Composition

The `upscale` asynchronous tool SHALL resolve an explicit `layer_id` or the active raster layer as its source. If no raster layer with an asset can be resolved, the run MUST fail with a stable error and MUST NOT generate or synthesize a replacement source image. Upscaling SHALL be produced by deterministic local resampling of the source pixels and MUST NOT depend on a generative model, prompt, or remote image-edit call; the resulting canvas dimensions MUST equal the original dimensions multiplied by the requested scale.

The resulting document MUST preserve the visual composition and tone of the pre-upscale canvas: the source layer's opacity, color adjustments, and visual geometry MUST remain; other layers' transforms and text font sizes MUST scale with the canvas so their relative position and size do not change; stacking order MUST remain; and the run MUST NOT add a duplicate layer with default transform or adjustment values. The tool result MUST continue to report provider provenance and fallback information.

#### Scenario: Adjusted single layer upscales without tone loss
- **WHEN** a single raster layer with non-zero exposure or color adjustments is upscaled by 2×
- **THEN** the canvas MUST double, the layer's adjustments and relative position MUST be preserved, and the exported/composited tone MUST match the pre-upscale document apart from resampling.

#### Scenario: Multi-layer composition survives upscale
- **WHEN** the document contains a base image, an overlay layer, and a text layer, and the base is upscaled by 2×
- **THEN** the overlay and text MUST scale with the canvas, the text font size MUST double, stacking order MUST remain, and no duplicate default layer may cover the composition.

#### Scenario: Explicit layer selection is respected
- **WHEN** `upscale` receives a `layer_id`
- **THEN** that layer's asset MUST be upscaled and the other layers' assets or visual geometry MUST remain consistent with the new canvas.

#### Scenario: Missing raster source fails cleanly
- **WHEN** `upscale` cannot resolve a raster layer with an asset
- **THEN** the run MUST fail with a stable error, MUST NOT create a revision, and MUST NOT synthesize a new source image.

#### Scenario: Mock provenance remains visible
- **WHEN** the upscale runs through the Mock provider
- **THEN** the result MUST still report `source=mock` and its fallback reason, and the visual verification MUST only flag the mock nature rather than an unintended brightness or composition change.

#### Scenario: Upscale does not call a generative provider
- **WHEN** the upscale runs with the local provider configured
- **THEN** the result MUST be produced by pixel resampling, MUST report the local provider as its source, and MUST NOT issue a generation or image-edit request to any upstream model.
