# cloud-models-sam-and-export Delta

## MODIFIED Requirements

### Requirement: Interactive Object Segmentation & Point-Click Selection
The system SHALL provide an interactive segmentation endpoint `POST /api/sessions/{session_id}/segment-point` receiving one or more positive and negative point coordinates on a specified raster layer, computing a binary segmentation mask isolating the target object through a real segmentation model, saving it as an `Asset`, and returning the mask identifier. The endpoint SHALL reject coordinates outside the layer bounds and SHALL NOT synthesize a geometric placeholder when a real segmentation provider is available.

#### Scenario: Point-click segmentation mask generation
- **WHEN** a user clicks on an object within an active raster layer
- **THEN** the endpoint MUST compute a binary alpha mask isolating the clicked object using the configured segmentation model, persist it as a mask `Asset`, and return the mask asset UUID.

#### Scenario: Multi-point refinement
- **WHEN** a user adds a negative point to exclude a region from the current selection
- **THEN** the endpoint MUST recompute the mask using all positive and negative points and return the refined mask.

#### Scenario: Point out-of-bounds rejection
- **WHEN** click coordinates fall outside the bounds of the specified layer
- **THEN** the endpoint MUST return HTTP 400 Bad Request with out-of-bounds details.

#### Scenario: Segmentation provider unavailable
- **WHEN** no real segmentation provider is configured or the provider call fails
- **THEN** the endpoint MUST return a stable error response and MUST NOT return a geometric placeholder mask.

### Requirement: Canvas Freehand Brush Selection Masking
The frontend SHALL provide a Konva `BrushMaskLayer` mounted in the active canvas, allowing users to paint, erase, and adjust brush stroke radius (1px to 100px) directly over the active layer, rendering a semi-transparent colored overlay with animated marching ants contour. The brush tool SHALL be selectable from the floating Toolbox, and the painted mask SHALL be usable as the selection for downstream Agent operations.

#### Scenario: Freehand brush mask painting
- **WHEN** the user selects the Brush tool and drags across the canvas
- **THEN** the `BrushMaskLayer` MUST render continuous stroke paths in real-time, accumulating the editable mask area.

#### Scenario: Clear or invert mask selection
- **WHEN** the user triggers the Clear Mask or Invert Mask command
- **THEN** the brush canvas MUST immediately clear all painted strokes or invert the binary mask alpha.

#### Scenario: Brush tool is reachable
- **WHEN** the editor loads
- **THEN** the Brush tool MUST be present in the Toolbox and activating it MUST mount the brush overlay on the canvas.

#### Scenario: Brush radius adjustment
- **WHEN** the user changes the brush radius
- **THEN** subsequent strokes MUST use the new radius while existing strokes remain unchanged.

## ADDED Requirements

### Requirement: Selection State Persistence and Agent Handoff
The system SHALL persist the active selection for a session and revision, including its mask asset and edit history, so that it survives a page refresh and can be consumed by Agent tools. Selection undo and redo SHALL operate on the selection history without mutating the layer document. Agent tools that accept a mask (`erase_selection`, `replace_selection`, `inpaint`) SHALL use the active selection when no explicit mask is supplied.

#### Scenario: Selection survives refresh
- **WHEN** the user reloads the editor with an active selection
- **THEN** the selection overlay and its mask MUST be restored for the current revision.

#### Scenario: Selection undo and redo
- **WHEN** the user undoes a brush stroke or a point-click selection
- **THEN** the previous selection MUST be restored without changing any layer, adjustment, or document history entry.

#### Scenario: Agent consumes the active selection
- **WHEN** the user asks the Agent to erase or replace the selected region without providing a mask
- **THEN** the dispatched tool run MUST use the active selection mask.

#### Scenario: Selection bound to a revision
- **WHEN** the user switches to a different revision
- **THEN** the selection MUST resolve to that revision's stored selection, or be empty if none exists.
