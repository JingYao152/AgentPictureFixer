## ADDED Requirements

### Requirement: Bit-Depth-Safe Export

The document renderer SHALL normalize raster samples using the source image's actual sample format before applying color adjustments or compositing. Eight-bit integer, sixteen-bit integer, thirty-two-bit integer, and floating-point sources MUST map to the same 0..1 working range without clipping midtones. A sixteen-bit PNG upload MUST NOT render as pure white, and eight-bit behavior MUST remain unchanged.

#### Scenario: Sixteen-bit PNG preserves midtones
- **WHEN** a document contains a 16-bit PNG layer with a midtone value around 128/255 and is exported as PNG
- **THEN** the exported pixel MUST remain near that midtone value (within one 8-bit step) instead of clipping to 255.

#### Scenario: Eight-bit export is unchanged
- **WHEN** a document contains an ordinary 8-bit PNG layer
- **THEN** the exported pixels MUST match the existing fidelity behavior before this change.

#### Scenario: Adjustments use the normalized range
- **WHEN** a 16-bit source layer has a non-zero color adjustment
- **THEN** the adjustment MUST apply to the normalized pixel values and the result MUST remain in the valid output range.

#### Scenario: Alpha survives normalization
- **WHEN** a 16-bit PNG with an alpha channel is exported
- **THEN** the alpha channel MUST be normalized with the same source bit depth and MUST NOT become fully opaque or fully transparent.
