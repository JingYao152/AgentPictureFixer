## ADDED Requirements

### Requirement: SAM2-to-Brush Mask Refinement and Canvas Composite Rendering
When an active SAM2 `mask_asset_id` exists, `BrushMaskLayer` SHALL load `/api/assets/${mask_asset_id}` as its base bitmap, hide `CommittedSelectionOverlay` while `activeTool === "brush"` with `baseMaskUrl` present, and composite `baseMaskImage + strokes` on an offscreen canvas before inverting alpha when `inverted === true`. `POST /api/sessions/{session_id}/selection/refine` SHALL persist the refined mask onto `SelectionService` history.

#### Scenario: Erase stroke over a committed SAM2 mask is immediately visible
- **WHEN** a user has a committed SAM2 selection (`mask_asset_id`), switches to `activeTool === "brush"`, and erases an edge region in `BrushMaskLayer`
- **THEN** `CommittedSelectionOverlay` MUST be hidden, the base mask MUST load from `/api/assets/${mask_asset_id}`, and the erased region MUST disappear immediately on canvas and persist via `POST /api/sessions/{session_id}/selection/refine`.

#### Scenario: Inverted brush refinement inverts the full base-plus-strokes composite
- **WHEN** `BrushMaskLayer` has a loaded `baseMaskImage`, user paint/erase strokes, and `inverted === true`
- **THEN** `BrushMaskLayer` MUST composite `baseMaskImage` and all strokes onto the offscreen canvas first and invert the resulting composite alpha before display and PNG export.

#### Scenario: Brush radius remains controlled by ScrubberSlider
- **WHEN** the user refines a SAM2 mask in `SelectionToolbar`
- **THEN** `SelectionToolbar` MUST display the localized refinement mode indicator and adjust brush size via `ScrubberSlider` without introducing any raw `<input type="range">`.
