# layer-compositing Specification

## Purpose

Defines non-destructive layer compositing primitives—blend modes, persistent per-layer alpha masks, in-editor image layer import, and color-matched feathered inpaint patch layers—with rendering parity between the browser canvas and server export.

## Requirements

### Requirement: Layer Blend Modes

Each `LayerNode` SHALL support a `blend_mode` field accepting `normal`, `multiply`, `screen`, `overlay`, and `soft_light`, defaulting to `normal`. Both the browser canvas renderer and the server export renderer SHALL composite visible layers using the declared blend mode.

#### Scenario: Multiply blend mode renders consistently on canvas and export

- **WHEN** a raster or text layer has `blend_mode="multiply"` over a base layer
- **THEN** the browser canvas MUST composite the layer with multiply blending and `POST /api/sessions/{session_id}/export` MUST produce the matching multiply composite.

#### Scenario: Legacy documents default to normal blend mode

- **WHEN** a `LayerDocument` created before `blend_mode` existed is validated
- **THEN** every layer MUST default to `blend_mode="normal"` without validation errors.

### Requirement: Persistent Non-Destructive Layer Alpha Masks

Each `LayerNode` SHALL support optional `mask_asset_id` and `mask_inverted` (default `false`) fields referencing an owned mask `Asset`. Applying or clearing a layer mask MUST NOT destructively overwrite the layer's underlying `asset_id` pixels, and both canvas rendering and export MUST modulate layer alpha by the mask (inverted when `mask_inverted` is true).

#### Scenario: Bind active selection as a non-destructive layer mask

- **WHEN** a user or agent binds the active selection mask to a raster layer
- **THEN** the layer's `mask_asset_id` MUST reference that mask asset, the original `asset_id` MUST remain unchanged, and pixels outside the mask MUST render transparent.

#### Scenario: Clear layer mask restores full layer pixels

- **WHEN** the user clears `mask_asset_id` on a masked layer
- **THEN** the full unmasked source image MUST immediately render again without re-running any AI tool.

### Requirement: In-Editor Image Layer Import

Authenticated session owners SHALL be able to upload a local image inside an active editing session and append it as a new raster `LayerNode` via `PATCH /api/sessions/{session_id}` without replacing existing layers. Whenever `PATCH /api/sessions/{session_id}` introduces a raster `asset_id` or `mask_asset_id` not already referenced by the session, the backend SHALL verify that the asset exists and belongs to the session owner.

#### Scenario: Import local image as a new layer

- **WHEN** a user imports a PNG or JPEG image inside `/editor/:sessionId`
- **THEN** the client MUST upload the file via `POST /api/assets/upload`, append a new raster layer at the top of the layer stack, and persist a new revision via `PATCH /api/sessions/{session_id}`.

#### Scenario: Reject foreign asset reference on session update

- **WHEN** a client submits `PATCH /api/sessions/{session_id}` referencing an `asset_id` or `mask_asset_id` owned by another user
- **THEN** the backend MUST reject the update with `asset.not_found` and MUST NOT create a revision.

### Requirement: Inpaint Patch Layer with Feathering and Color Match

When `erase_selection` or `replace_selection` completes, the worker SHALL produce a non-destructive `object` patch layer carrying the generated content masked by a Gaussian-feathered selection alpha mask, inheriting the target layer's `transform`, and initialized with non-destructive `ColorAdjustments` (`exposure`, `contrast`, `temperature`) estimated from the color difference between the generated patch boundary and the surrounding source pixels.

#### Scenario: Inpaint result lands as an adjustable patch layer

- **WHEN** `replace_selection` completes on a masked region
- **THEN** the new revision MUST append an `object` layer with `mask_asset_id` set to the feathered selection mask, preserve the underlying source layer intact, and populate editable `ColorAdjustments` so the user can refine or reset the color match.
