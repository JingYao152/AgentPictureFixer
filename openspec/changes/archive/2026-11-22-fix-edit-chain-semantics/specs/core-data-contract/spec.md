# core-data-contract Delta

## ADDED Requirements

### Requirement: Visibility is the render contract for derived layers

The canvas and the composite exporter SHALL render only layers whose `visible` flag is true. A tool that produces a replacement visual result for an existing layer, such as background removal producing a foreground cutout, SHALL update the derived layer's visibility instead of deleting the source layer: the source layer SHALL be kept in the document with `visible=false` so the user can restore it.

A locked source layer MUST NOT be hidden. When the source layer is locked, the tool MUST fail with `layer.locked` and MUST NOT mutate the document.

#### Scenario: Background removal hides the source base
- **WHEN** `remove_background` succeeds for a visible raster base layer
- **THEN** the document MUST keep the source base layer and set its `visible` to `false`, and the new cutout layer MUST remain visible.

#### Scenario: Hidden base is excluded from export
- **WHEN** a document with a hidden base layer and a visible cutout layer is exported
- **THEN** the exported image MUST contain the cutout over transparency and MUST NOT contain the hidden base image.

#### Scenario: Locked base is rejected
- **WHEN** `remove_background` targets a locked base layer
- **THEN** the task MUST fail with `layer.locked` and MUST NOT change layer visibility or create a cutout layer.

#### Scenario: Base can be restored without a new upload
- **WHEN** the user toggles the hidden base layer back to visible
- **THEN** the document MUST render both the restored base and the cutout using their stored assets.
