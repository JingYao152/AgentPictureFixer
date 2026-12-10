## Purpose

Enables the planning agent to observe the rendered canvas thumbnail, active selection overlay, and deterministic pyvips image diagnostics so edits are grounded in actual visual state.

## ADDED Requirements

### Requirement: Bounded Canvas Thumbnail Rendering with Selection Overlay
When planning for a session whose `LayerDocument` contains at least one layer, the system SHALL render a composite JPEG thumbnail whose longest edge does not exceed 768 pixels using the same adjustment and transform semantics as export rendering. When `include_selection` is true and an active selection mask exists for the current revision, the system SHALL composite a semi-transparent highlight overlay onto the thumbnail to mark the selected region. Rendered thumbnails SHALL be cached in Redis keyed by `(revision_id, mask_asset_id)` with a bounded TTL. Empty documents SHALL skip thumbnail rendering.

#### Scenario: Non-empty canvas produces bounded cached thumbnail
- **WHEN** the observation service renders a 2048x1024 document
- **THEN** the output JPEG MUST have longest edge 768px and subsequent requests for the same `(revision_id, mask_asset_id)` MUST hit the Redis cache.

#### Scenario: Active selection is visually highlighted on thumbnail
- **WHEN** `include_selection` is true and a selection mask is committed for the current revision
- **THEN** the rendered thumbnail MUST visually highlight the masked region so the planning model can locate the selection spatially.

#### Scenario: Empty canvas skips rendering
- **WHEN** the document has zero layers
- **THEN** the observation service MUST skip thumbnail rendering and return no image attachment.

### Requirement: Deterministic Image Diagnostics Extraction
Alongside the thumbnail, the system SHALL compute deterministic `ImageDiagnostics` using `pyvips` and layer geometry: mean luminance, luminance standard deviation, highlight clipping percentage (`> 0.98`), shadow clipping percentage (`< 0.02`), per-channel RGB means, sharpness score, and text layout issues (canvas boundary overflow and low foreground-to-background luminance contrast `< 2.5` for visible text layers, accounting for layer rotation).

#### Scenario: Overexposed image reports highlight clipping
- **WHEN** an image contains a large region of pixels above 0.98 luminance
- **THEN** `ImageDiagnostics.highlight_clip_pct` MUST reflect the clipped pixel ratio.

#### Scenario: Rotated or shifted text outside canvas is flagged
- **WHEN** a visible text layer's transformed bounding box extends outside `[0, canvas_width] x [0, canvas_height]`
- **THEN** `ImageDiagnostics.text_layout_issues` MUST report an out-of-bounds issue naming that layer.

### Requirement: Multimodal Context Assembly and Two-Stage Fallback
When `planner_vision_enabled` is true and a thumbnail is available, the planner SHALL attach the current canvas thumbnail and `ImageDiagnostics` summary only to the latest user turn while stripping images from earlier conversation turns. When a separate `vlm_model` is configured, the system SHALL first obtain a concise visual description from `vlm_model` and pass that description plus `ImageDiagnostics` to the text planning model.

#### Scenario: Historical turns strip prior images
- **WHEN** assembling a multi-turn prompt with 5 prior turns
- **THEN** only the current turn MUST carry an image attachment, and earlier turns MUST remain text-only.

#### Scenario: Two-stage VLM fallback produces visual context
- **WHEN** `vlm_model` is configured separately from `planner_model`
- **THEN** the system MUST summarize the thumbnail via `vlm_model` before invoking `planner_model` with bound tool schemas.
