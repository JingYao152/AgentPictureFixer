# canvas-and-webgl Specification — Delta

## ADDED Requirements

### Requirement: Blend Mode and Layer Mask Rendering Parity
The Konva canvas renderer SHALL apply each layer's `blend_mode` (`normal`, `multiply`, `screen`, `overlay`, `soft_light`) and modulate layer alpha using `mask_asset_id` (inverted when `mask_inverted` is true) after WebGL2 color adjustments without mutating the source image asset.

#### Scenario: Masked raster layer renders with WebGL2 adjustments
- **WHEN** a raster layer has both non-zero `ColorAdjustments` and a `mask_asset_id`
- **THEN** the canvas MUST render the WebGL2-adjusted pixels clipped by the mask alpha channel at interactive frame rates.

### Requirement: Inspector Layer Compositing Controls
The Inspector Layers tab SHALL expose a blend mode selector for the selected layer and controls to bind the active selection as a layer mask, invert the mask, or clear an existing mask, committing each change as a single undoable history entry.

#### Scenario: Change blend mode and toggle mask inversion
- **WHEN** the user selects `screen` in the layer blend mode selector and toggles mask inversion
- **THEN** the canvas MUST update immediately, record undoable history entries, and persist via debounced `PATCH /api/sessions/{session_id}`.

### Requirement: In-Editor Image Layer Import Action
The editor SHALL provide an action in the Layers tab or Toolbox to upload a local image (`image/jpeg`, `image/png`, `image/webp` up to 20MB) and insert it as a new active raster layer centered on the current canvas.

#### Scenario: Upload image into an existing multi-layer session
- **WHEN** the user clicks "Import Image Layer" in an open session and selects a PNG file
- **THEN** the editor MUST upload the asset, append a new raster layer above existing layers, select it, and persist the new revision.
