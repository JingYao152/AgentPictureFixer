# canvas-and-webgl Delta

## ADDED Requirements

### Requirement: Document Persistence Feedback and Leave Guard

The editor SHALL expose the persistence state of the current document as one of saving, saved, or failed. A failed save SHALL offer an in-place retry and MUST NOT be presented as saved. When the document has unsaved changes, leaving or closing the editor SHALL require explicit confirmation. All save feedback SHALL use localized copy.

#### Scenario: Successful save is acknowledged

- **WHEN** a document save request succeeds
- **THEN** the editor MUST show the saved state without a modal or page refresh.

#### Scenario: Failed save offers retry

- **WHEN** a document save request fails
- **THEN** the editor MUST show the failed state, MUST retain the local document, and MUST offer a retry action.

#### Scenario: Unsaved changes block an accidental close

- **WHEN** the user navigates away or closes the tab with unsaved document changes
- **THEN** the editor MUST ask for confirmation before discarding them.

### Requirement: Bounded WebGL Rendering Resources

The editor SHALL keep the number of live WebGL2 contexts independent of the raster layer count and MUST NOT exceed 8 live contexts. Rendering a layer whose source image has not changed MUST NOT re-upload the source texture; adjustment changes SHALL update shader uniforms against the existing texture. The composited mask result for a layer SHALL be reusable until either the mask or the layer's adjustments change.

#### Scenario: Many raster layers still render

- **WHEN** a document contains 20 or more visible raster layers
- **THEN** every layer MUST remain renderable while the editor keeps at most 8 live WebGL2 contexts.

#### Scenario: Slider drag reuses the uploaded texture

- **WHEN** the user drags a color adjustment slider on a loaded raster layer from first render through release
- **THEN** the source texture MUST be uploaded once and subsequent frames MUST change only uniforms.

#### Scenario: Mask compositing is reused

- **WHEN** a layer has a bound mask and only unrelated layers change
- **THEN** the masked composite MUST NOT be rebuilt for that layer.
