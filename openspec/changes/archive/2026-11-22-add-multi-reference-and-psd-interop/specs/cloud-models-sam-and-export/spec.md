# cloud-models-sam-and-export Specification — Delta

## MODIFIED Requirements

### Requirement: High-Resolution Composite & Multi-Format Single Export
The system SHALL provide `POST /api/sessions/{session_id}/export` to render the active document into a flattened composite image (`png`, `jpeg`, `webp`) or a layered Photoshop document (`psd`) at the requested resolution scale (1x, 2x, 4x), returning downloadable bytes with appropriate media headers. For flattened formats, the composite MUST reproduce the document as rendered on the canvas: every visible layer's position, scale, rotation, flip, opacity, crop, blend mode, mask, and all 11 color adjustments MUST be applied, and text layers MUST be rendered with their font, size, color, and position. For `psd`, the exporter SHALL preserve each layer's name, visibility, opacity, blend mode, raster pixels (with non-destructive adjustments and transforms applied at the requested scale), and text layer metadata. The frontend `ExportModal` SHALL trigger this endpoint and initiate a browser file download of the synthesized binary blob.

#### Scenario: High-resolution PNG export at 2x scale
- **WHEN** a client posts an export request with format `png` and scale `2.0`
- **THEN** the system MUST render all visible layers, apply non-destructive adjustments, scale dimensions 2x, and stream the PNG binary with download headers.

#### Scenario: JPEG export with quality compression
- **WHEN** a client posts an export request with format `jpeg` and quality `85`
- **THEN** the system MUST flatten transparent layers against a white background, compress to JPEG at 85% quality, and return HTTP 200 with `image/jpeg`.

#### Scenario: Layered PSD export preserves multi-layer structure
- **WHEN** a client posts an export request with format `psd` on a document containing a background layer, a subject layer, and a text layer
- **THEN** the system MUST return HTTP 200 with `image/vnd.adobe.photoshop` and a valid `.psd` binary containing all three named layers with matching visibility and opacity.

#### Scenario: Frontend single export download trigger
- **WHEN** a user initiates export from the frontend `ExportModal`
- **THEN** the client application MUST invoke `POST /api/sessions/{session_id}/export` and trigger a native file download of the received binary payload.

#### Scenario: Color adjustments are applied on export
- **WHEN** a layer has non-zero color adjustments and is exported
- **THEN** the exported pixels MUST reflect the same adjustments as the canvas within a defined tolerance.

#### Scenario: Transform fidelity
- **WHEN** a layer is rotated, flipped, or has opacity below 1.0
- **THEN** the exported composite MUST apply the same rotation, flip, and opacity.

#### Scenario: Text layer export
- **WHEN** the document contains a visible text layer
- **THEN** the exported composite MUST render the text with its configured font, size, color, and position.
